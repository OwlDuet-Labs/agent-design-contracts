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
from .state import WorkspaceManager, compute_workspace_hash, compute_workspace_minhash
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
    WorkspaceUnchanged,
)
from .verifier import CumulativeVerifier, VerifierOutcome


MAX_TURNS: int = 20
"""Maximum LLM turns before exhaustion-as-TypeMismatch per the contract.

Phase 8.5.4: bumped 12 → 20. Tasks 2-3 (cli-tool, file-converter) of the
v5 sweep exhausted the prior 12-turn ceiling without thrashing — they were
making productive progress turn-over-turn but ran out of headroom. With the
Phase 8.4 file-presence pre-check + Phase 8.5 verification cadence, real
coding work needs ~14-18 turns; 20 gives a safety margin without
unboundedness. The three-signal thrashing detector is the bound that matters
for runaway loops; MAX_TURNS is a backstop for productive-but-slow runs.

Per-step override: ``SequenceStep.max_turns > 0`` wins over this default
(see ``MorphismEvaluator._evaluate``). ``0`` (the SequenceStep default)
means "use the worker's class-level ``max_turns``", which itself defaults
to this constant.
"""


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

    ``content_blocks`` is the structured-content escape hatch added in Phase
    8.2.2 so we can persist Anthropic ``tool_use`` and ``tool_result`` blocks
    verbatim across turns. When empty (the default, and the only shape used
    by every pre-8.2.2 caller and test), the legacy string ``content`` is the
    payload. When populated, the AnthropicClient emits the blocks verbatim
    instead of falling back to ``content`` — that's how we preserve the
    assistant turn (with its `tool_use_id`s) and the matching ``user``
    message carrying ``tool_result`` blocks. The pairing is what fixes the
    Phase 8.2.1 amnesia: Claude sees "I called run_bash with id X, then user
    returned tool_result for X" — a coherent prior turn it can build on.
    """

    role: str = ""
    content: str = ""
    tag: str = ""
    content_blocks: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True, slots=True)
class ToolCall:
    """A single tool invocation requested by the model.

    ``tool_use_id`` carries the Anthropic-assigned ``toolu_…`` correlation
    handle so the worker can build a matching ``tool_result`` block for the
    next user turn. Defaults to empty for backward compatibility with test
    fakes and pre-8.2.2 callers that constructed ``ToolCall`` by hand; the
    AnthropicClient always populates it from the SDK response.
    """

    name: str = ""
    arguments: dict[str, Any] = field(default_factory=dict)
    tool_use_id: str = ""

    def to_command(self) -> list[str]:
        """Produce a shell argv for ``run_bash``-style tools.

        For the worker's purposes, ``run_bash`` carries a ``command`` argument
        that the model expects to run *through* a shell — heredocs, redirects
        (``>``, ``>>``), pipes (``|``), boolean chains (``&&``, ``||``),
        command substitution (``$(...)``), and env-var expansion all have to
        work because Claude relies on them to write files and inspect the
        workspace. The earlier ``shlex.split`` path turned every such command
        into a misparsed argv (e.g. ``cat: >: No such file or directory``)
        and broke Phase 8.2 task-001 on step 1.

        Wrapping as ``["bash", "-c", command]`` defers parsing to the shell,
        which is the only POSIX-correct way to dispatch these constructs.
        ``SandboxedEnvironment.run`` then ``execvp``'s ``bash`` directly under
        the existing PTY discipline, so the timeout, truncation, and
        stdin-interception invariants are preserved unchanged.

        Other tools (read_file, etc.) are not run as subprocesses — they're
        handled by tool-specific dispatch in the worker; this method services
        the bash case only.
        """
        if self.name in {"run_bash", "bash", "shell"}:
            command = self.arguments.get("command", "")
            if not command:
                return []
            return ["bash", "-c", command]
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

    ``assistant_blocks`` is the verbatim Anthropic content-block list from
    the SDK response (text blocks + tool_use blocks, normalized to plain
    dicts). Added in Phase 8.2.2 so the worker can re-emit the assistant
    turn into the next call's context — without it, Claude has no memory of
    the tool_use it just issued and the API receives orphaned tool_result
    blocks that lose their meaning. Test fakes may leave this empty and the
    worker degrades gracefully (no assistant turn appended), preserving
    backward-compat with every pre-8.2.2 ScriptedClient.
    """

    tool_calls: tuple[ToolCall, ...] = ()
    summary: str = ""
    usage: LLMUsage | None = None
    assistant_blocks: tuple[dict[str, Any], ...] = ()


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
    """Build a legacy single-tool-result Message (string-content variant).

    Retained for backward compatibility with callers / tests that don't
    care about Anthropic's tool_use_id correlation. The Phase 8.2.2 worker
    no longer uses this — see ``_build_tool_result_block`` for the
    structured-block variant the worker now appends as a single user turn
    after each batch of tool dispatches.
    """
    body = (
        f"tool={call.name}\nexit_code={exit_code}\noutput:\n{sandbox_output}"
    )
    return Message(role="tool", content=body, tag=f"tool:{call.name}")


def _build_tool_result_block(
    call: ToolCall, sandbox_output: str, exit_code: int
) -> dict[str, Any]:
    """Build one Anthropic ``tool_result`` content block for a tool dispatch.

    Each block carries the originating ``tool_use_id`` so the API can
    correlate it with the prior assistant turn's ``tool_use`` of the same
    id. ``is_error`` is set when the sandbox returned a non-zero exit so
    Claude sees the result framed as a tool failure (per the Anthropic
    SDK convention) without us having to munge the body text.

    The body itself is the raw sandbox output — Claude's prompt-caching
    behavior tolerates this fine since the prefix invariants are about the
    system + tool-schema prefix, not the per-turn user content.
    """
    block: dict[str, Any] = {
        "type": "tool_result",
        "tool_use_id": call.tool_use_id,
        "content": sandbox_output,
    }
    if exit_code != 0:
        block["is_error"] = True
    return block


def _build_assistant_message(response: LLMResponse) -> Message | None:
    """Construct an ``assistant`` Message from the LLM's response blocks.

    Returns ``None`` when the response carries no structured blocks — that's
    the test-fake / pre-8.2.2 path where ``ScriptedClient`` returns
    ``LLMResponse(tool_calls=...)`` without ``assistant_blocks``. Returning
    None tells the worker to skip the append; the test's existing
    expectations about context shape stay intact.

    When blocks ARE present, we wrap them in a Message with
    ``content_blocks`` set so the AnthropicClient's ``_format_messages``
    emits them verbatim (preserving each ``tool_use`` block's id, which is
    what fixes the amnesia).
    """
    if not response.assistant_blocks:
        return None
    return Message(
        role="assistant",
        content_blocks=response.assistant_blocks,
        tag="assistant_turn",
    )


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
        step_started_at: float = 0.0,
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
        # ``step_started_at`` is a wall-clock timestamp (``time.time()``)
        # recorded by the runtime immediately before the worker begins a
        # step. It is the freshness threshold used by ``CumulativeVerifier``'s
        # file-presence pre-check (Phase 8.4). Wall-clock is required because
        # filesystem ``st_mtime`` is wall-clock; comparing a monotonic value
        # against ``mtime`` is a category error. Default ``0.0`` makes any
        # pre-existing file count as fresh, preserving backwards compatibility
        # for callers that do not set this field.
        self.step_started_at = step_started_at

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
        # Phase 8.5.2: track workspace content hash per turn so the thrashing
        # detector can fire on the AND of (similar errors) ∧ (no net file
        # change). See ``[Algorithm: detect_thrashing]`` for the rationale.
        # An empty hash signals "unable to compute" and is treated as
        # "unknown" — it does not contribute to the stagnation signal.
        recent_workspace_hashes: list[str] = []
        # Phase 8.5.3: track consecutive turns since the worker last wrote to
        # the workspace. Reset to 0 on any turn whose post-state hash differs
        # from the prior post-state hash (a write occurred). Increment on any
        # turn whose post-state hash equals the prior (no write — pure
        # read/verify). The initial baseline is the pre-block workspace hash;
        # turn 0 compares its post-state to that baseline. Empty hashes
        # (compute failure) leave the counter unchanged — we lack evidence
        # to claim either way. This is the third signal for detect_thrashing
        # that prevents false-positive escalation on productive verification
        # loops (3 reads in a row != thrashing if interleaved with edits).
        turns_since_last_write: int = 0
        baseline_workspace_hash: str = compute_workspace_hash(
            self.workspace.repo_root, self.sandbox
        )
        # Phase 8.5.6: track per-turn workspace MinHash signatures and the
        # pairwise Jaccard scores between consecutive turns. The MinHash
        # objects are held in memory only (not serialized into the trace);
        # only the Jaccard floats reach the detector and the JSONL stream.
        # The baseline MinHash is the pre-block snapshot; turn 0 computes
        # its post-state MinHash and the Jaccard against this baseline goes
        # into ``recent_minhash_jaccards[0]``. Each successive turn appends
        # one Jaccard. Empty MinHash on either side → Jaccard 0.0 (no
        # content overlap), which conservatively does NOT contribute to
        # the stagnation signal. Lazy import keeps the worker importable
        # without datasketch when only legacy tests run.
        baseline_workspace_minhash = compute_workspace_minhash(
            self.workspace.repo_root
        )
        recent_workspace_minhashes: list = [baseline_workspace_minhash]
        recent_minhash_jaccards: list[float] = []

        # Phase 8.5.4: per-step max_turns override. ``block.max_turns > 0``
        # wins over the worker's class-level default; ``0`` (the SequenceStep
        # default) means "use the worker default". Mirrors the Phase 8.5.1
        # max_tokens pattern.
        effective_max_turns = block.max_turns if block.max_turns > 0 else self.max_turns

        # Phase 8.5.8c — pre-turn verifier short-circuit for satisfied gates.
        #
        # Some steps are satisfied by the workspace state BEFORE any LLM
        # turn runs. The canonical case is a refinement
        # ``00_baseline_preservation_gate``: the parent workspace already
        # satisfies ``success_command`` (e.g. ``uv run pytest tests/``)
        # and the gate's only job is to confirm that. Without this
        # short-circuit the worker spends LLM turns making the model "do"
        # something for a step that needs no work, then either thrashes
        # (model issues redundant ``ls`` commands until the breaker fires)
        # or exhausts MAX_TURNS.
        #
        # Eligibility rule: short-circuit ONLY when the step declares
        # ``expected_outputs`` AND every declared output already exists on
        # disk. This narrowly targets refinement gates (which always
        # declare expected_outputs and inherit them from the parent
        # workspace) without affecting greenfield tests that use
        # ``success_command="true"`` purely to assert dispatch behavior —
        # those steps don't declare expected_outputs and so won't trigger
        # the short-circuit.
        #
        # We pass ``step_started_at=0.0`` to the verifier so its
        # file-presence freshness check passes trivially (any real mtime
        # is > 0). The freshness check is meant to catch "the LLM didn't
        # write the files this step", which is meaningful only AFTER the
        # first turn. Pre-turn, we only care that the success_command and
        # cumulative ledger are currently green. Any subsequent in-loop
        # verify still uses ``self.step_started_at`` so freshness is
        # enforced for post-turn outcomes.
        if _eligible_for_pre_turn_shortcut(block, self.workspace.repo_root):
            pre_turn_outcome = self.verifier.verify(block, step_started_at=0.0)
            if pre_turn_outcome.passed:
                sha = self.workspace.commit(f"adc-harness: {block.step_id}")
                return ProofSuccess(
                    git_sha=sha,
                    step_id=block.step_id,
                    summary="pre_turn_verifier_passed",
                )

        for turn in range(effective_max_turns):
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
            # Phase 8.5.1: forward optional per-step max_tokens override.
            # Use TypeError fallback so test fakes / older LLMClient
            # implementations whose generate() does not accept max_tokens
            # still work — they simply ignore the override and use their
            # own default ceiling.
            step_max_tokens = block.max_tokens if block.max_tokens > 0 else None
            try:
                response = client.generate(
                    context,
                    tools=[],  # tool schemas are passed by the caller via low_level_tools
                    max_tokens=step_max_tokens,
                )
            except TypeError:
                # Backwards-compat: client.generate doesn't accept max_tokens kwarg.
                response = client.generate(
                    context,
                    tools=[],
                )

            # Token accounting: emit LLMUsage if the response carries it.
            if response.usage is not None:
                self.tracer.emit(response.usage)

            yield_result = _maybe_yield(block, response, recent_errors)
            if yield_result is not None:
                self._emit_turn_ended(block.step_id, turn, turn_started_at)
                return yield_result

            # Phase 8.2.2 — persist the assistant turn so the next call sees
            # the prior tool_use blocks. Without this Claude has amnesia and
            # re-issues the same tool call every turn until thrashing fires.
            assistant_msg = _build_assistant_message(response)
            if assistant_msg is not None:
                context.append(assistant_msg)

            # Dispatch any tool calls through the sandbox. Each dispatch
            # produces one structured tool_result block carrying the
            # originating tool_use_id; we collect them and emit them as a
            # single user turn so the API's invariant (each assistant
            # tool_use is followed by a user tool_result for the same id) is
            # preserved.
            tool_result_blocks: list[dict[str, Any]] = []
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
                # Structured-block path (used in production with the real
                # AnthropicClient): collect tool_result blocks for one
                # combined user turn.
                if call.tool_use_id:
                    tool_result_blocks.append(
                        _build_tool_result_block(
                            call, tool_result.output, tool_result.exit_code
                        )
                    )
                else:
                    # Legacy / test-fake path: ToolCall has no tool_use_id
                    # because the test didn't populate one. Fall back to the
                    # pre-8.2.2 single-message format so existing tests
                    # (test_worker.py uses ScriptedClient with bare ToolCall)
                    # keep passing without modification.
                    context.append(
                        _format_tool_result(
                            call, tool_result.output, tool_result.exit_code
                        )
                    )
                if tool_result.exit_code != 0:
                    recent_errors.append(tool_result.output)

            # Emit the combined user turn with tool_result blocks (production
            # path). For test fakes that left tool_use_id empty above this
            # list will be empty and we skip the append entirely.
            if tool_result_blocks:
                context.append(
                    Message(
                        role="user",
                        content_blocks=tuple(tool_result_blocks),
                        tag="tool_results_turn",
                    )
                )

            outcome = self.verifier.verify(
                block, step_started_at=self.step_started_at
            )
            if outcome.passed:
                sha = self.workspace.commit(f"adc-harness: {block.step_id}")
                self._emit_turn_ended(block.step_id, turn, turn_started_at)
                return ProofSuccess(
                    git_sha=sha, step_id=block.step_id, summary=response.summary
                )

            recent_errors.append(outcome.trace)
            # Phase 8.5.2: record the workspace content hash AFTER this turn's
            # tool dispatches and verification. This is the post-state of the
            # tree the worker leaves behind for the next turn — exactly the
            # signal the two-signal AND in detect_thrashing wants.
            ws_hash = compute_workspace_hash(
                self.workspace.repo_root, self.sandbox
            )
            # Phase 8.5.3: maintain turns_since_last_write. Compare this
            # turn's post-state hash to the prior post-state hash (or the
            # pre-block baseline on turn 0). A change means a write happened
            # this turn → reset to 0. No change means no write → increment.
            # Empty hash on either side = "unknown"; leave counter untouched
            # rather than misclassify as a write or a non-write.
            prior_hash = (
                recent_workspace_hashes[-1]
                if recent_workspace_hashes
                else baseline_workspace_hash
            )
            if ws_hash and prior_hash:
                if ws_hash != prior_hash:
                    turns_since_last_write = 0
                else:
                    turns_since_last_write += 1
            # else: at least one hash is empty — observability degraded;
            # leave counter at its current value (conservative).
            recent_workspace_hashes.append(ws_hash)

            # Phase 8.5.6: compute the post-state MinHash and the pairwise
            # Jaccard against the prior turn's MinHash (or the pre-block
            # baseline on turn 0). The Jaccard feeds the new content-
            # divergence signal in detect_thrashing — Jaccard ≥ 0.9 means
            # Claude is producing the same content as the prior turn.
            # MinHash failure is degraded-to-0.0 Jaccard (treated as
            # "no overlap" → conservatively does NOT contribute to the
            # stagnation signal).
            current_minhash = compute_workspace_minhash(
                self.workspace.repo_root
            )
            prior_minhash = recent_workspace_minhashes[-1]
            try:
                turn_jaccard = float(current_minhash.jaccard(prior_minhash))
            except Exception:  # noqa: BLE001 — observability primitive must not abort the loop
                turn_jaccard = 0.0
            recent_minhash_jaccards.append(turn_jaccard)
            recent_workspace_minhashes.append(current_minhash)

            # Emit WorkspaceUnchanged when consecutive turns produce
            # identical hashes — observability-only signal independent of
            # whether the breaker ultimately fires. The check requires
            # at least 2 recorded hashes (this turn + prior); if the prior
            # is empty (compute failure) we skip emission rather than emit
            # a misleading "unchanged" event. The event also carries the
            # current ``turns_since_write`` and ``minhash_jaccard`` so a
            # benchmark consumer can see all three signals independent of
            # the breaker firing.
            if (
                len(recent_workspace_hashes) >= 2
                and ws_hash
                and recent_workspace_hashes[-2] == ws_hash
            ):
                self.tracer.emit(
                    WorkspaceUnchanged(
                        block_id=block.step_id,
                        turn_index=turn,
                        workspace_hash=ws_hash,
                        turns_since_write=turns_since_last_write,
                        minhash_jaccard=turn_jaccard,
                        wallclock_iso=_iso_now(),
                    )
                )
            if detect_thrashing(
                tuple(recent_errors),
                tuple(recent_workspace_hashes),
                turns_since_last_write=turns_since_last_write,
                recent_minhash_jaccards=tuple(recent_minhash_jaccards),
            ):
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
            turn_count=effective_max_turns,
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


def _eligible_for_pre_turn_shortcut(block: SequenceStep, repo_root: str) -> bool:
    """Predicate: is this step a candidate for pre-turn verifier short-circuit?

    A step qualifies when (a) it declares at least one ``expected_outputs``
    path AND (b) every declared path resolves to an existing file or
    directory on disk before any LLM turn runs.

    This narrowly targets the refinement-gate case (parent workspace
    pre-populates ``app.py`` / ``tests/`` and the gate's job is just to
    confirm those still satisfy the success command). Greenfield steps
    that don't declare expected_outputs — which includes every existing
    test fake using ``success_command="true"`` — are NOT eligible, so
    those tests remain orthogonal to this fast path.

    Returning True does NOT itself guarantee a short-circuit; the caller
    still runs the verifier (with the freshness check disabled) and only
    short-circuits on ``passed=True``. The two-stage design keeps the
    expensive sandbox call out of the predicate so unit tests can exercise
    eligibility without touching the verifier.
    """
    import pathlib

    if not block.expected_outputs:
        return False
    for rel_path in block.expected_outputs:
        abs_path = pathlib.Path(repo_root) / rel_path
        if not abs_path.exists():
            return False
    return True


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
    # Phase 8.2.2 helpers exported for test introspection.
    "_build_assistant_message",
    "_build_tool_result_block",
]
