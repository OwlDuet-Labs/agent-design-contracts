"""Morphism evaluator — turns a single SequenceStep into a ComputationResult.

Implements:
- ADC-IMPLEMENTS: adc-harness-runtime-agent-01    (MorphismEvaluator)
- ADC-IMPLEMENTS: adc-harness-runtime-algo-03     (Bottom-Anchoring of Global Rules)
- ADC-IMPLEMENTS: adc-harness-tracing-algo-01     (TurnTimingInstrumentation)
- ADC-IMPLEMENTS: adc-harness-tracing-algo-03     (TokenAccounting — LLMResponse.usage)

The evaluator never raises across its boundary; every internal exception is
caught and converted to ``TypeMismatch`` or ``Escalation`` per the contract.

Tracing is additive: ``MorphismEvaluator`` accepts an optional ``tracer``
constructor argument (defaulting to ``NullTracer``) and emits per-block,
per-turn, and per-tool events synchronously. Tracer failures degrade the
tracer (per ``[Constraint: Trace is Additive Observability]``) but never
fail the run.
"""
from __future__ import annotations

import datetime
import json
import shlex
import time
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
from .tracing import (
    BlockEnded,
    BlockStarted,
    LLMUsage,
    NullTracer,
    ThrashingDetected,
    ToolCalled,
    ToolReturned,
    TurnEnded,
    TurnStarted,
)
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
    """Bundle of tool calls + summary returned by an LLM client per turn.

    ``usage`` is the per-call token / cost accounting (Phase 8). It is
    optional (defaults to ``None``) so legacy clients and test fakes that do
    not populate it remain valid. The worker emits an ``LLMUsage`` trace event
    on each successful generate that has a non-None usage.
    """

    tool_calls: tuple[ToolCall, ...] = ()
    summary: str = ""
    usage: LLMUsage | None = None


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
# ADC-IMPLEMENTS: adc-harness-tracing-algo-01
class MorphismEvaluator:
    """Maps one SequenceStep (input type) to one ComputationResult (output proof).

    The persona is "disciplined implementer". The function never raises across
    its boundary; every internal exception is converted to a Coproduct variant.

    Optional ``tracer`` (Phase 8) emits per-block / per-turn / per-tool events
    synchronously. Defaults to ``NullTracer`` for backwards-compatibility.
    """

    def __init__(
        self,
        router,
        sandbox: SandboxedEnvironment,
        verifier: CumulativeVerifier,
        workspace: WorkspaceManager,
        max_turns: int = MAX_TURNS,
        tracer=None,  # noqa: ANN001 — Tracer | NullTracer
        step_index: int = 0,
    ) -> None:
        self.router = router
        self.sandbox = sandbox
        self.verifier = verifier
        self.workspace = workspace
        self.max_turns = max_turns
        self.tracer = tracer if tracer is not None else NullTracer()
        # ``step_index`` is mutable so a runtime walking ``contract.sequence``
        # can update it before each ``evaluate_morphism`` call. Defaults to 0.
        self.step_index = step_index

    def evaluate_morphism(
        self, block: SequenceStep, contract: ADCContract
    ) -> ComputationResult:
        block_started_at = time.time()
        self.tracer.emit(
            BlockStarted(
                block_id=block.step_id,
                step_index=self.step_index,
                started_at=block_started_at,
                wallclock_iso=_iso_now(),
            )
        )
        try:
            result = self._evaluate(block, contract)
        except Exception:  # noqa: BLE001 — boundary-level catch per contract
            tb = traceback.format_exc()
            result = TypeMismatch(
                step_id=block.step_id,
                trace=tb,
                failed_command=block.success_command,
                turn_count=0,
            )
        block_ended_at = time.time()
        self.tracer.emit(
            BlockEnded(
                block_id=block.step_id,
                step_index=self.step_index,
                outcome_kind=_outcome_kind(result),
                ended_at=block_ended_at,
                duration_ms=int((block_ended_at - block_started_at) * 1000),
                wallclock_iso=_iso_now(),
            )
        )
        return result

    def _evaluate(
        self, block: SequenceStep, contract: ADCContract
    ) -> ComputationResult:
        client = self.router.route(block.complexity)
        context = _build_initial_context(block, contract)
        recent_errors: list[str] = []

        for turn in range(self.max_turns):
            turn_started_at = time.time()
            self.tracer.emit(
                TurnStarted(
                    block_id=block.step_id,
                    turn_index=turn,
                    started_at=turn_started_at,
                    wallclock_iso=_iso_now(),
                )
            )
            # Bottom-Anchoring every turn — never cached, never skipped.
            context = bottom_anchor_global_rules(context, contract.global_rules)
            response = client.generate(
                context,
                tools=[],  # tool schemas are passed by the caller via low_level_tools
            )

            # Token accounting: emit LLMUsage if the response carries it.
            if response.usage is not None:
                self.tracer.emit(response.usage)

            yield_result = _maybe_yield(block, response, recent_errors)
            if yield_result is not None:
                self._emit_turn_ended(block.step_id, turn, turn_started_at)
                return yield_result

            # Dispatch any tool calls through the sandbox.
            for call in response.tool_calls:
                if call.name == "yield_to_architect":
                    # Already handled above; defensive guard.
                    continue
                argv = call.to_command()
                if not argv:
                    continue
                self.tracer.emit(
                    ToolCalled(
                        block_id=block.step_id,
                        turn_index=turn,
                        tool_name=call.name,
                        args_summary=_safe_json_dumps(call.arguments),
                        wallclock_iso=_iso_now(),
                    )
                )
                tool_started_at = time.time()
                tool_result = self.sandbox.run(argv, cwd=self.workspace.repo_root)
                tool_duration_ms = int((time.time() - tool_started_at) * 1000)
                self.tracer.emit(
                    ToolReturned(
                        block_id=block.step_id,
                        turn_index=turn,
                        tool_name=call.name,
                        exit_code=tool_result.exit_code,
                        output_summary=tool_result.output,
                        duration_ms=tool_duration_ms,
                        wallclock_iso=_iso_now(),
                    )
                )
                context.append(
                    _format_tool_result(call, tool_result.output, tool_result.exit_code)
                )
                if tool_result.exit_code != 0:
                    recent_errors.append(tool_result.output)

            outcome = self.verifier.verify(block)
            if outcome.passed:
                sha = self.workspace.commit(f"adc-harness: {block.step_id}")
                self._emit_turn_ended(block.step_id, turn, turn_started_at)
                return ProofSuccess(
                    git_sha=sha, step_id=block.step_id, summary=response.summary
                )

            recent_errors.append(outcome.trace)
            if detect_thrashing(tuple(recent_errors)):
                self.tracer.emit(
                    ThrashingDetected(
                        block_id=block.step_id,
                        turn_index=turn,
                        similarity_score=_thrashing_min_similarity(recent_errors),
                        wallclock_iso=_iso_now(),
                    )
                )
                self._emit_turn_ended(block.step_id, turn, turn_started_at)
                return Escalation(
                    step_id=block.step_id,
                    reason="thrashing_detected",
                    accumulated_trace=_concat_traces(recent_errors[-3:], ""),
                )
            context.append(_format_failure_for_next_turn(outcome))
            self._emit_turn_ended(block.step_id, turn, turn_started_at)

        return TypeMismatch(
            step_id=block.step_id,
            trace=_concat_traces(recent_errors[-3:], ""),
            failed_command=block.success_command,
            turn_count=self.max_turns,
        )

    def _emit_turn_ended(
        self, block_id: str, turn_index: int, turn_started_at: float
    ) -> None:
        ended_at = time.time()
        self.tracer.emit(
            TurnEnded(
                block_id=block_id,
                turn_index=turn_index,
                ended_at=ended_at,
                duration_ms=int((ended_at - turn_started_at) * 1000),
                wallclock_iso=_iso_now(),
            )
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


def _iso_now() -> str:
    """Return current UTC time as ISO 8601 string for ``wallclock_iso`` fields."""
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _outcome_kind(result: ComputationResult) -> str:
    """Map a ComputationResult variant to its BlockEnded.outcome_kind string."""
    if isinstance(result, ProofSuccess):
        return "proof_success"
    if isinstance(result, TypeMismatch):
        return "type_mismatch"
    if isinstance(result, Escalation):
        return "escalation"
    return "unknown"


def _safe_json_dumps(value: Any) -> str:
    """Best-effort JSON-encode for ToolCalled.args_summary; falls back to str()."""
    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(value)


def _thrashing_min_similarity(recent_errors: list[str]) -> float:
    """Compute the minimum pairwise similarity over the last 3 traces.

    Mirrors the metric ``detect_thrashing`` uses internally — exposed here so
    the trace event can record the score that tripped the breaker. Returns
    ``0.0`` if fewer than 3 traces are available.
    """
    if len(recent_errors) < 3:
        return 0.0
    last3 = recent_errors[-3:]
    return min(_ratio(last3[0], last3[1]), _ratio(last3[1], last3[2]))


def _ratio(a: str, b: str) -> float:
    """Levenshtein-derived similarity ratio in ``[0, 1]``.

    Matches the formula in :func:`adc_harness.circuit_breakers.detect_thrashing`:
    ``ratio(a, b) = 1 - levenshtein(a, b) / max(len(a), len(b))``. Implemented
    here so the worker doesn't depend on an internal name from circuit_breakers.
    """
    if a == b:
        return 1.0
    if not a and not b:
        return 1.0
    longest = max(len(a), len(b))
    if longest == 0:
        return 1.0
    # Simple O(n*m) Levenshtein. The traces are small (post-truncation 2000 chars).
    n, m = len(a), len(b)
    prev = list(range(m + 1))
    for i in range(1, n + 1):
        cur = [i] + [0] * m
        for j in range(1, m + 1):
            cur[j] = (
                prev[j - 1] if a[i - 1] == b[j - 1]
                else 1 + min(prev[j - 1], prev[j], cur[j - 1])
            )
        prev = cur
    distance = prev[m]
    return 1 - distance / longest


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
