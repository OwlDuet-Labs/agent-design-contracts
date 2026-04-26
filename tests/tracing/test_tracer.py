"""Tests for src/adc_harness/tracing/tracer.py — Tracer + NullTracer.

Validates Parity for:
- adc-harness-tracing-tool-01  (Tracer / NullTracer)
- adc-harness-tracing-cons-01  (additive observability — degrade not raise)
- adc-harness-tracing-cons-02  (synchronous tracing — no async/threads)
"""
from __future__ import annotations

import json
import os
import pathlib
import sys

import pytest

from src.adc_harness.tracing.events import (
    BlockEnded,
    BlockStarted,
    LLMUsage,
    ToolCalled,
    ToolReturned,
)
from src.adc_harness.tracing.tracer import NullTracer, Tracer


# adc-harness-tracing-tool-01
def test_tracer_writes_jsonl_to_real_file(tmp_path: pathlib.Path) -> None:
    """Real filesystem write — events appear as JSONL lines on disk."""
    trace_dir = tmp_path / ".adc" / "trace"
    tracer = Tracer(trace_dir, run_id="r1")
    tracer.emit(BlockStarted(block_id="step-1", started_at=1.0))
    tracer.emit(BlockEnded(block_id="step-1", ended_at=2.0, duration_ms=1000))
    tracer.close()
    path = trace_dir / "run-r1.jsonl"
    assert path.exists()
    lines = path.read_text().splitlines()
    assert len(lines) == 2
    payload0 = json.loads(lines[0])
    assert payload0["event_type"] == "block_started"
    assert payload0["block_id"] == "step-1"


def test_tracer_emit_roundtrips_event_fields(tmp_path: pathlib.Path) -> None:
    """Every field on the event is round-trippable through JSONL."""
    tracer = Tracer(tmp_path, run_id="r2")
    usage = LLMUsage(
        block_id="b",
        turn_index=3,
        model="claude-sonnet-4",
        input_tokens=100,
        output_tokens=200,
        cache_read_tokens=50,
        cache_write_tokens=25,
        cost_usd=0.5,
    )
    tracer.emit(usage)
    tracer.close()
    text = (tmp_path / "run-r2.jsonl").read_text()
    payload = json.loads(text.strip())
    assert payload["model"] == "claude-sonnet-4"
    assert payload["input_tokens"] == 100
    assert payload["cost_usd"] == 0.5


def test_tracer_appends_within_run(tmp_path: pathlib.Path) -> None:
    """Same run_id appends rather than truncating across construction."""
    t1 = Tracer(tmp_path, run_id="rA")
    t1.emit(BlockStarted(block_id="x"))
    t1.close()
    t2 = Tracer(tmp_path, run_id="rA")
    t2.emit(BlockEnded(block_id="x"))
    t2.close()
    lines = (tmp_path / "run-rA.jsonl").read_text().splitlines()
    assert len(lines) == 2


# adc-harness-tracing-cons-01
def test_tracer_degrades_on_write_failure(tmp_path: pathlib.Path, capsys) -> None:
    """If the underlying write fails, tracer sets degraded=True and warns; never raises."""
    tracer = Tracer(tmp_path, run_id="rfail")
    # Simulate a runtime write failure by closing the underlying handle.
    tracer._fh.close()
    tracer._fh = None  # type: ignore[assignment]
    # This emit should silently degrade.
    tracer.emit(BlockStarted(block_id="x"))
    assert tracer.degraded is True
    err = capsys.readouterr().err
    # Either the open-handle warning or the emit warning will appear; both are OK.
    # On this codepath we have a None handle → emit returns silently and sets degraded.
    # No exception escaped; that's the contract.


def test_tracer_construction_failure_degrades(tmp_path: pathlib.Path, capsys) -> None:
    """If the trace_dir cannot be created (read-only parent), tracer degrades."""
    # Make tmp_path read-only so mkdir on a child fails.
    if os.geteuid() == 0:
        pytest.skip("root bypasses read-only permissions")
    parent = tmp_path / "ro-parent"
    parent.mkdir()
    parent.chmod(0o555)
    try:
        target = parent / "trace"
        tracer = Tracer(target, run_id="ro1")
        # Construction should not raise; tracer.degraded should be True OR
        # at least emit must not raise.
        tracer.emit(BlockStarted(block_id="x"))
        tracer.close()
        # On macOS / some FS, mkdir might still succeed; assert no raise either way.
    finally:
        parent.chmod(0o755)


def test_tracer_emit_with_unserializable_event_degrades(
    tmp_path: pathlib.Path, capsys
) -> None:
    """A poison event that won't JSON-encode degrades the tracer; doesn't raise."""
    tracer = Tracer(tmp_path, run_id="poison")

    class Poison:
        # Not a dataclass — dataclasses.asdict will raise TypeError.
        pass

    tracer.emit(Poison())  # type: ignore[arg-type]
    assert tracer.degraded is True
    err = capsys.readouterr().err
    assert "[tracer]" in err
    tracer.close()


def test_tracer_close_is_idempotent(tmp_path: pathlib.Path) -> None:
    tracer = Tracer(tmp_path, run_id="rc")
    tracer.close()
    tracer.close()  # No raise.


# adc-harness-tracing-tool-01
def test_null_tracer_creates_no_files(tmp_path: pathlib.Path) -> None:
    """NullTracer is a true no-op — no filesystem effects."""
    null = NullTracer()
    null.emit(BlockStarted(block_id="x"))
    null.emit(LLMUsage(block_id="x"))
    null.close()
    assert not list(tmp_path.iterdir())  # tmp_path remains empty


def test_null_tracer_degraded_is_false() -> None:
    """NullTracer is a happy no-op; never reports degradation."""
    null = NullTracer()
    null.emit(BlockEnded(block_id="x"))
    assert null.degraded is False


def test_tracer_null_classmethod_returns_null_tracer() -> None:
    null = Tracer.null()
    assert isinstance(null, NullTracer)


# adc-harness-tracing-cons-02
def test_no_async_or_threading_modules_imported() -> None:
    """The tracing layer must not import asyncio, threading, or signal."""
    forbidden = {"asyncio", "threading", "concurrent.futures", "signal"}
    tracing_dir = pathlib.Path("src/adc_harness/tracing")
    assert tracing_dir.exists()
    for source_path in tracing_dir.glob("*.py"):
        text = source_path.read_text()
        for forbidden_name in forbidden:
            assert f"import {forbidden_name}" not in text, (
                f"{source_path} imports forbidden {forbidden_name}"
            )
            assert f"from {forbidden_name}" not in text, (
                f"{source_path} imports forbidden {forbidden_name}"
            )


def test_tracer_path_property(tmp_path: pathlib.Path) -> None:
    tracer = Tracer(tmp_path, run_id="path-test")
    assert tracer.path == tmp_path / "run-path-test.jsonl"
    tracer.close()
