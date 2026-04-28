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


# ---------------------------------------------------------------------------
# Phase 9a fix #2 — cost_usd field on failure variants
# ---------------------------------------------------------------------------


def test_failure_carries_cost_usd() -> None:
    """CheckpointFailure exposes a settable cost_usd field (Phase 9a fix #2)."""
    cf = CheckpointFailure(cost_usd=0.42)
    assert cf.cost_usd == 0.42


def test_failure_default_cost_usd_is_zero() -> None:
    """Default cost_usd preserves backward compatibility for existing tests."""
    cf = CheckpointFailure()
    assert cf.cost_usd == 0.0


def test_budget_capped_carries_cost_usd() -> None:
    """CheckpointBudgetCapped exposes a settable cost_usd field."""
    cb = CheckpointBudgetCapped(cost_usd=5.50)
    assert cb.cost_usd == 5.50


def test_budget_capped_default_cost_usd_is_zero() -> None:
    cb = CheckpointBudgetCapped()
    assert cb.cost_usd == 0.0


# ---------------------------------------------------------------------------
# Phase 9a fix #3 — trace_summary field on failure variants
# ---------------------------------------------------------------------------


def test_failure_carries_trace_summary() -> None:
    """CheckpointFailure exposes trace_summary so summary.json can populate metrics."""
    summary = TraceSummary(
        run_id="r1", contract_id="c1", outcome="type_mismatch",
        total_cost_usd=0.10, total_input_tokens=200, turn_count=3,
    )
    cf = CheckpointFailure(trace_summary=summary)
    assert cf.trace_summary.total_cost_usd == 0.10
    assert cf.trace_summary.turn_count == 3


def test_budget_capped_carries_trace_summary() -> None:
    summary = TraceSummary(
        run_id="r1", contract_id="c1", outcome="budget_capped",
        total_cost_usd=5.50, total_input_tokens=10000, turn_count=12,
    )
    cb = CheckpointBudgetCapped(trace_summary=summary)
    assert cb.trace_summary.total_cost_usd == 5.50
    assert cb.trace_summary.turn_count == 12
