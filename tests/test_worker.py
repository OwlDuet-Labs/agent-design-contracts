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
