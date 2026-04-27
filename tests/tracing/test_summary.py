"""Tests for src/adc_harness/tracing/summary.py — TraceSummary + summarize.

Validates Parity for:
- adc-harness-tracing-dm-04   (TraceSummary)
- adc-harness-tracing-tool-03 (summarize)
- adc-harness-tracing-test-03 (Bench-Compatible Summary)
"""
from __future__ import annotations

import dataclasses
import pathlib

import pytest

from src.adc_harness.tracing.events import (
    BlockEnded,
    BlockStarted,
    LLMUsage,
    RollbackPerformed,
    ThrashingDetected,
    ToolCalled,
    ToolReturned,
    TurnEnded,
    TurnStarted,
    WorkspaceUnchanged,
)
from src.adc_harness.tracing.replay import RunTimeline
from src.adc_harness.tracing.summary import TraceSummary, summarize


# adc-harness-tracing-dm-04
def test_summary_is_frozen() -> None:
    summary = TraceSummary()
    assert dataclasses.is_dataclass(summary)
    with pytest.raises(dataclasses.FrozenInstanceError):
        summary.outcome = "tampered"  # type: ignore[misc]


def test_summary_defaults() -> None:
    s = TraceSummary()
    assert s.run_id == ""
    assert s.outcome == ""
    assert s.total_cost_usd == 0.0
    assert s.models_used == ()
    assert s.event_schema_version == "1.0"


def test_summarize_handles_empty_timeline() -> None:
    summary = summarize(RunTimeline(events=()))
    assert summary.block_count == 0
    assert summary.turn_count == 0
    assert summary.total_input_tokens == 0
    assert summary.total_duration_ms == 0


def test_summary_aggregates_token_totals() -> None:
    events = (
        LLMUsage(model="claude-opus-4", input_tokens=100, output_tokens=200,
                 cache_read_tokens=10, cache_write_tokens=5, cost_usd=1.0),
        LLMUsage(model="claude-sonnet-4", input_tokens=50, output_tokens=75,
                 cache_read_tokens=0, cache_write_tokens=0, cost_usd=0.25),
    )
    summary = summarize(RunTimeline(events=events))
    assert summary.total_input_tokens == 150
    assert summary.total_output_tokens == 275
    assert summary.total_cache_read_tokens == 10
    assert summary.total_cache_write_tokens == 5
    assert summary.total_cost_usd == pytest.approx(1.25)


def test_summary_counts_blocks_and_turns() -> None:
    events = (
        BlockStarted(block_id="a", started_at=0.0),
        TurnStarted(block_id="a", turn_index=0),
        TurnEnded(block_id="a", turn_index=0),
        BlockEnded(block_id="a", outcome_kind="proof_success",
                   ended_at=1.0, duration_ms=1000),
        BlockStarted(block_id="b", started_at=1.0),
        TurnStarted(block_id="b", turn_index=0),
        TurnStarted(block_id="b", turn_index=1),
        BlockEnded(block_id="b", outcome_kind="proof_success",
                   ended_at=3.0, duration_ms=2000),
    )
    summary = summarize(RunTimeline(events=events))
    assert summary.block_count == 2
    assert summary.turn_count == 3


def test_summary_records_models_used_in_order() -> None:
    """First-seen-order; duplicates collapsed."""
    events = (
        LLMUsage(model="claude-opus-4"),
        LLMUsage(model="claude-sonnet-4"),
        LLMUsage(model="claude-opus-4"),  # duplicate
        LLMUsage(model="claude-haiku-4"),
    )
    summary = summarize(RunTimeline(events=events))
    assert summary.models_used == (
        "claude-opus-4",
        "claude-sonnet-4",
        "claude-haiku-4",
    )


def test_summary_counts_tool_calls_and_rollbacks() -> None:
    events = (
        ToolCalled(block_id="a", tool_name="run_bash"),
        ToolCalled(block_id="a", tool_name="read_file"),
        ToolReturned(block_id="a", tool_name="run_bash"),
        RollbackPerformed(block_id="a", from_sha="x", to_sha="y"),
        ThrashingDetected(block_id="a", similarity_score=0.92),
    )
    summary = summarize(RunTimeline(events=events))
    assert summary.tool_call_count == 2
    assert summary.rollback_count == 1
    assert summary.thrashing_event_count == 1


def test_summarize_records_outcome_from_last_block_ended() -> None:
    events = (
        BlockEnded(block_id="a", outcome_kind="proof_success"),
        BlockEnded(block_id="b", outcome_kind="type_mismatch"),
    )
    summary = summarize(RunTimeline(events=events))
    assert summary.outcome == "type_mismatch"


def test_summarize_walks_all_variants() -> None:
    """Make sure summarize matches all 10 TraceEvent variants without raising.

    Phase 8.5.2: cardinality grew from 9 to 10 with WorkspaceUnchanged.
    """
    events = (
        BlockStarted(),
        BlockEnded(outcome_kind="proof_success"),
        TurnStarted(),
        TurnEnded(),
        ToolCalled(),
        ToolReturned(),
        ThrashingDetected(),
        RollbackPerformed(),
        WorkspaceUnchanged(),
        LLMUsage(),
    )
    summary = summarize(RunTimeline(events=events))
    assert summary.block_count == 1
    assert summary.turn_count == 1
    assert summary.tool_call_count == 1
    assert summary.rollback_count == 1
    assert summary.thrashing_event_count == 1


def test_summarize_with_run_and_contract_ids() -> None:
    summary = summarize(
        RunTimeline(events=()),
        run_id="run-42",
        contract_id="adc-harness-tracing-007",
    )
    assert summary.run_id == "run-42"
    assert summary.contract_id == "adc-harness-tracing-007"


def test_summarize_total_duration_from_first_start_to_last_end() -> None:
    events = (
        BlockStarted(block_id="a", started_at=10.0),
        BlockEnded(block_id="a", ended_at=11.0),
        BlockStarted(block_id="b", started_at=11.0),
        BlockEnded(block_id="b", ended_at=15.0),
    )
    summary = summarize(RunTimeline(events=events))
    assert summary.total_duration_ms == 5000


# adc-harness-tracing-test-03
def test_to_iterate_bench_row_shape(tmp_path: pathlib.Path) -> None:
    """Defensively verify the bench row has the keys iterate-bench expects.

    Reads /Volumes/X10/owl/adc/iterate-bench/swe_bench_adc/models.py at test
    time. If iterate-bench's schema drifts, this test fails loud — a forced
    sync point.
    """
    summary = TraceSummary(
        run_id="rid",
        contract_id="cid",
        outcome="success",
        total_duration_ms=5000,
        total_input_tokens=1000,
        total_output_tokens=500,
        total_cache_read_tokens=100,
        total_cache_write_tokens=50,
        total_cost_usd=0.025,
        block_count=2,
        turn_count=4,
        tool_call_count=8,
        rollback_count=0,
        thrashing_event_count=0,
        models_used=("claude-opus-4",),
        adc_implements_marker_count=15,
    )
    row = summary.to_iterate_bench_row()
    # Required top-level keys.
    assert "task_id" in row
    assert "execution" in row
    assert "metrics" in row
    assert row["task_id"] == "rid"
    # Execution sub-shape.
    assert row["execution"]["status"] == "success"
    assert row["execution"]["duration_seconds"] == 5
    # Metrics sub-shape.
    metrics = row["metrics"]
    assert "tokens" in metrics
    assert metrics["tokens"]["input"] == 1000
    assert metrics["tokens"]["output"] == 500
    assert metrics["tokens"]["cache_read"] == 100
    assert metrics["tokens"]["cache_write"] == 50
    assert metrics["cost_usd"] == 0.025
    assert "adc_compliance" in metrics
    assert metrics["adc_compliance"]["implements_markers"] == 15
    assert "models_used" in row
    assert row["models_used"] == ["claude-opus-4"]

    # Cross-check against iterate-bench's schema if available.
    iterate_bench_models = pathlib.Path(
        "/Volumes/X10/owl/adc/iterate-bench/swe_bench_adc/models.py"
    )
    if iterate_bench_models.exists():
        text = iterate_bench_models.read_text()
        # IterationResult.to_dict() emits these top-level keys; verify ours
        # are a superset of what iterate-bench's loader expects.
        for required in ("task_id", "execution", "metrics"):
            assert required in text, (
                f"iterate-bench drift: {required!r} no longer in models.py"
            )
        # The metrics dict must include adc_compliance and tokens.
        assert "adc_compliance" in text
        assert "implements_markers" in text


def test_summarize_counts_marker_files_when_workspace_given(
    tmp_path: pathlib.Path,
) -> None:
    """When ``workspace`` is supplied, count ADC-IMPLEMENTS markers."""
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.py").write_text(
        "# ADC-IMPLEMENTS: <some-id-1>\nclass A: pass\n"
        "# ADC-IMPLEMENTS: <some-id-2>\nclass B: pass\n"
    )
    (src / "b.py").write_text("# ADC-IMPLEMENTS: <some-id-3>\nclass C: pass\n")
    summary = summarize(RunTimeline(events=()), workspace=tmp_path)
    assert summary.adc_implements_marker_count >= 3
