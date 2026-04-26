"""Morphism evaluator — turns a single SequenceStep into a ComputationResult.

Implements:
- ADC-IMPLEMENTS: adc-harness-runtime-agent-01  (MorphismEvaluator)
- ADC-IMPLEMENTS: adc-harness-runtime-algo-03   (Bottom-Anchoring of Global Rules)

The evaluator never raises across its boundary; every internal exception is
caught and converted to ``TypeMismatch`` or ``Escalation`` per the contract.
"""
from __future__ import annotations

import shlex
import traceback
from dataclasses import dataclass, field
from typing import Any, Protocol

from .circuit_breakers import detect_thrashing
from .domain import (
    ADCContract,
    ComputationResult,
    Escalation,
    ProofSuccess,
    SequenceStep,
    TypeMismatch,
)
from .sandbox import SandboxedEnvironment
from .state import WorkspaceManager
from .verifier import CumulativeVerifier, VerifierOutcome


MAX_TURNS: int = 12
"""Maximum LLM turns before exhaustion-as-TypeMismatch per the contract."""


GLOBAL_RULES_TAG: str = "__adc_global_rules__"
"""Stable in-message tag identifying the global-rules anchor message.

Bottom-Anchoring drops any message bearing this tag from the context, then
re-appends a fresh one at the tail of the list every turn.
"""


@dataclass(frozen=True, slots=True)
class Message:
    """A single conversation turn message.

    Frozen so the worker does not accidentally mutate prior messages mid-loop.
    The ``tag`` field is harness-internal — used for re-anchoring and is never
    sent to the LLM.
    """

    role: str = ""
    content: str = ""
    tag: str = ""


@dataclass(frozen=True, slots=True)
class ToolCall:
    """A single tool invocation requested by the model."""

    name: str = ""
    arguments: dict[str, Any] = field(default_factory=dict)

    def to_command(self) -> list[str]:
        """Produce a shell argv for ``run_bash``-style tools.

        For the worker's purposes, ``run_bash`` carries a ``command`` argument
        which is split via ``shlex``. Other tools (read_file, etc.) are not
        run as subprocesses — they're handled by tool-specific dispatch in
        the worker; this method services the bash case.
        """
        if self.name in {"run_bash", "bash", "shell"}:
            command = self.arguments.get("command", "")
            return shlex.split(command) if command else []
        # Default: pass arguments verbatim as argv.
        argv = self.arguments.get("argv")
        if isinstance(argv, list):
            return [str(a) for a in argv]
        return []


@dataclass(frozen=True, slots=True)
class LLMResponse:
    """Bundle of tool calls + summary returned by an LLM client per turn."""

    tool_calls: tuple[ToolCall, ...] = ()
    summary: str = ""


class LLMClient(Protocol):
    """Structural interface every concrete client must satisfy.

    The worker only depends on this Protocol; concrete clients live in
    integration code (or test fakes).
    """

    def generate(
        self,
        context: list[Message],
        tools: list[dict[str, Any]],
    ) -> LLMResponse:  # pragma: no cover - protocol stub
        ...


# ADC-IMPLEMENTS: adc-harness-runtime-algo-03
def bottom_anchor_global_rules(
    context: list[Message], rules: tuple[str, ...]
) -> list[Message]:
    """Drop any prior global-rules message and re-append a fresh one at the tail.

    Invariants (enforced by the implementation and verified in tests):
    - Exactly one global-rules message exists in the returned context.
    - It is the last message in the context.
    """
    rules_block = format_global_rules_block(rules)
    rules_message = Message(role="system", content=rules_block, tag=GLOBAL_RULES_TAG)
    filtered = [m for m in context if m.tag != GLOBAL_RULES_TAG]
    filtered.append(rules_message)
    return filtered


def format_global_rules_block(rules: tuple[str, ...]) -> str:
    """Render the global-rules tuple as a system-message block."""
    if not rules:
        return "GLOBAL_RULES (none defined)"
    body = "\n".join(f"- {rule}" for rule in rules)
    return f"GLOBAL_RULES (these are inviolable; re-read every turn):\n{body}"


def is_global_rules_message(message: Message) -> bool:
    return message.tag == GLOBAL_RULES_TAG


def _build_initial_context(block: SequenceStep, contract: ADCContract) -> list[Message]:
    intent = (
        f"INTENT:\n{contract.intent}\n\nSTEP:\nstep_id={block.step_id}\n"
        f"description={block.description}\nsuccess_command={block.success_command}"
    )
    return [Message(role="system", content=intent, tag="initial_context")]


def _format_tool_result(call: ToolCall, sandbox_output: str, exit_code: int) -> Message:
    body = (
        f"tool={call.name}\nexit_code={exit_code}\noutput:\n{sandbox_output}"
    )
    return Message(role="tool", content=body, tag=f"tool:{call.name}")


def _format_failure_for_next_turn(outcome: VerifierOutcome) -> Message:
    body = (
        f"VERIFIER FAILURE — failed_step_id={outcome.failed_step_id}\n"
        f"trace:\n{outcome.trace}"
    )
    return Message(role="user", content=body, tag="verifier_failure")


def _concat_traces(traces: list[str], appendix: str) -> str:
    parts = [t for t in traces if t]
    if appendix:
        parts.append(appendix)
    return "\n---\n".join(parts)


# ADC-IMPLEMENTS: adc-harness-runtime-agent-01
class MorphismEvaluator:
    """Maps one SequenceStep (input type) to one ComputationResult (output proof).

    The persona is "disciplined implementer". The function never raises across
    its boundary; every internal exception is converted to a Coproduct variant.
    """

    def __init__(
        self,
        router,
        sandbox: SandboxedEnvironment,
        verifier: CumulativeVerifier,
        workspace: WorkspaceManager,
        max_turns: int = MAX_TURNS,
    ) -> None:
        self.router = router
        self.sandbox = sandbox
        self.verifier = verifier
        self.workspace = workspace
        self.max_turns = max_turns

    def evaluate_morphism(
        self, block: SequenceStep, contract: ADCContract
    ) -> ComputationResult:
        try:
            return self._evaluate(block, contract)
        except Exception:  # noqa: BLE001 — boundary-level catch per contract
            tb = traceback.format_exc()
            return TypeMismatch(
                step_id=block.step_id,
                trace=tb,
                failed_command=block.success_command,
                turn_count=0,
            )

    def _evaluate(
        self, block: SequenceStep, contract: ADCContract
    ) -> ComputationResult:
        client = self.router.route(block.complexity)
        context = _build_initial_context(block, contract)
        recent_errors: list[str] = []

        for turn in range(self.max_turns):
            # Bottom-Anchoring every turn — never cached, never skipped.
            context = bottom_anchor_global_rules(context, contract.global_rules)
            response = client.generate(
                context,
                tools=[],  # tool schemas are passed by the caller via low_level_tools
            )

            yield_result = _maybe_yield(block, response, recent_errors)
            if yield_result is not None:
                return yield_result

            # Dispatch any tool calls through the sandbox.
            for call in response.tool_calls:
                if call.name == "yield_to_architect":
                    # Already handled above; defensive guard.
                    continue
                argv = call.to_command()
                if not argv:
                    continue
                tool_result = self.sandbox.run(argv, cwd=self.workspace.repo_root)
                context.append(
                    _format_tool_result(call, tool_result.output, tool_result.exit_code)
                )
                if tool_result.exit_code != 0:
                    recent_errors.append(tool_result.output)

            outcome = self.verifier.verify(block)
            if outcome.passed:
                sha = self.workspace.commit(f"adc-harness: {block.step_id}")
                return ProofSuccess(
                    git_sha=sha, step_id=block.step_id, summary=response.summary
                )

            recent_errors.append(outcome.trace)
            if detect_thrashing(tuple(recent_errors)):
                return Escalation(
                    step_id=block.step_id,
                    reason="thrashing_detected",
                    accumulated_trace=_concat_traces(recent_errors[-3:], ""),
                )
            context.append(_format_failure_for_next_turn(outcome))

        return TypeMismatch(
            step_id=block.step_id,
            trace=_concat_traces(recent_errors[-3:], ""),
            failed_command=block.success_command,
            turn_count=self.max_turns,
        )


def _maybe_yield(
    block: SequenceStep, response: LLMResponse, recent_errors: list[str]
) -> ComputationResult | None:
    """If the response contains a ``yield_to_architect`` call, return Escalation."""
    for call in response.tool_calls:
        if call.name == "yield_to_architect":
            reason = call.arguments.get("reason", "unspecified")
            detail = call.arguments.get("detail", "")
            return Escalation(
                step_id=block.step_id,
                reason=f"explicit_yield:{reason}",
                accumulated_trace=_concat_traces(recent_errors, detail),
            )
    return None


__all__ = [
    "GLOBAL_RULES_TAG",
    "MAX_TURNS",
    "LLMClient",
    "LLMResponse",
    "Message",
    "MorphismEvaluator",
    "ToolCall",
    "bottom_anchor_global_rules",
    "format_global_rules_block",
    "is_global_rules_message",
]
