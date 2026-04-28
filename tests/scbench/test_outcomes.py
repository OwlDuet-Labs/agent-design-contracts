"""CheckpointOutcome Coproduct shape and registry tests.

Covers TestScenario [adc-harness-scbench-test-05] partially (registry entry)
and the Parity tests under DataModel [adc-harness-scbench-dm-02].
"""
from __future__ import annotations

import dataclasses
import pathlib

import pytest

from src.adc_harness._test_utils.match_check import DEFAULT_VARIANT_REGISTRY
from src.adc_harness.scbench.outcomes import (
    CheckpointBudgetCapped,
    CheckpointFailure,
    CheckpointOutcome,
    CheckpointOutcomeVariants,
    CheckpointSuccess,
)
from src.adc_harness.tracing.summary import TraceSummary


def test_all_variants_are_frozen_dataclasses() -> None:
    """All three variants are @dataclass(frozen=True, slots=True)."""
    for cls in (CheckpointSuccess, CheckpointFailure, CheckpointBudgetCapped):
        assert dataclasses.is_dataclass(cls), f"{cls.__name__} not a dataclass"
        params = cls.__dataclass_params__
        assert params.frozen, f"{cls.__name__} not frozen"
        assert "__slots__" in cls.__dict__, f"{cls.__name__} not slotted"


def test_all_variants_have_default_constructors() -> None:
    """Every variant constructs with no positional args (defaults supplied)."""
    cs = CheckpointSuccess()
    cf = CheckpointFailure()
    cb = CheckpointBudgetCapped()
    assert cs.checkpoint_id == ""
    assert cf.checkpoint_id == ""
    assert cb.checkpoint_id == ""
    assert isinstance(cs.trace_summary, TraceSummary)
    assert isinstance(cf.trace_path, pathlib.Path)


def test_all_variants_are_immutable() -> None:
    """Frozen-dataclass mutation raises FrozenInstanceError."""
    cs = CheckpointSuccess(checkpoint_id="ckpt-001")
    with pytest.raises(dataclasses.FrozenInstanceError):
        cs.checkpoint_id = "other"  # type: ignore[misc]


def test_checkpoint_outcome_union_membership() -> None:
    """CheckpointOutcome's Union covers exactly the 3 variants."""
    import typing as tp

    args = tp.get_args(CheckpointOutcome)
    assert set(args) == {CheckpointSuccess, CheckpointFailure, CheckpointBudgetCapped}
    assert len(args) == 3


def test_variant_names_tuple_matches_registry() -> None:
    """CheckpointOutcomeVariants tuple is the source of truth for the registry."""
    assert CheckpointOutcomeVariants == (
        "CheckpointSuccess",
        "CheckpointFailure",
        "CheckpointBudgetCapped",
    )
    assert DEFAULT_VARIANT_REGISTRY["CheckpointOutcome"] == CheckpointOutcomeVariants


def test_checkpoint_success_carries_proof_sha() -> None:
    cs = CheckpointSuccess(harness_proof_sha="abc123")
    assert cs.harness_proof_sha == "abc123"


def test_checkpoint_failure_carries_outcome_kind() -> None:
    cf = CheckpointFailure(harness_outcome_kind="type_mismatch")
    assert cf.harness_outcome_kind == "type_mismatch"


def test_checkpoint_budget_capped_carries_cap_kind() -> None:
    cb = CheckpointBudgetCapped(cap_kind="cost")
    assert cb.cap_kind == "cost"
