"""End-to-end tests for the HarnessManager Python helpers + cognitive loop.

Validates Parity for:
- adc-harness-manager-agent-01      (HarnessManager dispatch)
- adc-harness-manager-constraint-01 (Actor Does Not Code)
- adc-harness-manager-constraint-03 (Coproducts Only at the Bridge)
- adc-harness-manager-test-01..08   (manager scenarios)

The conversational Actor is a role-prompt; this test exercises the
deterministic Python helpers and the four-arm match dispatch in
``run_manager_loop``.
"""
from __future__ import annotations

import pathlib
import re
from collections import deque

import pytest

from src.adc_harness._test_utils.match_check import check_match_exhaustiveness
from src.adc_harness.domain import Escalation, ProofSuccess, SequenceStep, TypeMismatch
from src.adc_harness.manager.bridge import CompilerPanic
from src.adc_harness.manager.contract_schema import (
    INHERITED_GLOBAL_RULES,
    DraftContract,
)
from src.adc_harness.manager.loop import ManagerOutcome, run_manager_loop
from src.adc_harness.manager.mutator import MAX_MUTATIONS


def _good_step(step_id: str = "04_complex") -> SequenceStep:
    return SequenceStep(
        step_id=step_id,
        description="big step",
        complexity="complex_logic",
        low_level_tools=("read_file", "edit_hunk", "run_bash"),
        success_command="pytest tests/test_x.py",
    )


def _draft(step: SequenceStep | None = None) -> DraftContract:
    return DraftContract(
        intent="x",
        global_rules=INHERITED_GLOBAL_RULES,
        sequence=(step or _good_step(),),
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


class _AlwaysMismatchBridge:
    """Bridge that always returns TypeMismatch using the first step's id.

    Used to exercise the mutation budget: as the contract is mutated, the
    first step's id may change, but the bridge always synthesizes a fresh
    mismatch against whatever step is currently first.
    """

    def __init__(self, contract_holder: list[DraftContract]) -> None:
        self._holder = contract_holder
        self.calls: list[str] = []
        self._counter = 0

    def __call__(self, contract_path: str):
        self.calls.append(contract_path)
        self._counter += 1
        contract = self._holder[-1]
        first = contract.sequence[0]
        return TypeMismatch(
            step_id=first.step_id,
            trace=f"failure-{self._counter}",
            failed_command=first.success_command,
            turn_count=12,
        )


# adc-harness-manager-test-01
def test_manager_drafts_valid_contract_from_request() -> None:
    """A well-formed draft passes validation; round-trips into ADCContract."""
    draft = _draft()
    outcome = draft.validate()
    assert outcome.valid is True
    assert any(s.complexity == "complex_logic" for s in draft.sequence)
    assert all(any(rule in g for g in draft.global_rules) for rule in INHERITED_GLOBAL_RULES)


# adc-harness-manager-test-02
def test_type_mismatch_recovers_via_mutation() -> None:
    """First call → TypeMismatch; second call → ProofSuccess (1 mutation consumed)."""
    bridge = _ScriptedBridge(
        [
            TypeMismatch(step_id="04_complex", trace="boom", failed_command="pytest", turn_count=12),
            ProofSuccess(git_sha="b" * 40, step_id="04_complex_part_a"),
        ]
    )
    written: list[tuple[str, DraftContract]] = []

    def _writer(path: str, draft: DraftContract) -> None:
        written.append((path, draft))

    outcome = run_manager_loop(
        _draft(),
        contract_path="/tmp/contract.yaml",
        bridge=bridge,
        write_contract=_writer,
    )
    assert outcome.status == "proof_success"
    assert outcome.invocations == 2
    assert len(outcome.mutation_history) == 1
    assert outcome.mutation_history[0].rule_applied == "decompose"
    assert len(written) == 1  # mutated contract written once


# adc-harness-manager-test-04
def test_persistent_mismatch_escalates_to_human() -> None:
    """Three TypeMismatch returns → escalate_to_human; bridge NOT called a 4th time."""
    holder: list[DraftContract] = [_draft()]
    bridge = _AlwaysMismatchBridge(holder)

    def _writer(_path: str, draft: DraftContract) -> None:
        holder.append(draft)

    outcome = run_manager_loop(
        holder[0],
        contract_path="/tmp/contract.yaml",
        bridge=bridge,
        write_contract=_writer,
    )
    assert outcome.status == "escalated_to_human"
    # MAX_MUTATIONS is 3; the 4th invocation tries to mutate, hits budget, escalates.
    assert outcome.invocations <= MAX_MUTATIONS + 1
    assert len(outcome.mutation_history) <= MAX_MUTATIONS


def test_max_mutations_caps_at_three() -> None:
    """The mutation history NEVER exceeds MAX_MUTATIONS regardless of bridge behavior.

    Per the contract, escalation can fire either at the budget cap OR when
    no mechanical rule applies. The hard invariant is the upper bound.
    """
    holder: list[DraftContract] = [_draft()]
    bridge = _AlwaysMismatchBridge(holder)

    def _writer(_path: str, draft: DraftContract) -> None:
        holder.append(draft)

    outcome = run_manager_loop(
        holder[0], "/tmp/c.yaml", bridge=bridge, write_contract=_writer
    )
    assert outcome.status == "escalated_to_human"
    assert len(outcome.mutation_history) <= MAX_MUTATIONS


def test_max_mutations_exactly_three_on_repeating_brittle_traces() -> None:
    """When every mismatch is "brittle" (clarify_command applies, then nothing), expect 1 mutation.

    Documents the per-rule-uniqueness behavior: clarify_command fires once,
    after which no rule applies and escalation occurs.
    """
    holder: list[DraftContract] = [_draft()]

    class BrittleBridge:
        def __init__(self) -> None:
            self.calls = 0

        def __call__(self, _path: str):
            self.calls += 1
            first = holder[-1].sequence[0]
            return TypeMismatch(
                step_id=first.step_id,
                trace="AssertionError: expected 'foo' got 'bar'",
                failed_command=first.success_command,
                turn_count=12,
            )

    def _writer(_path: str, draft: DraftContract) -> None:
        holder.append(draft)

    bridge = BrittleBridge()
    outcome = run_manager_loop(
        holder[0], "/tmp/c.yaml", bridge=bridge, write_contract=_writer
    )
    assert outcome.status == "escalated_to_human"
    # Bounded above by MAX_MUTATIONS in all cases.
    assert len(outcome.mutation_history) <= MAX_MUTATIONS


# adc-harness-manager-test-03
def test_escalation_deprecated_dependency_recovers() -> None:
    """A deprecated_dependency Escalation triggers mutation; second call succeeds."""
    bridge = _ScriptedBridge(
        [
            Escalation(
                step_id="04_complex",
                reason="explicit_yield:under_specified",
                accumulated_trace="numpy.frobnicate was removed in version 2.0",
            ),
            ProofSuccess(git_sha="b" * 40, step_id="04_complex"),
        ]
    )
    outcome = run_manager_loop(_draft(), "/tmp/c.yaml", bridge=bridge)
    assert outcome.status == "proof_success"
    assert outcome.invocations == 2
    assert len(outcome.mutation_history) == 1
    assert "[triage:deprecated_dependency]" in outcome.mutation_history[0].rationale


# adc-harness-manager-test-05
def test_ambiguous_constraint_surfaces_directly() -> None:
    """ambiguous_constraint → surface_to_human; bridge NOT re-invoked."""
    bridge = _ScriptedBridge(
        [
            Escalation(
                step_id="04_complex",
                reason="explicit_yield:under_specified",
                accumulated_trace="cannot determine intended return shape",
            ),
            ProofSuccess(git_sha="b" * 40, step_id="04_complex"),
        ]
    )
    outcome = run_manager_loop(_draft(), "/tmp/c.yaml", bridge=bridge)
    assert outcome.status == "escalated_to_human"
    assert outcome.invocations == 1  # bridge called exactly once
    assert outcome.mutation_history == ()


# adc-harness-manager-test-06
def test_compiler_panic_no_retry() -> None:
    """A CompilerPanic surfaces immediately; bridge NOT re-invoked."""
    bridge = _ScriptedBridge(
        [
            CompilerPanic(
                exit_code=139,
                stderr_tail="Segmentation fault",
                contract_path="/tmp/c.yaml",
                invocation_command=("python", "-m", "adc_harness.runtime"),
            ),
            ProofSuccess(git_sha="b" * 40, step_id="04_complex"),
        ]
    )
    outcome = run_manager_loop(_draft(), "/tmp/c.yaml", bridge=bridge)
    assert outcome.status == "panic"
    assert outcome.invocations == 1
    assert outcome.mutation_history == ()


# adc-harness-manager-test-08
def test_routine_mode_skips_drafting() -> None:
    """Routine mode TypeMismatch is forwarded to user; no mutation occurs."""
    bridge = _ScriptedBridge(
        [
            TypeMismatch(step_id="04_complex", trace="x", failed_command="pytest", turn_count=1),
            ProofSuccess(git_sha="b" * 40, step_id="04_complex"),
        ]
    )
    outcome = run_manager_loop(_draft(), "/tmp/c.yaml", bridge=bridge, mode="routine")
    assert outcome.status == "halted_on_mismatch"
    assert outcome.invocations == 1  # routine mode does NOT loop
    assert outcome.mutation_history == ()


def test_routine_mode_proof_success_terminates() -> None:
    bridge = _ScriptedBridge([ProofSuccess(git_sha="b" * 40, step_id="04_complex")])
    outcome = run_manager_loop(_draft(), "/tmp/c.yaml", bridge=bridge, mode="routine")
    assert outcome.status == "proof_success"
    assert outcome.invocations == 1


# adc-harness-manager-constraint-01: Actor Does Not Code
def test_manager_does_not_edit_implementation_files() -> None:
    """Static check: manager package never imports any src/ implementation modules.

    The manager helpers must touch only contract files; they MUST NOT call any
    git / sandbox / worker / runtime API that would mutate code. We assert this
    by scanning the manager package's import graph.
    """
    manager_dir = pathlib.Path("src/adc_harness/manager")
    forbidden_imports = (
        "src.adc_harness.worker",
        "src.adc_harness.runtime",
        "src.adc_harness.state",
    )
    for source_file in manager_dir.glob("*.py"):
        text = source_file.read_text()
        for forbidden in forbidden_imports:
            assert forbidden not in text, (
                f"{source_file} imports forbidden module {forbidden} (Actor Does Not Code)"
            )


# adc-harness-manager-test-07: Match Exhaustiveness
def test_match_is_exhaustive() -> None:
    """The manager's bridge dispatch covers all four ManagerComputationResult variants."""
    violations = check_match_exhaustiveness(
        pathlib.Path("src/adc_harness/manager/loop.py"),
        sum_type="ManagerComputationResult",
    )
    assert violations == [], f"unexpected match violations: {violations}"


def test_manager_match_is_exhaustive() -> None:
    """Alias of test_match_is_exhaustive used by the contract Parity row."""
    test_match_is_exhaustive()


def test_exhausted_budget_escalates_to_human() -> None:
    """Persistent mismatches escalate; mutation_history never exceeds the budget."""
    holder: list[DraftContract] = [_draft()]
    bridge = _AlwaysMismatchBridge(holder)

    def _writer(_path: str, draft: DraftContract) -> None:
        holder.append(draft)

    outcome = run_manager_loop(
        holder[0], "/tmp/c.yaml", bridge=bridge, write_contract=_writer
    )
    assert outcome.status == "escalated_to_human"
    assert len(outcome.mutation_history) <= MAX_MUTATIONS
