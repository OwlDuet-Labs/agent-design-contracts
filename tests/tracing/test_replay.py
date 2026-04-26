"""Tests for src/adc_harness/tracing/replay.py — TraceReplay + RunTimeline.

Validates Parity for:
- adc-harness-tracing-tool-02 (replay, RunTimeline)
"""
from __future__ import annotations

import dataclasses
import json
import pathlib

from src.adc_harness.tracing.events import (
    BlockEnded,
    BlockStarted,
    LLMUsage,
    ToolCalled,
    TurnStarted,
)
from src.adc_harness.tracing.replay import RunTimeline, replay
from src.adc_harness.tracing.tracer import Tracer


def _write_events(tmp_path: pathlib.Path, run_id: str, events: list) -> pathlib.Path:
    tracer = Tracer(tmp_path, run_id=run_id)
    for event in events:
        tracer.emit(event)
    tracer.close()
    return tmp_path / f"run-{run_id}.jsonl"


# adc-harness-tracing-tool-02
def test_replay_reconstructs_events(tmp_path: pathlib.Path) -> None:
    """A roundtrip preserves event types and field values."""
    events = [
        BlockStarted(block_id="b1", started_at=10.0),
        TurnStarted(block_id="b1", turn_index=0, started_at=10.5),
        ToolCalled(block_id="b1", turn_index=0, tool_name="run_bash"),
        BlockEnded(block_id="b1", outcome_kind="proof_success", duration_ms=1000),
    ]
    path = _write_events(tmp_path, "rep1", events)
    timeline = replay(path)
    assert len(timeline.events) == 4
    assert isinstance(timeline.events[0], BlockStarted)
    assert isinstance(timeline.events[1], TurnStarted)
    assert isinstance(timeline.events[2], ToolCalled)
    assert isinstance(timeline.events[3], BlockEnded)
    assert timeline.events[0].block_id == "b1"


def test_replay_skips_corrupted_lines(tmp_path: pathlib.Path, capsys) -> None:
    """Invalid JSON lines are skipped with a warning; valid lines preserved."""
    path = tmp_path / "run-corrupt.jsonl"
    valid = json.dumps(dataclasses.asdict(BlockStarted(block_id="b1")))
    path.write_text("\n".join([
        valid,
        "{not valid json",  # corrupt
        "null",  # not an object
        valid,
    ]) + "\n")
    timeline = replay(path)
    assert len(timeline.events) == 2  # only the two valid BlockStarted lines
    err = capsys.readouterr().err
    assert "[replay]" in err


def test_replay_skips_unknown_event_type(tmp_path: pathlib.Path, capsys) -> None:
    """Unknown event_type values are skipped with a warning."""
    path = tmp_path / "run-unknown.jsonl"
    path.write_text(json.dumps({"event_type": "something_invented"}) + "\n")
    timeline = replay(path)
    assert len(timeline.events) == 0
    assert "unrecognized" in capsys.readouterr().err


def test_replay_returns_empty_on_missing_file(tmp_path: pathlib.Path) -> None:
    timeline = replay(tmp_path / "no-such-file.jsonl")
    assert timeline.events == ()


def test_replay_handles_empty_lines(tmp_path: pathlib.Path) -> None:
    """Blank lines are silently skipped."""
    path = tmp_path / "run-blank.jsonl"
    valid = json.dumps(dataclasses.asdict(BlockStarted(block_id="b1")))
    path.write_text("\n\n" + valid + "\n\n\n")
    timeline = replay(path)
    assert len(timeline.events) == 1


# adc-harness-tracing-tool-02 — RunTimeline computed properties
def test_run_timeline_per_block_durations(tmp_path: pathlib.Path) -> None:
    events = [
        BlockStarted(block_id="b1", started_at=0.0),
        BlockEnded(block_id="b1", ended_at=1.0, duration_ms=1000),
        BlockStarted(block_id="b2", started_at=1.0),
        BlockEnded(block_id="b2", ended_at=3.0, duration_ms=2000),
    ]
    timeline = RunTimeline(events=tuple(events))
    durations = timeline.per_block_durations_ms()
    assert durations["b1"] == 1000
    assert durations["b2"] == 2000


def test_run_timeline_total_cost(tmp_path: pathlib.Path) -> None:
    events = [
        LLMUsage(model="x", cost_usd=0.5),
        LLMUsage(model="y", cost_usd=1.5),
        BlockStarted(block_id="x"),  # Not LLMUsage; ignored.
    ]
    timeline = RunTimeline(events=tuple(events))
    assert timeline.total_cost_usd() == 2.0


def test_run_timeline_total_tokens() -> None:
    events = [
        LLMUsage(input_tokens=100, output_tokens=200),
        LLMUsage(input_tokens=50, output_tokens=75),
    ]
    timeline = RunTimeline(events=tuple(events))
    in_total, out_total = timeline.total_tokens()
    assert in_total == 150
    assert out_total == 275


def test_run_timeline_block_starts_and_ends() -> None:
    starts = [BlockStarted(block_id="a"), BlockStarted(block_id="b")]
    ends = [BlockEnded(block_id="a")]
    timeline = RunTimeline(events=tuple(starts + ends))
    assert len(timeline.block_starts()) == 2
    assert len(timeline.block_ends()) == 1


def test_run_timeline_is_frozen() -> None:
    timeline = RunTimeline(events=())
    assert dataclasses.is_dataclass(timeline)
    import pytest
    with pytest.raises(dataclasses.FrozenInstanceError):
        timeline.events = (BlockStarted(),)  # type: ignore[misc]
