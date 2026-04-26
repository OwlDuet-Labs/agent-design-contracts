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
