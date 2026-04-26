"""Tests for src/adc_harness/manager/mutator.py.

Validates Parity for:
- adc-harness-manager-algo-01      (ContractMutationOnTypeMismatch)
- adc-harness-manager-constraint-04 (Bounded Mutation Budget — MAX_MUTATIONS)
"""
from __future__ import annotations

from src.adc_harness.domain import SequenceStep, TypeMismatch
from src.adc_harness.manager.contract_schema import (
    INHERITED_GLOBAL_RULES,
    DraftContract,
)
from src.adc_harness.manager.mutator import (
    MAX_MUTATIONS,
    ContractMutator,
    Mutation,
)


def _draft(steps: tuple[SequenceStep, ...]) -> DraftContract:
    return DraftContract(
        intent="x",
        global_rules=INHERITED_GLOBAL_RULES,
        sequence=steps,
    )


def _mismatch(step_id: str, trace: str = "") -> TypeMismatch:
    return TypeMismatch(
        step_id=step_id,
        trace=trace,
        failed_command="pytest",
        turn_count=12,
    )


def test_decompose_splits_complex_step() -> None:
    step = SequenceStep(
        step_id="04_complex",
        description="big step",
        complexity="complex_logic",
        low_level_tools=("read_file", "edit_hunk"),
        success_command="pytest tests/test_x.py",
    )
    contract = _draft((step,))
    result = ContractMutator().apply(contract, _mismatch("04_complex"))
    assert result.mutation.rule_applied == "decompose"
    assert result.budget_consumed is True
    # Two new steps replace the original.
    assert len(result.mutated.sequence) == 2
    for sub in result.mutated.sequence:
        assert sub.complexity == "routine_coding"


def test_tighten_removes_overbroad_tool() -> None:
    step = SequenceStep(
        step_id="05_tools",
        description="many tools",
        complexity="routine_coding",
        low_level_tools=("read_file", "edit_hunk", "run_bash"),
        success_command="pytest tests/test_x.py",
    )
    contract = _draft((step,))
    trace = "tool=run_bash exit=1 ... edit_hunk required"
    result = ContractMutator().apply(contract, _mismatch("05_tools", trace=trace))
    assert result.mutation.rule_applied == "tighten_tools"
    assert "run_bash" not in result.mutated.sequence[0].low_level_tools


def test_clarify_rewrites_success_command() -> None:
    step = SequenceStep(
        step_id="06_clarify",
        description="brittle assert",
        complexity="routine_coding",
        low_level_tools=("read_file",),
        success_command="pytest tests/test_x.py",
    )
    contract = _draft((step,))
    trace = "AssertionError: expected 'foo' got 'bar'"
    result = ContractMutator().apply(contract, _mismatch("06_clarify", trace=trace))
    assert result.mutation.rule_applied == "clarify_command"
    # Mutation must be observable on the contract — no idempotent mutations.
    assert result.mutated.sequence[0].success_command != step.success_command


def test_prepend_adds_routine_step_before_failure() -> None:
    step = SequenceStep(
        step_id="07_missing",
        description="missing scaffolding",
        complexity="routine_coding",
        low_level_tools=("read_file",),
        success_command="pytest tests/test_x.py",
    )
    contract = _draft((step,))
    trace = "ModuleNotFoundError: No module named 'foobar'"
    result = ContractMutator().apply(contract, _mismatch("07_missing", trace=trace))
    assert result.mutation.rule_applied == "prepend_precondition"
    # Two steps now, with the original at index 1.
    assert len(result.mutated.sequence) == 2
    assert result.mutated.sequence[1].step_id == "07_missing"
    # The prepended step is routine_coding.
    assert result.mutated.sequence[0].complexity == "routine_coding"


def test_budget_caps_at_three() -> None:
    step = SequenceStep(
        step_id="08_step",
        description="x",
        complexity="complex_logic",
        low_level_tools=("read_file",),
        success_command="pytest tests/test_x.py",
    )
    contract = _draft((step,))
    history = (
        Mutation(rule_applied="decompose", step_id_before="08_step"),
        Mutation(rule_applied="tighten_tools", step_id_before="08_step"),
        Mutation(rule_applied="clarify_command", step_id_before="08_step"),
    )
    result = ContractMutator().apply(contract, _mismatch("08_step"), history)
    assert result.mutation.rule_applied == "escalate_to_human"
    assert result.budget_consumed is False
    # Mutated contract is identical to input on escalate_to_human.
    assert result.mutated == contract


def test_intent_and_global_rules_immutable() -> None:
    step = SequenceStep(
        step_id="09_step",
        description="x",
        complexity="complex_logic",
        low_level_tools=("read_file",),
        success_command="pytest tests/test_x.py",
    )
    contract = _draft((step,))
    result = ContractMutator().apply(contract, _mismatch("09_step"))
    assert result.mutated.intent == contract.intent
    assert result.mutated.global_rules == contract.global_rules


def test_routine_mode_does_not_mutate() -> None:
    step = SequenceStep(
        step_id="10_routine",
        description="x",
        complexity="complex_logic",
        low_level_tools=("read_file",),
        success_command="pytest tests/test_x.py",
    )
    contract = _draft((step,))
    result = ContractMutator().apply(contract, _mismatch("10_routine"), mode="routine")
    assert result.mutation.rule_applied == "forward_to_user"
    assert result.budget_consumed is False
    assert result.mutated == contract


def test_unknown_step_id_escalates() -> None:
    step = SequenceStep(
        step_id="11_present",
        description="x",
        complexity="complex_logic",
        low_level_tools=("read_file",),
        success_command="pytest tests/test_x.py",
    )
    contract = _draft((step,))
    result = ContractMutator().apply(contract, _mismatch("99_absent"))
    assert result.mutation.rule_applied == "escalate_to_human"


def test_max_mutations_value_is_three() -> None:
    assert MAX_MUTATIONS == 3
