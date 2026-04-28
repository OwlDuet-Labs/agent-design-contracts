"""Tests for HarnessManager refine and refactor modes (Phase 8.5.7).

Validates Parity for:
- adc-harness-manager-agent-01 (HarnessManager — 4 modes)
- adc-harness-manager-algo-03 (RefineMode)
- adc-harness-manager-algo-04 (RefactorMode)

NO LLM CALLS — all tests use scripted bridge fakes (the same pattern as
``tests/test_harness_manager.py``).
"""
from __future__ import annotations

from collections import deque
from pathlib import Path

import pytest

from src.adc_harness.domain import (
    Escalation,
    ProofSuccess,
    SequenceStep,
    TypeMismatch,
)
from src.adc_harness.manager.bridge import CompilerPanic
from src.adc_harness.manager.contract_schema import (
    INHERITED_GLOBAL_RULES,
    DraftContract,
)
from src.adc_harness.manager.loop import run_manager_loop
from src.adc_harness.manager.mutator import MAX_MUTATIONS
from src.adc_harness.manager.refactor import (
    TEMP_CONTRACT_DIRECTORY,
    RefactorRequest,
    finalize_refactor,
    is_refactor_mode,
    temp_contract_path_for,
)
from src.adc_harness.manager.refine import (
    RefineRequest,
    apply_refinement_baseline,
    is_refine_mode,
)


def _step(step_id: str = "04_complex") -> SequenceStep:
    return SequenceStep(
        step_id=step_id,
        description="big step",
        complexity="complex_logic",
        low_level_tools=("read_file", "edit_hunk", "run_bash"),
        success_command="pytest tests/test_x.py",
    )


def _draft(rules: tuple[str, ...] = INHERITED_GLOBAL_RULES) -> DraftContract:
    return DraftContract(
        intent="x",
        global_rules=rules,
        sequence=(_step(),),
    )


class _ScriptedBridge:
    def __init__(self, results: list) -> None:
        self._results = deque(results)
        self.calls: list[str] = []

    def __call__(self, contract_path: str):
        self.calls.append(contract_path)
        if not self._results:
            return ProofSuccess(git_sha="z" * 40, step_id="auto")
        return self._results.popleft()


# =============================================================================
# REFINE MODE
# =============================================================================


def test_refine_mode_proof_success_terminates() -> None:
    """A refined contract that compiles cleanly returns proof_success."""
    bridge = _ScriptedBridge([ProofSuccess(git_sha="r" * 40, step_id="04_complex")])
    outcome = run_manager_loop(
        _draft(),
        contract_path="/tmp/refined.yaml",
        bridge=bridge,
        mode="refine",
    )
    assert outcome.status == "proof_success"
    assert outcome.invocations == 1
    assert outcome.mutation_history == ()


def test_refine_mode_type_mismatch_forwards_to_user() -> None:
    """In refine mode, TypeMismatch is terminal: do NOT mutate.

    The refiner role has already done its work; re-running the mutator
    would re-litigate the refiner's output. Forward to user so the next
    refiner cycle can revise.
    """
    bridge = _ScriptedBridge(
        [
            TypeMismatch(
                step_id="04_complex",
                trace="boom",
                failed_command="pytest",
                turn_count=1,
            ),
            # If the loop incorrectly re-invoked the bridge, this would be
            # the next return — but it MUST NOT be reached.
            ProofSuccess(git_sha="b" * 40, step_id="04_complex"),
        ]
    )
    outcome = run_manager_loop(
        _draft(),
        contract_path="/tmp/refined.yaml",
        bridge=bridge,
        mode="refine",
    )
    assert outcome.status == "halted_on_mismatch"
    assert outcome.invocations == 1  # bridge called exactly once
    assert outcome.mutation_history == ()


def test_refine_mode_compiler_panic_no_retry() -> None:
    """CompilerPanic surfaces immediately in refine mode (same as all modes)."""
    bridge = _ScriptedBridge(
        [
            CompilerPanic(
                exit_code=139,
                stderr_tail="seg fault",
                contract_path="/tmp/refined.yaml",
                invocation_command=("python", "-m", "adc_harness.runtime"),
            )
        ]
    )
    outcome = run_manager_loop(_draft(), "/tmp/refined.yaml", bridge=bridge, mode="refine")
    assert outcome.status == "panic"
    assert outcome.invocations == 1


def test_refine_request_parses_from_handoff_instructions() -> None:
    """RefineRequest extracts target_contract_id + prompt + rationale."""
    instructions = {
        "mode": "refine",
        "prompt": "extend adc-payment-001 to require email verification",
        "target_contract_id": "adc-payment-001",
        "rationale": "iterative refinement",
    }
    req = RefineRequest.from_instructions(instructions)
    assert req.target_contract_id == "adc-payment-001"
    assert req.refinement_prompt == "extend adc-payment-001 to require email verification"
    assert req.rationale == "iterative refinement"


def test_refine_request_handles_missing_fields() -> None:
    """Defensive parsing: missing fields produce empty defaults, not crashes."""
    req = RefineRequest.from_instructions({})
    assert req.target_contract_id == ""
    assert req.refinement_prompt == ""
    assert req.rationale == ""


def test_apply_refinement_baseline_restores_dropped_inherited_rules() -> None:
    """If the refiner silently strips an inherited rule, the baseline puts it back."""
    parent = _draft(rules=INHERITED_GLOBAL_RULES)
    # Refined contract dropped one inherited rule (PARANOID I/O):
    refined = DraftContract(
        intent="refined",
        global_rules=tuple(r for r in INHERITED_GLOBAL_RULES if "PARANOID" not in r),
        sequence=(_step(),),
    )
    merged = apply_refinement_baseline(parent, refined)
    # All five inherited rules must survive.
    blob = "\n".join(merged.global_rules)
    for inherited in INHERITED_GLOBAL_RULES:
        assert inherited in blob, f"inherited rule {inherited!r} dropped after refinement"
    # The refined intent and sequence are preserved.
    assert merged.intent == "refined"
    assert merged.sequence == refined.sequence


def test_apply_refinement_baseline_preserves_refiner_additions() -> None:
    """Refiner-added rules survive the baseline merge."""
    parent = _draft(rules=INHERITED_GLOBAL_RULES)
    refiner_addition = "PROJECT-SPECIFIC: every endpoint must require auth headers"
    refined = DraftContract(
        intent="refined",
        global_rules=INHERITED_GLOBAL_RULES + (refiner_addition,),
        sequence=(_step(),),
    )
    merged = apply_refinement_baseline(parent, refined)
    assert refiner_addition in merged.global_rules


def test_is_refine_mode_predicate() -> None:
    assert is_refine_mode("refine") is True
    assert is_refine_mode("novel") is False
    assert is_refine_mode("routine") is False
    assert is_refine_mode("refactor") is False


# =============================================================================
# REFACTOR MODE
# =============================================================================


def test_refactor_mode_proof_success_terminates() -> None:
    """A refactor temp contract that compiles cleanly returns proof_success."""
    bridge = _ScriptedBridge([ProofSuccess(git_sha="f" * 40, step_id="04_complex")])
    outcome = run_manager_loop(
        _draft(),
        contract_path="/tmp/contracts/refactoring/refactor-foo-adc-001.md",
        bridge=bridge,
        mode="refactor",
    )
    assert outcome.status == "proof_success"
    assert outcome.invocations == 1


def test_refactor_mode_mutates_on_type_mismatch_like_novel() -> None:
    """Refactor mode allows the same mutation cycle as novel mode.

    The temp coordination contract is exploratory by definition — the
    refactorer DRAFTED it specifically for this run. Mutations here are
    appropriate (decompose / tighten / clarify / prepend); they do NOT
    re-litigate a user-supplied artifact (refine mode's case).
    """
    bridge = _ScriptedBridge(
        [
            TypeMismatch(
                step_id="04_complex",
                trace="boom",
                failed_command="pytest",
                turn_count=12,
            ),
            ProofSuccess(git_sha="g" * 40, step_id="04_complex_part_a"),
        ]
    )
    written: list[tuple[str, DraftContract]] = []

    def _writer(path: str, draft: DraftContract) -> None:
        written.append((path, draft))

    outcome = run_manager_loop(
        _draft(),
        contract_path="/tmp/contracts/refactoring/refactor-foo-adc-001.md",
        bridge=bridge,
        write_contract=_writer,
        mode="refactor",
    )
    assert outcome.status == "proof_success"
    assert outcome.invocations == 2
    assert len(outcome.mutation_history) == 1
    # Same mutation rules as novel mode.
    assert outcome.mutation_history[0].rule_applied == "decompose"
    assert len(written) == 1


def test_refactor_request_parses_from_handoff_instructions() -> None:
    """RefactorRequest extracts target_modules + prompt + rationale."""
    instructions = {
        "mode": "refactor",
        "prompt": "consolidate validation logic",
        "target_modules": ["src/foo.py", "src/bar.py"],
        "rationale": "duplicate validation across two modules",
    }
    req = RefactorRequest.from_instructions(instructions)
    assert req.target_modules == ("src/foo.py", "src/bar.py")
    assert req.refactor_prompt == "consolidate validation logic"
    assert req.is_valid()


def test_refactor_request_invalid_when_target_modules_empty() -> None:
    """A refactor without target_modules is mis-routed and must be flagged."""
    req = RefactorRequest.from_instructions({"prompt": "refactor stuff"})
    assert req.target_modules == ()
    assert req.is_valid() is False


def test_temp_contract_path_for_uses_canonical_directory() -> None:
    """The temp contract lands under contracts/refactoring/ per the role spec."""
    workspace = Path("/proj/root")
    path = temp_contract_path_for(workspace, "auth-cleanup")
    assert TEMP_CONTRACT_DIRECTORY in str(path)
    assert path.name == "refactor-auth-cleanup-adc-001.md"
    assert path.parent == workspace / TEMP_CONTRACT_DIRECTORY


def test_temp_contract_path_handles_sequence_collision() -> None:
    """Multiple concurrent refactors get distinct sequence numbers."""
    workspace = Path("/proj/root")
    p1 = temp_contract_path_for(workspace, "feature-a", sequence=1)
    p2 = temp_contract_path_for(workspace, "feature-b", sequence=2)
    assert p1 != p2
    assert "001" in p1.name
    assert "002" in p2.name


def test_temp_contract_path_sanitizes_slug() -> None:
    """Underscores and spaces in slug become kebab-case."""
    workspace = Path("/proj/root")
    path = temp_contract_path_for(workspace, "Feature_With Spaces", sequence=3)
    # No spaces, no underscores in the filename.
    assert " " not in path.name
    assert "_" not in path.name
    assert "feature-with-spaces" in path.name


def test_finalize_refactor_returns_true_only_on_proof_success() -> None:
    """ProofSuccess is the auditor's COMPLETE signal — temp contract may be deleted."""
    assert finalize_refactor(ProofSuccess(git_sha="x" * 40, step_id="01")) is True
    assert finalize_refactor(
        TypeMismatch(step_id="01", trace="x", failed_command="pytest", turn_count=1)
    ) is False
    assert finalize_refactor(
        Escalation(step_id="01", reason="under_specified", accumulated_trace="x")
    ) is False
    assert finalize_refactor(
        CompilerPanic(
            exit_code=139,
            stderr_tail="x",
            contract_path="/tmp/x.md",
            invocation_command=("python",),
        )
    ) is False


def test_is_refactor_mode_predicate() -> None:
    assert is_refactor_mode("refactor") is True
    assert is_refactor_mode("novel") is False
    assert is_refactor_mode("routine") is False
    assert is_refactor_mode("refine") is False


# =============================================================================
# Mode interaction: confirm the four modes don't bleed into one another
# =============================================================================


def test_routine_and_refine_both_forward_typemismatch() -> None:
    """Both terminal-on-mismatch modes behave the same way."""
    for mode in ("routine", "refine"):
        bridge = _ScriptedBridge(
            [TypeMismatch(step_id="04_complex", trace="x", failed_command="pytest", turn_count=1)]
        )
        outcome = run_manager_loop(_draft(), "/tmp/c.yaml", bridge=bridge, mode=mode)
        assert outcome.status == "halted_on_mismatch", f"mode={mode!r} did not halt"
        assert outcome.invocations == 1, f"mode={mode!r} re-invoked bridge"


def test_novel_and_refactor_both_mutate_on_typemismatch() -> None:
    """Both exploratory modes consume mutation budget and may recover."""
    for mode in ("novel", "refactor"):
        bridge = _ScriptedBridge(
            [
                TypeMismatch(
                    step_id="04_complex",
                    trace="boom",
                    failed_command="pytest",
                    turn_count=12,
                ),
                ProofSuccess(git_sha="z" * 40, step_id="04_complex_part_a"),
            ]
        )
        outcome = run_manager_loop(
            _draft(), "/tmp/c.yaml", bridge=bridge, mode=mode
        )
        assert outcome.status == "proof_success", f"mode={mode!r} did not recover"
        assert outcome.invocations == 2, f"mode={mode!r} did not retry"
        assert len(outcome.mutation_history) == 1


def test_unknown_mode_treated_as_terminal_safe_default() -> None:
    """A mode the loop doesn't recognize forwards TypeMismatch (fail-safe).

    This is the fail-not-fallback default: an unrecognized mode does NOT
    silently degrade to ``novel`` (which would burn the mutation budget on
    work the user didn't authorize). Forwarding to user is always safe.
    """
    bridge = _ScriptedBridge(
        [TypeMismatch(step_id="04_complex", trace="x", failed_command="pytest", turn_count=1)]
    )
    outcome = run_manager_loop(_draft(), "/tmp/c.yaml", bridge=bridge, mode="bogus")
    assert outcome.status == "halted_on_mismatch"
    assert outcome.invocations == 1
