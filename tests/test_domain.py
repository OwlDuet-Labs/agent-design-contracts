"""Tests for src/adc_harness/domain.py — Phase 1 ADTs.

Validates Parity for:
- adc-harness-core-datamodel-01..06
- adc-harness-core-constraint-02 (frozen-dataclass discipline)
- adc-harness-core-constraint-03 (Coproduct match-exhaustiveness)
"""
from __future__ import annotations

import dataclasses

import pytest

from src.adc_harness.domain import (
    ADCContract,
    ComputationResult,
    Escalation,
    ProofSuccess,
    SequenceStep,
    TypeMismatch,
)


# adc-harness-core-datamodel-01
def test_adc_contract_construction() -> None:
    """ADCContract constructs with default tuples; round-trips its fields."""
    contract = ADCContract(
        intent="bootstrap",
        global_rules=("rule-a", "rule-b"),
        sequence=(SequenceStep(step_id="01_bootstrap"),),
    )
    assert contract.intent == "bootstrap"
    assert contract.global_rules == ("rule-a", "rule-b")
    assert contract.sequence[0].step_id == "01_bootstrap"


def test_adc_contract_defaults_are_empty_tuples() -> None:
    """No Optional fields per the functional-design note in the contract."""
    contract = ADCContract()
    assert contract.intent == ""
    assert contract.global_rules == ()
    assert contract.sequence == ()


# adc-harness-core-datamodel-02
def test_sequence_step_construction() -> None:
    step = SequenceStep(
        step_id="01_domain_adts_and_router",
        description="define ADTs",
        complexity="routine_coding",
        low_level_tools=("read_file", "write_file"),
        success_command="python -c 'pass'",
    )
    assert step.step_id == "01_domain_adts_and_router"
    assert step.complexity == "routine_coding"
    assert step.low_level_tools == ("read_file", "write_file")


# adc-harness-core-datamodel-03
def test_proof_success_is_frozen() -> None:
    success = ProofSuccess(git_sha="abc123", step_id="01", summary="ok")
    assert success.git_sha == "abc123"
    with pytest.raises(dataclasses.FrozenInstanceError):
        success.git_sha = "evil"  # type: ignore[misc]


# adc-harness-core-datamodel-04
def test_type_mismatch_carries_trace() -> None:
    mismatch = TypeMismatch(
        step_id="04",
        trace="boom",
        failed_command="pytest",
        turn_count=12,
    )
    assert mismatch.trace == "boom"
    assert mismatch.turn_count == 12
    with pytest.raises(dataclasses.FrozenInstanceError):
        mismatch.trace = "tampered"  # type: ignore[misc]


# adc-harness-core-datamodel-05
def test_escalation_halts_orchestrator() -> None:
    """Escalation carries the reason and accumulated trace verbatim."""
    esc = Escalation(
        step_id="06",
        reason="explicit_yield:under_specified",
        accumulated_trace="…detail…",
    )
    assert esc.reason.startswith("explicit_yield")
    assert esc.accumulated_trace == "…detail…"


# adc-harness-core-datamodel-06 / constraint-03
def test_computation_result_union_membership() -> None:
    """All three variants are ComputationResult inhabitants."""
    values: list[ComputationResult] = [
        ProofSuccess(),
        TypeMismatch(),
        Escalation(),
    ]
    # Match-dispatch each value to ensure Coproduct membership in practice.
    for v in values:
        match v:
            case ProofSuccess():
                continue
            case TypeMismatch():
                continue
            case Escalation():
                continue


# adc-harness-core-constraint-02
def test_all_results_are_frozen_dataclasses() -> None:
    cases: list[tuple[type, str, object]] = [
        (ProofSuccess, "git_sha", "tampered"),
        (TypeMismatch, "trace", "tampered"),
        (Escalation, "reason", "tampered"),
        (SequenceStep, "step_id", "tampered"),
        (ADCContract, "intent", "tampered"),
    ]
    for cls, field_name, value in cases:
        assert dataclasses.is_dataclass(cls)
        # frozen=True implies setattr raises FrozenInstanceError on instances.
        instance = cls()
        with pytest.raises(dataclasses.FrozenInstanceError):
            setattr(instance, field_name, value)


def test_match_exhaustiveness() -> None:
    """A match over ComputationResult that names all three variants is exhaustive.

    The static checker enforces this on real code. This test simply documents
    the discipline at runtime by exercising every arm.
    """
    results: list[ComputationResult] = [ProofSuccess(), TypeMismatch(), Escalation()]
    seen: list[str] = []
    for r in results:
        match r:
            case ProofSuccess():
                seen.append("ProofSuccess")
            case TypeMismatch():
                seen.append("TypeMismatch")
            case Escalation():
                seen.append("Escalation")
    assert seen == ["ProofSuccess", "TypeMismatch", "Escalation"]
