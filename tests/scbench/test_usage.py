"""Tests for trace_summary_to_token_usage + apply_outcome_to_usage_tracker.

Covers Parity tests under [Algorithm: TraceSummaryToUsageTracker]
<adc-harness-scbench-algo-02>.
"""
from __future__ import annotations

import pathlib
from dataclasses import dataclass

from src.adc_harness.scbench._scbench_shims import (
    _ShimTokenUsage,
    _ShimUsageTracker,
)
from src.adc_harness.scbench.outcomes import (
    CheckpointBudgetCapped,
    CheckpointFailure,
    CheckpointSuccess,
)
from src.adc_harness.scbench.usage import (
    apply_outcome_to_usage_tracker,
    trace_summary_to_token_usage,
)
from src.adc_harness.tracing.summary import TraceSummary


def _make_summary(
    cost: float = 0.05,
    inp: int = 1000,
    out: int = 500,
    cache_read: int = 200,
    cache_write: int = 50,
    turns: int = 3,
) -> TraceSummary:
    return TraceSummary(
        run_id="r1",
        contract_id="c1",
        outcome="success",
        total_input_tokens=inp,
        total_output_tokens=out,
        total_cache_read_tokens=cache_read,
        total_cache_write_tokens=cache_write,
        total_cost_usd=cost,
        turn_count=turns,
    )


def test_token_usage_fields_mapped_one_to_one() -> None:
    summary = _make_summary(inp=123, out=45, cache_read=67, cache_write=8)
    tu = trace_summary_to_token_usage(summary)
    assert tu.input == 123
    assert tu.output == 45
    assert tu.cache_read == 67
    assert tu.cache_write == 8


def test_reasoning_field_is_zero() -> None:
    """v1 maps reasoning=0 unconditionally per algo doc."""
    tu = trace_summary_to_token_usage(_make_summary())
    assert tu.reasoning == 0


def test_cost_pulled_from_trace_summary() -> None:
    tracker = _ShimUsageTracker()
    summary = _make_summary(cost=0.42, turns=1)
    outcome = CheckpointSuccess(trace_summary=summary, usage=trace_summary_to_token_usage(summary))
    apply_outcome_to_usage_tracker(tracker, outcome)
    assert tracker.cost == 0.42


def test_steps_increment_matches_turn_count() -> None:
    """tracker.step() increments by 1; we add (turn_count - 1) extra."""
    tracker = _ShimUsageTracker()
    summary = _make_summary(turns=4)
    outcome = CheckpointSuccess(trace_summary=summary, usage=trace_summary_to_token_usage(summary))
    apply_outcome_to_usage_tracker(tracker, outcome)
    assert tracker.steps == 4


def test_steps_zero_turns_still_increments_one() -> None:
    """A 0-turn (pre-turn shortcut) success still counts as 1 step."""
    tracker = _ShimUsageTracker()
    summary = _make_summary(turns=0)
    outcome = CheckpointSuccess(trace_summary=summary, usage=trace_summary_to_token_usage(summary))
    apply_outcome_to_usage_tracker(tracker, outcome)
    assert tracker.steps == 1


def test_failure_still_records_partial_cost() -> None:
    """CheckpointFailure paths still call tracker.step (cost may be 0)."""
    tracker = _ShimUsageTracker()
    failure_tokens = _ShimTokenUsage(input=50, output=20)
    outcome = CheckpointFailure(
        checkpoint_id="ckpt-001",
        harness_outcome_kind="type_mismatch",
        trace_path=pathlib.Path("."),
        usage=failure_tokens,
    )
    apply_outcome_to_usage_tracker(tracker, outcome)
    assert tracker.steps == 1
    assert tracker.net_tokens.input == 50
    assert tracker.net_tokens.output == 20


def test_failure_with_cost_usd_attribute_records_cost() -> None:
    """If a duck-typed usage carries .cost_usd, the failure path uses it."""

    @dataclass
    class _UsageWithCost:
        input: int = 30
        output: int = 10
        cache_read: int = 0
        cache_write: int = 0
        reasoning: int = 0
        cost_usd: float = 0.018

    tracker = _ShimUsageTracker()
    outcome = CheckpointFailure(usage=_UsageWithCost())
    apply_outcome_to_usage_tracker(tracker, outcome)
    assert tracker.cost == 0.018


def test_budget_capped_records_partial_usage() -> None:
    tracker = _ShimUsageTracker()
    partial = _ShimTokenUsage(input=200, output=100)
    outcome = CheckpointBudgetCapped(
        checkpoint_id="ckpt-001",
        cap_kind="cost",
        partial_usage=partial,
    )
    apply_outcome_to_usage_tracker(tracker, outcome)
    assert tracker.steps == 1
    assert tracker.net_tokens.input == 200


def test_apply_outcome_match_is_exhaustive_via_runtime() -> None:
    """Indirect exhaustiveness check: dispatch each variant, no exception."""
    tracker = _ShimUsageTracker()

    apply_outcome_to_usage_tracker(
        tracker,
        CheckpointSuccess(trace_summary=_make_summary(turns=1)),
    )
    apply_outcome_to_usage_tracker(
        tracker,
        CheckpointFailure(harness_outcome_kind="escalation"),
    )
    apply_outcome_to_usage_tracker(
        tracker,
        CheckpointBudgetCapped(cap_kind="wall"),
    )
    assert tracker.steps == 3


# ---------------------------------------------------------------------------
# Phase 9a fix #2 — apply_outcome_to_usage_tracker prefers outcome.cost_usd
# ---------------------------------------------------------------------------


def test_failure_outcome_uses_cost_usd_field() -> None:
    """The agent-populated cost_usd is preferred over duck-typed extraction.

    Phase 9a fix #2: ``CheckpointFailure.cost_usd`` is the source of truth
    for failed-checkpoint spend; the SCBench-side ``TokenUsage`` shape
    carries no cost field.
    """
    tracker = _ShimUsageTracker()
    failure_tokens = _ShimTokenUsage(input=80, output=40)
    outcome = CheckpointFailure(
        checkpoint_id="ckpt-001",
        harness_outcome_kind="escalation",
        usage=failure_tokens,
        cost_usd=0.123,
    )
    apply_outcome_to_usage_tracker(tracker, outcome)
    assert tracker.cost == 0.123
    assert tracker.steps == 1


def test_budget_capped_outcome_uses_cost_usd_field() -> None:
    """Same fix on the BudgetCapped variant."""
    tracker = _ShimUsageTracker()
    partial = _ShimTokenUsage(input=300, output=150)
    outcome = CheckpointBudgetCapped(
        checkpoint_id="ckpt-001",
        cap_kind="cost",
        partial_usage=partial,
        cost_usd=4.99,
    )
    apply_outcome_to_usage_tracker(tracker, outcome)
    assert tracker.cost == 4.99
    assert tracker.steps == 1


def test_failure_falls_back_to_duck_typed_when_cost_usd_zero() -> None:
    """When cost_usd defaults to 0, fall back to duck-typed .cost_usd extraction.

    Defensive belt-and-suspenders: a caller that constructs a
    ``CheckpointFailure`` without setting ``cost_usd`` (e.g. legacy code
    path) but supplies a usage object that exposes its own ``.cost_usd``
    still records the cost.
    """

    @dataclass
    class _UsageWithCost:
        input: int = 30
        output: int = 10
        cache_read: int = 0
        cache_write: int = 0
        reasoning: int = 0
        cost_usd: float = 0.075

    tracker = _ShimUsageTracker()
    outcome = CheckpointFailure(usage=_UsageWithCost(), cost_usd=0.0)
    apply_outcome_to_usage_tracker(tracker, outcome)
    assert tracker.cost == 0.075


def test_token_usage_returns_shim_when_scbench_absent() -> None:
    """Under adc-labs's venv, make_token_usage returns a _ShimTokenUsage."""
    summary = _make_summary()
    tu = trace_summary_to_token_usage(summary)
    # Either the real SCBench TokenUsage or the shim — both expose the same
    # five fields. The shim path is expected here in adc-labs's .venv.
    assert hasattr(tu, "input")
    assert hasattr(tu, "output")
    assert hasattr(tu, "cache_read")
    assert hasattr(tu, "cache_write")
    assert hasattr(tu, "reasoning")
