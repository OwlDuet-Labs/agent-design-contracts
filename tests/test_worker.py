"""Tests for src/adc_harness/worker.py — Phase 6 morphism evaluator.

Validates Parity for:
- adc-harness-runtime-agent-01 (MorphismEvaluator)
- adc-harness-runtime-algo-03  (Bottom-Anchoring of Global Rules)

Uses a fake LLM client and a real CumulativeVerifier so we exercise the actual
match/case dispatch and Coproduct return paths without an LLM dependency.
"""
from __future__ import annotations

import subprocess
from collections import deque
from typing import Any

from src.adc_harness.domain import (
    ADCContract,
    Escalation,
    ProofSuccess,
    SequenceStep,
    TypeMismatch,
)
from src.adc_harness.router import DynamicModelRouter
from src.adc_harness.sandbox import SandboxedEnvironment
from src.adc_harness.state import WorkspaceManager
from src.adc_harness.verifier import CumulativeVerifier
from src.adc_harness.worker import (
    GLOBAL_RULES_TAG,
    LLMResponse,
    Message,
    MorphismEvaluator,
    ToolCall,
    bottom_anchor_global_rules,
    format_global_rules_block,
)


# -----------------------------------------------------------------------------
# Test fakes
# -----------------------------------------------------------------------------


class _ScriptedClient:
    """LLM client whose responses are pre-scripted per turn.

    Captures every (context, tools) pair seen by ``generate`` so tests can
    assert on prompt assembly (e.g., bottom-anchoring discipline).
    """

    def __init__(self, responses: list[LLMResponse]) -> None:
        self._responses = deque(responses)
        self.calls: list[tuple[list[Message], list[dict[str, Any]]]] = []

    def generate(
        self, context: list[Message], tools: list[dict[str, Any]]
    ) -> LLMResponse:
        # Snapshot the context each turn so later turns cannot retroactively mutate it.
        self.calls.append((list(context), list(tools)))
        if not self._responses:
            return LLMResponse()
        return self._responses.popleft()


def _init_repo(path) -> str:
    cwd = str(path)
    subprocess.run(["git", "init", "-b", "main"], cwd=cwd, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"], cwd=cwd, check=True
    )
    subprocess.run(["git", "config", "user.name", "Test"], cwd=cwd, check=True)
    subprocess.run(["git", "config", "commit.gpgsign", "false"], cwd=cwd, check=True)
    (path / "seed.txt").write_text("seed\n")
    subprocess.run(["git", "add", "seed.txt"], cwd=cwd, check=True)
    subprocess.run(["git", "commit", "-m", "seed"], cwd=cwd, check=True, capture_output=True)
    return cwd


def _make_evaluator(tmp_path, client, max_turns: int = 12) -> MorphismEvaluator:
    cwd = _init_repo(tmp_path)
    sandbox = SandboxedEnvironment()
    workspace = WorkspaceManager(repo_root=cwd, sandbox=sandbox)
    verifier = CumulativeVerifier(repo_root=cwd, sandbox=sandbox)
    router = DynamicModelRouter(
        {
            "planning": client,
            "complex_logic": client,
            "routine_coding": client,
        }
    )
    return MorphismEvaluator(
        router=router,
        sandbox=sandbox,
        verifier=verifier,
        workspace=workspace,
        max_turns=max_turns,
    )


def _step(step_id: str, success_command: str) -> SequenceStep:
    return SequenceStep(
        step_id=step_id,
        description=f"step {step_id}",
        complexity="routine_coding",
        low_level_tools=("run_bash",),
        success_command=success_command,
    )


def _contract(rules: tuple[str, ...] = ()) -> ADCContract:
    return ADCContract(intent="test", global_rules=rules)


# -----------------------------------------------------------------------------
# bottom_anchor_global_rules
# -----------------------------------------------------------------------------


# adc-harness-runtime-algo-03
def test_bottom_anchor_idempotent() -> None:
    """Calling bottom-anchor twice yields one global-rules message at the tail."""
    rules = ("rule-a", "rule-b")
    ctx: list[Message] = [Message(role="user", content="hello")]
    once = bottom_anchor_global_rules(ctx, rules)
    twice = bottom_anchor_global_rules(once, rules)
    rules_count = sum(1 for m in twice if m.tag == GLOBAL_RULES_TAG)
    assert rules_count == 1
    assert twice[-1].tag == GLOBAL_RULES_TAG


def test_bottom_anchor_places_rules_last() -> None:
    rules = ("rule-a",)
    ctx: list[Message] = [
        Message(role="user", content="m1"),
        Message(role="assistant", content="m2"),
    ]
    out = bottom_anchor_global_rules(ctx, rules)
    assert out[-1].tag == GLOBAL_RULES_TAG
    # User and assistant messages preserved in order.
    assert out[0].content == "m1"
    assert out[1].content == "m2"


def test_format_global_rules_block_lists_rules() -> None:
    rendered = format_global_rules_block(("rule one", "rule two"))
    assert "rule one" in rendered
    assert "rule two" in rendered
    # Empty rules produces a placeholder, not a crash.
    assert "none defined" in format_global_rules_block(())


# -----------------------------------------------------------------------------
# evaluate_morphism dispatch
# -----------------------------------------------------------------------------


# -----------------------------------------------------------------------------
# Phase 8.5.1 — per-step max_tokens override plumbing
# adc-harness-core-datamodel-02 + worker forwarding
# -----------------------------------------------------------------------------


def test_worker_forwards_step_max_tokens_to_client(tmp_path) -> None:
    """``SequenceStep.max_tokens > 0`` is forwarded to ``client.generate(max_tokens=...)``.

    Phase 8.5.1: the worker calls ``client.generate(context, tools=[], max_tokens=N)``
    when the step declares an override. Clients that don't accept the kwarg
    (legacy fakes) get a TypeError-fallback retry without it.
    """

    captured: list[int | None] = []

    class _CapturingClient:
        def generate(
            self,
            context: list[Message],
            tools: list[dict[str, Any]],
            max_tokens: int | None = None,
        ) -> LLMResponse:
            captured.append(max_tokens)
            return LLMResponse(summary="done")

    client = _CapturingClient()
    evaluator = _make_evaluator(tmp_path, client)
    step = SequenceStep(
        step_id="01_overridden",
        complexity="routine_coding",
        low_level_tools=("run_bash",),
        success_command="true",
        max_tokens=24000,
    )
    result = evaluator.evaluate_morphism(step, _contract())
    assert isinstance(result, ProofSuccess)
    assert captured == [24000]


def test_worker_passes_none_when_step_has_no_override(tmp_path) -> None:
    """``SequenceStep.max_tokens == 0`` (default) → client receives ``None``."""

    captured: list[int | None] = []

    class _CapturingClient:
        def generate(
            self,
            context: list[Message],
            tools: list[dict[str, Any]],
            max_tokens: int | None = None,
        ) -> LLMResponse:
            captured.append(max_tokens)
            return LLMResponse(summary="done")

    client = _CapturingClient()
    evaluator = _make_evaluator(tmp_path, client)
    step = _step("01_default", "true")  # no max_tokens set → 0
    result = evaluator.evaluate_morphism(step, _contract())
    assert isinstance(result, ProofSuccess)
    assert captured == [None]


def test_worker_falls_back_when_legacy_client_lacks_max_tokens_kwarg(tmp_path) -> None:
    """Legacy clients without ``max_tokens`` kwarg keep working (TypeError fallback)."""

    legacy_calls: list[tuple[list[Message], list[dict[str, Any]]]] = []

    class _LegacyClient:
        def generate(
            self,
            context: list[Message],
            tools: list[dict[str, Any]],
        ) -> LLMResponse:
            legacy_calls.append((list(context), list(tools)))
            return LLMResponse(summary="done")

    client = _LegacyClient()
    evaluator = _make_evaluator(tmp_path, client)
    step = SequenceStep(
        step_id="01_legacy",
        complexity="routine_coding",
        low_level_tools=("run_bash",),
        success_command="true",
        max_tokens=24000,  # override is set, but client cannot accept it
    )
    result = evaluator.evaluate_morphism(step, _contract())
    assert isinstance(result, ProofSuccess)
    # The TypeError-fallback path called generate exactly once.
    assert len(legacy_calls) == 1


# -----------------------------------------------------------------------------
# Phase 8.5.4 — MAX_TURNS bump (12 → 20) + per-step max_turns override
# adc-harness-runtime-agent-01 + adc-harness-core-datamodel-02
# -----------------------------------------------------------------------------


def test_default_max_turns_is_20() -> None:
    """The class-level MAX_TURNS constant is 20 (Phase 8.5.4)."""
    from src.adc_harness import worker as worker_mod

    assert worker_mod.MAX_TURNS == 20


def test_default_max_turns_used_when_no_step_override(tmp_path) -> None:
    """A SequenceStep with ``max_turns=0`` (default) uses the worker's class-level default.

    Constructs the evaluator with the production default (no ``max_turns=``
    kwarg) and asserts the loop ran the class-level default count when
    exhausted. Uses 21 distinct LLM responses + a varying-output command so
    the breaker doesn't fire and we count the full 20 turns precisely.
    """
    from src.adc_harness import worker as worker_mod

    expected_default = worker_mod.MAX_TURNS
    # Pre-script enough responses to cover every turn.
    responses = [LLMResponse(summary=f"turn-{i}") for i in range(expected_default + 1)]
    client = _ScriptedClient(responses)
    # No max_turns= kwarg → MorphismEvaluator uses worker_mod.MAX_TURNS.
    cwd = _init_repo(tmp_path)
    sandbox = SandboxedEnvironment()
    workspace = WorkspaceManager(repo_root=cwd, sandbox=sandbox)
    verifier = CumulativeVerifier(repo_root=cwd, sandbox=sandbox)
    router = DynamicModelRouter(
        {
            "planning": client,
            "complex_logic": client,
            "routine_coding": client,
        }
    )
    evaluator = MorphismEvaluator(
        router=router,
        sandbox=sandbox,
        verifier=verifier,
        workspace=workspace,
    )
    cmd = (
        'sh -c \'python3 -c "import random; print(random.randrange(10**12))"; '
        "exit 1'"
    )
    result = evaluator.evaluate_morphism(_step("01_default_turns", cmd), _contract())
    assert isinstance(result, TypeMismatch)
    assert result.turn_count == expected_default


def test_max_turns_per_step_override(tmp_path) -> None:
    """``SequenceStep.max_turns > 0`` wins over the worker's class-level default.

    Constructs the evaluator with the standard worker default (20) but
    declares ``max_turns=3`` on the step. Asserts the loop ran exactly 3
    iterations (and the recorded ``turn_count`` reflects the override).
    """
    responses = [LLMResponse(summary=f"turn-{i}") for i in range(5)]
    client = _ScriptedClient(responses)
    # Use the production default ceiling — the override should still win.
    evaluator = _make_evaluator(tmp_path, client, max_turns=20)
    step = SequenceStep(
        step_id="02_override",
        description="step with tight per-step max_turns",
        complexity="routine_coding",
        low_level_tools=("run_bash",),
        success_command=(
            'sh -c \'python3 -c "import random; print(random.randrange(10**12))"; '
            "exit 1'"
        ),
        max_turns=3,
    )
    result = evaluator.evaluate_morphism(step, _contract())
    assert isinstance(result, TypeMismatch)
    assert result.turn_count == 3
    # And the client was called exactly 3 times — proves the loop bound.
    assert len(client.calls) == 3


# adc-harness-runtime-agent-01
def test_evaluate_returns_proof_success_on_pass(tmp_path) -> None:
    """Fake client that does nothing; a passing success_command yields ProofSuccess."""
    client = _ScriptedClient([LLMResponse(summary="implemented")])
    evaluator = _make_evaluator(tmp_path, client)
    result = evaluator.evaluate_morphism(
        _step("01_easy", "true"),
        _contract(),
    )
    assert isinstance(result, ProofSuccess)
    assert result.step_id == "01_easy"
    assert result.summary == "implemented"
    # A real git SHA is recorded.
    assert len(result.git_sha) == 40


def test_evaluate_returns_type_mismatch_on_max_turns(tmp_path) -> None:
    """A success_command that always fails with varying output exhausts MAX_TURNS.

    The traces vary across turns (we use ``date +%N`` style randomness via
    ``bash -c "echo $RANDOM; false"``) so detect_thrashing returns False and
    the loop runs all max_turns iterations before terminating as TypeMismatch.
    """
    # Generate 4 distinct LLM responses; max_turns=4 means 4 iterations.
    responses = [LLMResponse(summary=f"turn-{i}") for i in range(4)]
    client = _ScriptedClient(responses)
    evaluator = _make_evaluator(tmp_path, client, max_turns=4)
    # Use a command whose stdout differs every turn so thrashing isn't detected.
    cmd = (
        'sh -c \'python3 -c "import random; print(random.randrange(10**12))"; '
        "exit 1'"
    )
    result = evaluator.evaluate_morphism(_step("02_hard", cmd), _contract())
    assert isinstance(result, TypeMismatch)
    assert result.turn_count == 4
    assert result.step_id == "02_hard"


def test_evaluate_returns_escalation_on_thrashing(tmp_path) -> None:
    """Identical-failure traces across 3 turns trip the thrashing breaker."""
    responses = [LLMResponse(summary=f"turn-{i}") for i in range(12)]
    client = _ScriptedClient(responses)
    evaluator = _make_evaluator(tmp_path, client, max_turns=12)
    # Always exits 1 with the same output. detect_thrashing compares the
    # captured trace; identical traces yield ratio 1.0 across the board.
    cmd = "sh -c 'echo identical-error >&2; exit 1'"
    result = evaluator.evaluate_morphism(_step("03_thrash", cmd), _contract())
    assert isinstance(result, Escalation)
    assert result.reason == "thrashing_detected"
    assert result.step_id == "03_thrash"


def test_explicit_yield_returns_escalation(tmp_path) -> None:
    """A yield_to_architect tool call short-circuits to Escalation."""
    yield_call = ToolCall(
        name="yield_to_architect",
        arguments={"reason": "under_specified", "detail": "spec is ambiguous"},
    )
    client = _ScriptedClient([LLMResponse(tool_calls=(yield_call,))])
    evaluator = _make_evaluator(tmp_path, client)
    result = evaluator.evaluate_morphism(
        _step("04_yield", "true"),
        _contract(),
    )
    assert isinstance(result, Escalation)
    assert result.reason == "explicit_yield:under_specified"
    assert "spec is ambiguous" in result.accumulated_trace


def test_global_rules_re_anchored_each_turn(tmp_path) -> None:
    """Every LLM call sees exactly one global-rules message at the tail of its context."""
    rules = ("never delete files", "always commit")
    # Force three turns by pairing a varying-output failure with detect_thrashing
    # avoidance — use distinct outputs per turn.
    responses = [LLMResponse(summary=f"turn-{i}") for i in range(3)]
    client = _ScriptedClient(responses)
    evaluator = _make_evaluator(tmp_path, client, max_turns=3)
    cmd = (
        'sh -c \'python3 -c "import random; print(random.randrange(10**12))"; '
        "exit 1'"
    )
    evaluator.evaluate_morphism(_step("05_anchor", cmd), _contract(rules=rules))
    assert len(client.calls) == 3
    for ctx, _tools in client.calls:
        rules_msgs = [m for m in ctx if m.tag == GLOBAL_RULES_TAG]
        assert len(rules_msgs) == 1
        assert ctx[-1].tag == GLOBAL_RULES_TAG
        assert "never delete files" in ctx[-1].content


# -----------------------------------------------------------------------------
# match-exhaustiveness static check
# -----------------------------------------------------------------------------


# -----------------------------------------------------------------------------
# Phase 8.2.2 — assistant-turn persistence (amnesia fix)
# -----------------------------------------------------------------------------


def test_assistant_turn_persisted_in_context(tmp_path) -> None:
    """After turn 1, the next call's context must contain an assistant Message.

    The Phase 8.2.1 amnesia bug was: the worker dispatched a tool, dropped
    the assistant turn, and the next generate() saw no record of what
    Claude had just done — Claude reissued the same tool_use forever.
    With the fix, every generate() after turn 0 must observe the prior
    assistant turn (with its tool_use blocks) in its context.
    """
    # Turn 0 returns a run_bash tool call carrying assistant_blocks (mimics
    # what the real AnthropicClient now returns after Phase 8.2.2). Turn 1
    # returns no tool calls so the loop hits MAX_TURNS quickly.
    bash_call = ToolCall(
        name="run_bash",
        arguments={"command": "echo hi"},
        tool_use_id="toolu_test_001",
    )
    assistant_blocks_turn0 = (
        {"type": "text", "text": "I will run echo."},
        {
            "type": "tool_use",
            "id": "toolu_test_001",
            "name": "run_bash",
            "input": {"command": "echo hi"},
        },
    )
    responses = [
        LLMResponse(
            tool_calls=(bash_call,),
            summary="ran",
            assistant_blocks=assistant_blocks_turn0,
        ),
        # Turn 1 — should see the assistant turn from turn 0 in its context.
        LLMResponse(summary="done", assistant_blocks=()),
    ]
    client = _ScriptedClient(responses)
    evaluator = _make_evaluator(tmp_path, client, max_turns=2)
    # Use a success_command that always fails to force a second turn.
    evaluator.evaluate_morphism(
        _step("amnesia_fix", "false"),
        _contract(),
    )
    assert len(client.calls) >= 2
    # Turn 1's context (the second generate's first arg) must include an
    # assistant message carrying the tool_use block from turn 0.
    turn1_ctx = client.calls[1][0]
    assistant_msgs = [m for m in turn1_ctx if m.role == "assistant"]
    assert len(assistant_msgs) >= 1, (
        f"expected assistant turn persisted; got roles={[m.role for m in turn1_ctx]}"
    )
    # The assistant message must carry the original tool_use block intact.
    last_assistant = assistant_msgs[-1]
    assert last_assistant.content_blocks, "assistant turn missing content_blocks"
    tool_use_blocks = [
        b for b in last_assistant.content_blocks if b.get("type") == "tool_use"
    ]
    assert len(tool_use_blocks) == 1
    assert tool_use_blocks[0]["id"] == "toolu_test_001"
    assert tool_use_blocks[0]["name"] == "run_bash"


def test_tool_use_ids_correlated_in_user_results(tmp_path) -> None:
    """Each user(tool_result) message must reference the prior assistant's tool_use_id.

    Anthropic's API rejects with a 400 when a tool_result references an id
    not introduced by the prior assistant turn. The worker now collects
    tool_result blocks per turn and emits them as a single user message
    with content_blocks; each block must carry the originating
    tool_use_id verbatim.
    """
    bash_call = ToolCall(
        name="run_bash",
        arguments={"command": "ls"},
        tool_use_id="toolu_corr_42",
    )
    responses = [
        LLMResponse(
            tool_calls=(bash_call,),
            summary="listing",
            assistant_blocks=(
                {
                    "type": "tool_use",
                    "id": "toolu_corr_42",
                    "name": "run_bash",
                    "input": {"command": "ls"},
                },
            ),
        ),
        LLMResponse(summary="done", assistant_blocks=()),
    ]
    client = _ScriptedClient(responses)
    evaluator = _make_evaluator(tmp_path, client, max_turns=2)
    evaluator.evaluate_morphism(
        _step("corr_fix", "false"),
        _contract(),
    )
    # Inspect turn 1's context for the user(tool_result) message.
    turn1_ctx = client.calls[1][0]
    user_result_msgs = [
        m
        for m in turn1_ctx
        if m.role == "user" and m.content_blocks
    ]
    assert len(user_result_msgs) >= 1, (
        f"expected user message with tool_result blocks; got "
        f"roles={[(m.role, bool(m.content_blocks)) for m in turn1_ctx]}"
    )
    found_ids: set[str] = set()
    for msg in user_result_msgs:
        for block in msg.content_blocks:
            if block.get("type") == "tool_result":
                found_ids.add(block.get("tool_use_id", ""))
    assert "toolu_corr_42" in found_ids, (
        f"tool_use_id not propagated to tool_result; found ids={found_ids}"
    )


# -----------------------------------------------------------------------------
# match-exhaustiveness static check
# -----------------------------------------------------------------------------


def test_match_is_exhaustive_in_worker() -> None:
    """The worker module's matches over ComputationResult are exhaustive.

    Phase 7 introduces the AST checker; this test re-runs it against
    src/adc_harness/worker.py to assert ongoing compliance.
    """
    import pathlib

    from src.adc_harness._test_utils.match_check import check_match_exhaustiveness

    violations = check_match_exhaustiveness(
        pathlib.Path("src/adc_harness/worker.py"),
        sum_type="ComputationResult",
    )
    assert violations == [], f"unexpected match violations: {violations}"


# -----------------------------------------------------------------------------
# Phase 8.5.2 — workspace-stagnation signal threading into thrashing detector
# adc-harness-runtime-algo-01
# -----------------------------------------------------------------------------


def test_evaluator_passes_workspace_hashes_to_thrashing_detector(
    tmp_path, monkeypatch
) -> None:
    """The evaluator captures workspace hashes per turn and passes them to detect_thrashing.

    Phase 8.5.2: if the worker only passed errors, the breaker would
    over-fire on productive iteration. We monkeypatch detect_thrashing
    to capture its arguments and assert the hashes-tuple grows by 1
    per failing turn — the wiring contract.
    """
    captured_calls: list[tuple] = []

    import src.adc_harness.worker as worker_mod

    real_detector = worker_mod.detect_thrashing

    def _spy(
        errors,
        hashes=None,
        *,
        turns_since_last_write: int = 0,
        recent_minhash_jaccards=None,
    ):
        captured_calls.append((tuple(errors), None if hashes is None else tuple(hashes)))
        # Always return False so the loop runs to completion → easier to
        # assert N captures rather than racing the breaker.
        return False

    monkeypatch.setattr(worker_mod, "detect_thrashing", _spy)
    try:
        # 4 distinct LLM responses; 4 turns of failure → 4 detector calls.
        responses = [LLMResponse(summary=f"turn-{i}") for i in range(4)]
        client = _ScriptedClient(responses)
        evaluator = _make_evaluator(tmp_path, client, max_turns=4)
        # Always-failing command with varying output (so detect_thrashing
        # would have been called regardless of stagnation).
        cmd = (
            'sh -c \'python3 -c "import random; print(random.randrange(10**12))"; '
            "exit 1'"
        )
        evaluator.evaluate_morphism(_step("ws_hash_wiring", cmd), _contract())
    finally:
        monkeypatch.setattr(worker_mod, "detect_thrashing", real_detector)

    # 4 detector calls, one per failing turn.
    assert len(captured_calls) == 4
    # Each call's second arg must be a non-None tuple (Phase 8.5.2 contract).
    for errors, hashes in captured_calls:
        assert hashes is not None, "worker MUST pass workspace hashes (not None)"
        assert isinstance(hashes, tuple)
    # The hashes tuple grows monotonically: turn N call sees N hashes.
    for i, (_errors, hashes) in enumerate(captured_calls, start=1):
        assert len(hashes) == i, (
            f"turn {i}: expected {i} hashes recorded so far, got {len(hashes)}"
        )
    # The hashes captured are non-empty strings (compute_workspace_hash worked).
    last_hashes = captured_calls[-1][1]
    assert all(h for h in last_hashes), (
        f"all captured hashes must be non-empty; got {last_hashes!r}"
    )


# -----------------------------------------------------------------------------
# Phase 8.5.3 — third signal: turns_since_last_write bookkeeping in the worker
# adc-harness-runtime-algo-01
# -----------------------------------------------------------------------------


def _spy_thrashing_capture(monkeypatch, captured: list) -> None:
    """Install a detect_thrashing spy that records (errors, hashes, kwargs) per call.

    Always returns False so the loop runs to completion. The kwargs dict
    captures ``turns_since_last_write`` whenever the worker passes it (the
    Phase 8.5.3 contract — production callers MUST pass it as a kwarg).
    """
    import src.adc_harness.worker as worker_mod

    def _spy(
        errors,
        hashes=None,
        *,
        turns_since_last_write: int = 0,
        recent_minhash_jaccards=None,
    ):
        captured.append(
            (
                tuple(errors),
                None if hashes is None else tuple(hashes),
                {
                    "turns_since_last_write": turns_since_last_write,
                    "recent_minhash_jaccards": (
                        None
                        if recent_minhash_jaccards is None
                        else tuple(recent_minhash_jaccards)
                    ),
                },
            )
        )
        return False

    monkeypatch.setattr(worker_mod, "detect_thrashing", _spy)


def test_worker_tracks_turns_since_write_per_block(tmp_path, monkeypatch) -> None:
    """Worker MUST forward ``turns_since_last_write`` to detect_thrashing each turn.

    Phase 8.5.3 contract: the third positional/kwarg signal is supplied
    on every detector call from production. Default 0 from the breaker
    is not enough — the worker has to compute and pass it so the
    breaker can use the third-signal path.
    """
    captured: list = []
    _spy_thrashing_capture(monkeypatch, captured)

    # 4 plain LLM responses, no tool calls → no writes ever.
    responses = [LLMResponse(summary=f"turn-{i}") for i in range(4)]
    client = _ScriptedClient(responses)
    evaluator = _make_evaluator(tmp_path, client, max_turns=4)
    cmd = (
        'sh -c \'python3 -c "import random; print(random.randrange(10**12))"; '
        "exit 1'"
    )
    evaluator.evaluate_morphism(_step("turns_since_write_basic", cmd), _contract())

    # Detector called 4 times — once per failing turn.
    assert len(captured) == 4
    for _errors, _hashes, kwargs in captured:
        assert "turns_since_last_write" in kwargs, (
            "worker MUST pass turns_since_last_write as a keyword arg"
        )
        assert isinstance(kwargs["turns_since_last_write"], int)
        assert kwargs["turns_since_last_write"] >= 0


def test_turns_since_write_increments_on_unchanged_workspace(
    tmp_path, monkeypatch
) -> None:
    """No tool calls → no writes → counter monotonically increases.

    With LLMResponse carrying no tool_calls every turn, the worker dispatches
    nothing into the sandbox. The verifier still runs (and fails), but
    verification is not a write. So the post-state hash equals the prior
    post-state hash every turn, and ``turns_since_last_write`` increments
    by 1 each iteration (1, 2, 3, 4 across 4 turns).
    """
    captured: list = []
    _spy_thrashing_capture(monkeypatch, captured)

    responses = [LLMResponse(summary=f"turn-{i}") for i in range(4)]
    client = _ScriptedClient(responses)
    evaluator = _make_evaluator(tmp_path, client, max_turns=4)
    cmd = "sh -c 'echo same-output-each-turn; exit 1'"
    evaluator.evaluate_morphism(
        _step("turns_since_write_increments", cmd), _contract()
    )

    assert len(captured) == 4
    counters = [k["turns_since_last_write"] for _e, _h, k in captured]
    # Each successive turn should be at least as large as the prior — strictly
    # monotonic when the workspace really doesn't change. Allow >= rather than
    # strict > to handle the edge where compute_workspace_hash returns "" once
    # (degraded observability leaves the counter unchanged that turn).
    for i in range(1, len(counters)):
        assert counters[i] >= counters[i - 1], (
            f"counter must not decrease without a write; got {counters}"
        )
    # The strong claim: by turn 4 we should have seen the counter reach a
    # value of at least 3 (three consecutive non-write turns observed).
    assert max(counters) >= 3, (
        f"expected counter to reach >=3 across 4 read-only turns; got {counters}"
    )


def test_turns_since_write_resets_on_workspace_change(tmp_path, monkeypatch) -> None:
    """A tool call that writes a file → counter resets to 0 on that turn.

    Setup: turn 0 has a tool_call that writes a new file. Turns 1-3 have
    no tool calls. The captured ``turns_since_last_write`` series MUST
    show the value at turn 0's detector call equal to 0 (write happened
    this turn), and then increase across turns 1, 2, 3.
    """
    captured: list = []
    _spy_thrashing_capture(monkeypatch, captured)

    # Turn 0: write a file. Turns 1-3: no tool calls.
    write_call = ToolCall(
        name="run_bash",
        arguments={"command": "echo phase-8-5-3 > newfile.txt"},
    )
    responses = [
        LLMResponse(summary="turn-0", tool_calls=(write_call,)),
        LLMResponse(summary="turn-1"),
        LLMResponse(summary="turn-2"),
        LLMResponse(summary="turn-3"),
    ]
    client = _ScriptedClient(responses)
    evaluator = _make_evaluator(tmp_path, client, max_turns=4)
    # The success_command must keep failing so we get 4 detector calls.
    cmd = "sh -c 'echo identical; exit 1'"
    evaluator.evaluate_morphism(
        _step("turns_since_write_resets", cmd), _contract()
    )

    # 4 turns → 4 detector calls.
    assert len(captured) == 4
    counters = [k["turns_since_last_write"] for _e, _h, k in captured]
    # Turn 0 wrote → that turn's detector call sees counter == 0 (just wrote).
    assert counters[0] == 0, (
        f"turn 0 wrote; counter must be 0 at the detector call; got {counters}"
    )
    # Turns 1-3 didn't write → counter must increase from there.
    assert counters[1] >= 1, f"turn 1 (no write) expected >=1; got {counters}"
    assert counters[2] >= 2, f"turn 2 (no write) expected >=2; got {counters}"
    assert counters[3] >= 3, f"turn 3 (no write) expected >=3; got {counters}"


# -----------------------------------------------------------------------------
# Phase 8.5.6 — MinHash content-divergence signal: tracking, dispatch, emission
# adc-harness-runtime-algo-01 + adc-harness-tracing-dm-01
# -----------------------------------------------------------------------------


def test_worker_passes_minhash_jaccards_to_thrashing_detector(
    tmp_path, monkeypatch
) -> None:
    """Phase 8.5.6: the worker MUST pass ``recent_minhash_jaccards`` as a kwarg.

    Production callers MUST supply the new arg — without it the breaker
    falls back to the legacy three-signal path, which is precisely the
    over-firing behavior we're fixing.
    """
    captured: list = []
    _spy_thrashing_capture(monkeypatch, captured)

    responses = [LLMResponse(summary=f"turn-{i}") for i in range(4)]
    client = _ScriptedClient(responses)
    evaluator = _make_evaluator(tmp_path, client, max_turns=4)
    cmd = "sh -c 'echo same-output; exit 1'"
    evaluator.evaluate_morphism(
        _step("minhash_jaccard_dispatch", cmd), _contract()
    )

    assert len(captured) == 4
    for _errors, _hashes, kwargs in captured:
        assert "recent_minhash_jaccards" in kwargs, (
            "worker MUST pass recent_minhash_jaccards as a keyword arg"
        )
        # Each call gets a tuple of floats (or None on first turn before
        # any cross-turn measurement is possible — but the worker should
        # always supply a tuple, possibly empty).
        jaccards = kwargs["recent_minhash_jaccards"]
        assert jaccards is not None, (
            "worker MUST always supply a tuple, never None (Phase 8.5.6 contract)"
        )
        assert isinstance(jaccards, tuple)
        for j in jaccards:
            assert isinstance(j, float)
            assert 0.0 <= j <= 1.0, f"Jaccard out of [0,1]: {j}"


def test_worker_tracks_minhash_jaccards_across_turns(
    tmp_path, monkeypatch
) -> None:
    """Phase 8.5.6: the jaccards tuple grows by exactly 1 per failing turn.

    Mirrors the workspace_hashes growth contract from Phase 8.5.2 — turn N
    detector call sees N jaccards (one per cross-turn measurement after
    the pre-block baseline).
    """
    captured: list = []
    _spy_thrashing_capture(monkeypatch, captured)

    responses = [LLMResponse(summary=f"turn-{i}") for i in range(4)]
    client = _ScriptedClient(responses)
    evaluator = _make_evaluator(tmp_path, client, max_turns=4)
    cmd = "sh -c 'echo identical; exit 1'"
    evaluator.evaluate_morphism(
        _step("minhash_jaccard_growth", cmd), _contract()
    )

    assert len(captured) == 4
    for i, (_errors, _hashes, kwargs) in enumerate(captured, start=1):
        jaccards = kwargs["recent_minhash_jaccards"]
        assert len(jaccards) == i, (
            f"turn {i}: expected {i} jaccards recorded so far, got {len(jaccards)}"
        )


def test_worker_emits_minhash_jaccard_on_workspace_unchanged_event(
    tmp_path,
) -> None:
    """Phase 8.5.6: WorkspaceUnchanged events MUST carry the per-turn Jaccard.

    Drives the worker through 3 read-only failing turns (no tool calls).
    The post-state workspace is identical across turns → workspace_unchanged
    fires from turn 1 onward. Each emitted event MUST carry a non-default
    minhash_jaccard (since both turns produced identical .py content the
    Jaccard should be ~1.0).
    """
    from src.adc_harness.tracing import Tracer, WorkspaceUnchanged

    # IMPORTANT: trace dir MUST live OUTSIDE the workspace, otherwise the
    # JSONL file grows turn-over-turn (each Tracer.emit appends a line),
    # which `compute_workspace_hash` would see via `git status --porcelain
    # -uall` as a changing untracked file → false workspace_changed signal.
    # Phase 8.5.2's `.gitignore` discipline avoids this in production
    # (.adc/ is gitignored, so it doesn't show in porcelain), but the
    # bare-bones test repo has no .gitignore. Place the trace dir in a
    # sibling directory so it's invisible to the workspace.
    trace_dir = tmp_path.parent / "trace_phase_8_5_6"
    tracer = Tracer(trace_dir=trace_dir, run_id="phase-8-5-6-emit")

    responses = [LLMResponse(summary=f"turn-{i}") for i in range(3)]
    client = _ScriptedClient(responses)
    evaluator = _make_evaluator(tmp_path, client, max_turns=3)
    evaluator.tracer = tracer

    cmd = "sh -c 'echo same; exit 1'"
    try:
        evaluator.evaluate_morphism(
            _step("emit_minhash_jaccard", cmd), _contract()
        )
    finally:
        tracer.close()

    # Read the JSONL back and find any WorkspaceUnchanged events.
    import json

    trace_path = trace_dir / "run-phase-8-5-6-emit.jsonl"
    assert trace_path.exists(), "tracer should have written the JSONL"
    workspace_unchanged_events = []
    for line in trace_path.read_text().splitlines():
        if not line.strip():
            continue
        payload = json.loads(line)
        if payload.get("event_type") == "workspace_unchanged":
            workspace_unchanged_events.append(payload)

    assert workspace_unchanged_events, (
        "expected at least one WorkspaceUnchanged event over 3 read-only turns"
    )
    for evt in workspace_unchanged_events:
        assert "minhash_jaccard" in evt, (
            f"event MUST carry minhash_jaccard field; got {evt!r}"
        )
        j = evt["minhash_jaccard"]
        assert isinstance(j, float)
        assert 0.0 <= j <= 1.0, f"Jaccard out of [0,1]: {j}"
        # No .py writes happened across turns → Jaccard should be ~1.0.
        # Allow some slack for MinHash estimation noise.
        assert j >= 0.9, (
            f"read-only turns expected Jaccard >= 0.9; got {j}"
        )


# -----------------------------------------------------------------------------
# Phase 8.5.8c — pre-turn verifier short-circuit for satisfied gates
# -----------------------------------------------------------------------------


def test_evaluator_resolves_proof_success_immediately_on_pre_turn_verifier_pass(
    tmp_path,
) -> None:
    """A step whose expected_outputs already exist AND whose success_command
    passes pre-turn resolves to ProofSuccess WITHOUT spending any LLM turn.

    This is the refinement-baseline-preservation-gate case: the parent
    workspace pre-populated all required files and the parent's tests
    already pass; the gate's only job is to confirm both, which the
    pre-turn verifier short-circuit does in zero LLM turns.
    """
    # Pre-populate the file the step expects.
    (tmp_path / "app.py").write_text("def add(a, b):\n    return a + b\n")
    # Capture client calls — must be ZERO if short-circuit fires.
    client = _ScriptedClient([LLMResponse(summary="should_not_be_used")])
    evaluator = _make_evaluator(tmp_path, client)
    step = SequenceStep(
        step_id="00_baseline_preservation_gate",
        complexity="routine_coding",
        low_level_tools=("run_bash",),
        success_command="true",  # success_command trivially passes
        expected_outputs=("app.py",),
    )
    result = evaluator.evaluate_morphism(step, _contract())

    assert isinstance(result, ProofSuccess)
    assert result.step_id == "00_baseline_preservation_gate"
    assert result.summary == "pre_turn_verifier_passed"
    # Crucial assertion: ZERO LLM dispatches. The whole point of the
    # short-circuit is to spend no LLM dollars on a satisfied gate.
    assert len(client.calls) == 0, (
        f"expected 0 LLM calls (pre-turn short-circuit), got {len(client.calls)}"
    )


def test_evaluator_does_not_short_circuit_when_expected_output_missing(
    tmp_path,
) -> None:
    """If any declared expected_output is missing, the short-circuit MUST NOT fire.

    The short-circuit is conservative — it requires every declared output
    to exist BEFORE the first turn. A missing output means real work is
    needed and the worker enters its normal turn-driven dispatch loop.
    The post-turn verification will then keep failing (file still missing)
    until the loop terminates via thrashing or max_turns; this test only
    asserts the LLM was actually dispatched (proving no short-circuit).
    """
    # Do NOT create app.py — leave it missing.
    responses = [LLMResponse(summary=f"turn-{i}") for i in range(5)]
    client = _ScriptedClient(responses)
    evaluator = _make_evaluator(tmp_path, client, max_turns=5)
    step = SequenceStep(
        step_id="01_implement",
        complexity="routine_coding",
        low_level_tools=("run_bash",),
        success_command="true",
        expected_outputs=("app.py",),  # NOT pre-populated
    )
    result = evaluator.evaluate_morphism(step, _contract())

    # The crucial assertion: the LLM was actually dispatched at least once,
    # proving the short-circuit did NOT fire. (What the loop ultimately
    # returns — ProofSuccess if the LLM creates the file, Escalation if it
    # thrashes, TypeMismatch if turns exhaust — is independent of this
    # eligibility test.)
    assert len(client.calls) >= 1, (
        "expected ≥1 LLM call when expected_output is missing pre-turn"
    )
    # And we are NOT in the pre-turn fast-path summary state.
    if isinstance(result, ProofSuccess):
        assert result.summary != "pre_turn_verifier_passed"


def test_evaluator_does_not_short_circuit_when_step_has_no_expected_outputs(
    tmp_path,
) -> None:
    """A step with no expected_outputs is NOT eligible for the short-circuit.

    The short-circuit is opt-in via expected_outputs — the existing
    Phase 8.4 file-presence check is the per-step "I produced these files"
    contract, and only steps that opt into it are candidates for pre-turn
    satisfaction. Greenfield steps that test dispatch behavior with
    ``success_command="true"`` continue to dispatch the LLM normally.
    """
    client = _ScriptedClient([LLMResponse(summary="must_dispatch")])
    evaluator = _make_evaluator(tmp_path, client)
    step = _step("01_no_outputs", "true")  # no expected_outputs by default
    result = evaluator.evaluate_morphism(step, _contract())

    # The LLM was dispatched at least once.
    assert len(client.calls) >= 1
    assert isinstance(result, ProofSuccess)
    assert result.summary == "must_dispatch"


def test_eligible_for_pre_turn_shortcut_predicate(tmp_path) -> None:
    """Direct unit test for the eligibility predicate.

    Pure function over (block, repo_root) — no verifier call. Tests:
      - empty expected_outputs → False
      - all outputs exist → True
      - any output missing → False
      - directory output exists → True (existing dirs count, not just files)
    """
    from src.adc_harness.worker import _eligible_for_pre_turn_shortcut

    repo_root = str(tmp_path)
    (tmp_path / "app.py").write_text("x")
    (tmp_path / "tests").mkdir()

    # 1. Empty outputs → False.
    step_empty = _step("a", "true")
    assert step_empty.expected_outputs == ()
    assert _eligible_for_pre_turn_shortcut(step_empty, repo_root) is False

    # 2. All outputs exist → True.
    step_all_present = SequenceStep(
        step_id="b",
        complexity="routine_coding",
        low_level_tools=("run_bash",),
        success_command="true",
        expected_outputs=("app.py", "tests"),
    )
    assert _eligible_for_pre_turn_shortcut(step_all_present, repo_root) is True

    # 3. Any output missing → False.
    step_one_missing = SequenceStep(
        step_id="c",
        complexity="routine_coding",
        low_level_tools=("run_bash",),
        success_command="true",
        expected_outputs=("app.py", "missing.py"),
    )
    assert _eligible_for_pre_turn_shortcut(step_one_missing, repo_root) is False


def test_evaluator_short_circuit_extends_verifier_ledger(tmp_path) -> None:
    """A short-circuited step still extends the verifier ledger.

    The verifier ledger is the cumulative-intersection ground truth — every
    successfully-completed step's success_command joins the ledger so
    later steps re-verify it. A pre-turn short-circuit that bypasses the
    ledger update would silently drop a step from cross-step intersection
    checking, breaking the contract's regression-catch invariant.
    """
    (tmp_path / "app.py").write_text("def f(): pass\n")
    client = _ScriptedClient([LLMResponse(summary="unused")])
    evaluator = _make_evaluator(tmp_path, client)
    step = SequenceStep(
        step_id="00_gate",
        complexity="routine_coding",
        low_level_tools=("run_bash",),
        success_command="true",
        expected_outputs=("app.py",),
    )
    result = evaluator.evaluate_morphism(step, _contract())

    assert isinstance(result, ProofSuccess)
    # The verifier's ledger now contains the gate's command — proves the
    # short-circuit went through verifier.verify() (not just an isolated
    # path-existence test) and verifier.verify() extended the ledger as
    # documented at verifier.py line ~129.
    ledger_step_ids = [step_id for step_id, _cmd in evaluator.verifier.ledger]
    assert "00_gate" in ledger_step_ids
