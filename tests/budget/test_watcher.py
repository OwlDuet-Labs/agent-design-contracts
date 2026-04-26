"""Unit tests for src/adc_harness/budget/watcher.py.

Validates Parity for:
- adc-harness-budget-tool-01   (BudgetWatcher core API)
- adc-harness-budget-cons-01   (Watcher Is Out-of-Process)
- adc-harness-budget-cons-02   (Watcher Bounded Thread)
- adc-harness-budget-algo-01   (TraceTailing)

Uses real filesystem (``tmp_path``) and a real short-lived subprocess for the
PID. Signaling and SIGKILL escalation are exercised in test_integration.py.
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import threading
import time

import pytest

from src.adc_harness.budget.cap import BudgetCap, BudgetReport
from src.adc_harness.budget.watcher import BudgetWatcher


# ----------------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------------


def _spawn_short_subprocess() -> subprocess.Popen:
    """Spawn a subprocess that exits immediately. Returns a ``Popen`` (PID is real)."""
    return subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(0.05)"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _spawn_sleeping_subprocess(duration: float = 30.0) -> subprocess.Popen:
    """Spawn a subprocess that sleeps until killed."""
    return subprocess.Popen(
        [sys.executable, "-c", f"import time; time.sleep({duration})"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _write_llm_usage_line(trace_path: pathlib.Path, cost_usd: float) -> None:
    """Append one ``llm_usage`` JSONL line to the trace file."""
    payload = {
        "event_type": "llm_usage",
        "event_schema_version": "1.0",
        "wallclock_iso": "",
        "block_id": "test",
        "turn_index": 0,
        "model": "claude-test",
        "input_tokens": 100,
        "output_tokens": 50,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
        "cost_usd": cost_usd,
    }
    with open(trace_path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(payload) + "\n")
        fh.flush()


# ----------------------------------------------------------------------------
# Constructor / interface
# ----------------------------------------------------------------------------


def test_watcher_constructor_does_not_open_trace(tmp_path: pathlib.Path) -> None:
    """Constructor must be import-pure: no file handle opened on init."""
    trace_path = tmp_path / "run-X.jsonl"
    cap = BudgetCap()
    watcher = BudgetWatcher(trace_path=trace_path, cap=cap)
    # No handle opened; trace path doesn't even need to exist yet.
    assert watcher._fh is None
    assert not trace_path.exists()


def test_watcher_double_start_raises(tmp_path: pathlib.Path) -> None:
    cap = BudgetCap(poll_interval_s=0.05, max_wall_seconds=5)
    watcher = BudgetWatcher(trace_path=tmp_path / "x.jsonl", cap=cap)
    popen = _spawn_sleeping_subprocess(2.0)
    try:
        watcher.start(popen.pid)
        with pytest.raises(RuntimeError):
            watcher.start(popen.pid)
    finally:
        popen.kill()
        popen.wait(timeout=2)
        watcher.stop()


# ----------------------------------------------------------------------------
# adc-harness-budget-cons-01 — Out-of-process: no harness imports
# ----------------------------------------------------------------------------


def test_watcher_does_not_import_harness_runtime() -> None:
    """The watcher module must not import from harness orchestration code.

    This is a static-import scan: we read the module source and assert that
    the forbidden import paths do not appear. (Doing it at import-effects
    level via ``sys.modules`` is fragile because pytest may have already
    transitively imported them via other tests.)
    """
    watcher_path = pathlib.Path(__file__).resolve().parents[2] / "src" / "adc_harness" / "budget" / "watcher.py"
    source = watcher_path.read_text()
    forbidden = (
        "from ..runtime",
        "from ..worker",
        "from ..manager",
        "from src.adc_harness.runtime",
        "from src.adc_harness.worker",
        "from src.adc_harness.manager",
        "import adc_harness.runtime",
        "import adc_harness.worker",
        "import adc_harness.manager",
    )
    for needle in forbidden:
        assert needle not in source, (
            f"watcher.py imports {needle!r}; violates "
            f"[Constraint: Watcher Is Out-of-Process]"
        )


# ----------------------------------------------------------------------------
# adc-harness-budget-cons-02 — Bounded thread
# ----------------------------------------------------------------------------


def test_watcher_thread_terminates_after_stop(tmp_path: pathlib.Path) -> None:
    """``stop()`` must join the polling thread within a finite timeout."""
    cap = BudgetCap(poll_interval_s=0.05, max_wall_seconds=10, startup_grace_s=10)
    watcher = BudgetWatcher(trace_path=tmp_path / "missing.jsonl", cap=cap)
    popen = _spawn_sleeping_subprocess(5.0)
    try:
        watcher.start(popen.pid)
        # Give the thread a tick to spin up.
        time.sleep(0.2)
        assert watcher._thread is not None
        assert watcher._thread.is_alive()
        # Stop should join cleanly.
        report = watcher.stop()
        assert isinstance(report, BudgetReport)
        # After stop, the thread reference is cleared.
        assert watcher._thread is None
    finally:
        popen.kill()
        popen.wait(timeout=2)


def test_watcher_stop_is_idempotent(tmp_path: pathlib.Path) -> None:
    cap = BudgetCap(poll_interval_s=0.05, max_wall_seconds=10, startup_grace_s=10)
    watcher = BudgetWatcher(trace_path=tmp_path / "missing.jsonl", cap=cap)
    popen = _spawn_short_subprocess()
    try:
        watcher.start(popen.pid)
        time.sleep(0.2)
        first = watcher.stop()
        second = watcher.stop()
        # Same object: cached after first stop.
        assert first is second
    finally:
        popen.wait(timeout=2)


def test_watcher_only_spawns_one_thread(tmp_path: pathlib.Path) -> None:
    """Bounded-thread discipline: exactly one thread per watcher."""
    cap = BudgetCap(poll_interval_s=0.05, max_wall_seconds=10, startup_grace_s=10)
    watcher = BudgetWatcher(trace_path=tmp_path / "missing.jsonl", cap=cap)
    popen = _spawn_sleeping_subprocess(2.0)
    try:
        baseline = threading.active_count()
        watcher.start(popen.pid)
        time.sleep(0.1)
        # At most one extra thread (the watcher's).
        assert threading.active_count() - baseline <= 1
    finally:
        popen.kill()
        popen.wait(timeout=2)
        watcher.stop()


# ----------------------------------------------------------------------------
# adc-harness-budget-algo-01 — Trace tailing
# ----------------------------------------------------------------------------


def test_tailing_reads_lines_appended_after_open(tmp_path: pathlib.Path) -> None:
    """The watcher should sum cost from lines appended after start."""
    trace_path = tmp_path / "run-tail.jsonl"
    # Pre-create the file so the watcher opens it on first poll.
    trace_path.touch()
    cap = BudgetCap(
        max_cost_usd=100.0,
        max_wall_seconds=5,
        poll_interval_s=0.05,
        startup_grace_s=2.0,
    )
    watcher = BudgetWatcher(trace_path=trace_path, cap=cap)
    popen = _spawn_sleeping_subprocess(2.0)
    try:
        watcher.start(popen.pid)
        # Append two lines after the watcher starts.
        time.sleep(0.15)
        _write_llm_usage_line(trace_path, 0.001)
        _write_llm_usage_line(trace_path, 0.002)
        # Wait for the watcher to poll.
        time.sleep(0.4)
    finally:
        popen.kill()
        popen.wait(timeout=2)
        report = watcher.stop()
    assert report.final_cost_usd == pytest.approx(0.003, abs=1e-9)


def test_tailing_skips_corrupted_lines(tmp_path: pathlib.Path) -> None:
    """A garbled line in the trace must not crash the watcher; it skips and continues."""
    trace_path = tmp_path / "run-garbled.jsonl"
    # Pre-write a corrupted line followed by a valid one.
    with open(trace_path, "w", encoding="utf-8") as fh:
        fh.write("{not valid json\n")
        fh.write(json.dumps({
            "event_type": "llm_usage",
            "cost_usd": 0.025,
        }) + "\n")
        fh.flush()
    cap = BudgetCap(
        max_cost_usd=100.0,
        max_wall_seconds=5,
        poll_interval_s=0.05,
        startup_grace_s=2.0,
    )
    watcher = BudgetWatcher(trace_path=trace_path, cap=cap)
    popen = _spawn_sleeping_subprocess(2.0)
    try:
        watcher.start(popen.pid)
        time.sleep(0.3)
    finally:
        popen.kill()
        popen.wait(timeout=2)
        report = watcher.stop()
    # Corrupted line skipped; valid line counted.
    assert report.final_cost_usd == pytest.approx(0.025, abs=1e-9)


def test_tailing_buffers_incomplete_trailing_line(tmp_path: pathlib.Path) -> None:
    """A line written without a trailing newline should be buffered until completion."""
    trace_path = tmp_path / "run-buf.jsonl"
    trace_path.touch()
    cap = BudgetCap(
        max_cost_usd=100.0,
        max_wall_seconds=5,
        poll_interval_s=0.05,
        startup_grace_s=2.0,
    )
    watcher = BudgetWatcher(trace_path=trace_path, cap=cap)
    popen = _spawn_sleeping_subprocess(2.0)
    try:
        watcher.start(popen.pid)
        time.sleep(0.15)
        # Write a partial line first (no newline).
        partial = json.dumps({"event_type": "llm_usage", "cost_usd": 0.5})
        with open(trace_path, "a", encoding="utf-8") as fh:
            fh.write(partial)
            fh.flush()
        time.sleep(0.2)
        # At this point the partial line is in the watcher's buffer;
        # cost should NOT yet have been counted.
        assert watcher._cost_usd == 0.0
        # Now finish the line.
        with open(trace_path, "a", encoding="utf-8") as fh:
            fh.write("\n")
            fh.flush()
        time.sleep(0.25)
    finally:
        popen.kill()
        popen.wait(timeout=2)
        report = watcher.stop()
    assert report.final_cost_usd == pytest.approx(0.5, abs=1e-9)


def test_tailing_ignores_non_llm_usage_events(tmp_path: pathlib.Path) -> None:
    """Block / turn / tool events must not contribute to cost."""
    trace_path = tmp_path / "run-mixed.jsonl"
    with open(trace_path, "w", encoding="utf-8") as fh:
        fh.write(json.dumps({"event_type": "block_started", "block_id": "01"}) + "\n")
        fh.write(json.dumps({"event_type": "turn_started", "turn_index": 0}) + "\n")
        fh.write(json.dumps({"event_type": "llm_usage", "cost_usd": 0.5}) + "\n")
        fh.write(json.dumps({"event_type": "tool_called"}) + "\n")
    cap = BudgetCap(
        max_cost_usd=100.0,
        max_wall_seconds=5,
        poll_interval_s=0.05,
        startup_grace_s=2.0,
    )
    watcher = BudgetWatcher(trace_path=trace_path, cap=cap)
    popen = _spawn_sleeping_subprocess(2.0)
    try:
        watcher.start(popen.pid)
        time.sleep(0.3)
    finally:
        popen.kill()
        popen.wait(timeout=2)
        report = watcher.stop()
    assert report.final_cost_usd == pytest.approx(0.5, abs=1e-9)


# ----------------------------------------------------------------------------
# Cost accumulation
# ----------------------------------------------------------------------------


def test_watcher_sums_llm_usage_cost(tmp_path: pathlib.Path) -> None:
    """Sanity: the watcher really does add costs as events arrive."""
    trace_path = tmp_path / "run-sum.jsonl"
    with open(trace_path, "w", encoding="utf-8") as fh:
        for cost in (0.01, 0.02, 0.04, 0.08):
            fh.write(json.dumps({
                "event_type": "llm_usage",
                "cost_usd": cost,
            }) + "\n")
    cap = BudgetCap(
        max_cost_usd=100.0,
        max_wall_seconds=5,
        poll_interval_s=0.05,
        startup_grace_s=2.0,
    )
    watcher = BudgetWatcher(trace_path=trace_path, cap=cap)
    popen = _spawn_sleeping_subprocess(2.0)
    try:
        watcher.start(popen.pid)
        time.sleep(0.3)
    finally:
        popen.kill()
        popen.wait(timeout=2)
        report = watcher.stop()
    # 0.01 + 0.02 + 0.04 + 0.08 = 0.15
    assert report.final_cost_usd == pytest.approx(0.15, abs=1e-9)


# ----------------------------------------------------------------------------
# Context manager
# ----------------------------------------------------------------------------


def test_watcher_context_manager_calls_stop(tmp_path: pathlib.Path) -> None:
    """Using the watcher as a context manager must trigger ``stop`` on exit."""
    cap = BudgetCap(poll_interval_s=0.05, max_wall_seconds=5, startup_grace_s=10)
    popen = _spawn_short_subprocess()
    try:
        with BudgetWatcher(trace_path=tmp_path / "missing.jsonl", cap=cap) as w:
            w.start(popen.pid)
            time.sleep(0.1)
            # Inside the with-block the watcher is still alive.
            assert w._thread is not None
        # After exit, the thread should have been joined.
        assert w._thread is None
    finally:
        popen.wait(timeout=2)


# ----------------------------------------------------------------------------
# Cost-overrun signaling (lightweight version; full version in integration)
# ----------------------------------------------------------------------------


def test_watcher_signals_subprocess_when_cost_breached(tmp_path: pathlib.Path) -> None:
    """Cross the cost threshold; verify the subprocess is signaled."""
    trace_path = tmp_path / "run-breach.jsonl"
    trace_path.touch()
    cap = BudgetCap(
        max_cost_usd=0.10,
        max_wall_seconds=15,
        poll_interval_s=0.05,
        startup_grace_s=2.0,
    )
    watcher = BudgetWatcher(trace_path=trace_path, cap=cap)
    popen = _spawn_sleeping_subprocess(20.0)
    try:
        watcher.start(popen.pid)
        time.sleep(0.15)
        # Two events: total cost 0.06 + 0.06 = 0.12 > cap 0.10.
        _write_llm_usage_line(trace_path, 0.06)
        _write_llm_usage_line(trace_path, 0.06)
        # Wait for breach and signaling to complete.
        deadline = time.time() + 7.0
        while time.time() < deadline:
            if popen.poll() is not None:
                break
            time.sleep(0.05)
    finally:
        if popen.poll() is None:
            popen.kill()
        popen.wait(timeout=3)
        report = watcher.stop()
    assert report.triggered is True
    assert report.reason == "cost_exceeded"
    assert report.final_cost_usd >= 0.10
    assert popen.returncode is not None
