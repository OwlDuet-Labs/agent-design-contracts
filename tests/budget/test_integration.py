"""Integration tests for BudgetWatcher — the four mandatory TestScenarios.

Validates Parity for:
- adc-harness-budget-test-01 (Watcher Aborts on Cost Overrun)
- adc-harness-budget-test-02 (Watcher Aborts on Wall Timeout)
- adc-harness-budget-test-03 (Watcher Reports Completed When Subprocess Exits Cleanly)
- adc-harness-budget-test-04 (Trace Unreadable Triggers Fail-Closed Abort)
- adc-harness-budget-cons-03 (SIGTERM Then SIGKILL escalation)

All tests use real subprocesses (no mocks) and a real filesystem (``tmp_path``).
POSIX-only; tests skip on Windows where signal semantics differ.
"""
from __future__ import annotations

import json
import os
import pathlib
import signal
import subprocess
import sys
import time

import pytest

from src.adc_harness.budget.cap import BudgetCap, BudgetReport
from src.adc_harness.budget.watcher import BudgetWatcher


pytestmark = pytest.mark.skipif(
    os.name != "posix",
    reason="BudgetWatcher signaling exercised on POSIX semantics",
)


def _write_llm_usage_line(trace_path: pathlib.Path, cost_usd: float) -> None:
    payload = {
        "event_type": "llm_usage",
        "block_id": "test",
        "turn_index": 0,
        "model": "claude-test",
        "cost_usd": cost_usd,
    }
    with open(trace_path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(payload) + "\n")
        fh.flush()


def _spawn_sleeper(duration: float = 60.0) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-c", f"import time; time.sleep({duration})"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _spawn_clean_exit(after: float = 0.3) -> subprocess.Popen:
    """Subprocess that exits cleanly with code 0 after a brief sleep."""
    return subprocess.Popen(
        [sys.executable, "-c", f"import time; time.sleep({after})"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _spawn_sigterm_ignorer(duration: float = 30.0) -> subprocess.Popen:
    """Subprocess that ignores SIGTERM — used to exercise SIGKILL escalation."""
    code = (
        "import signal, time\n"
        f"signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        f"time.sleep({duration})\n"
    )
    return subprocess.Popen(
        [sys.executable, "-c", code],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


# ----------------------------------------------------------------------------
# adc-harness-budget-test-01 — Cost overrun aborts the run
# ----------------------------------------------------------------------------


def test_watcher_aborts_on_cost_overrun(tmp_path: pathlib.Path) -> None:
    trace_path = tmp_path / "run-cost.jsonl"
    trace_path.touch()
    cap = BudgetCap(
        max_cost_usd=0.10,
        max_wall_seconds=30,
        poll_interval_s=0.1,
        startup_grace_s=2.0,
    )
    popen = _spawn_sleeper(60.0)
    watcher = BudgetWatcher(trace_path=trace_path, cap=cap)
    try:
        watcher.start(popen.pid)
        time.sleep(0.2)
        # Cumulative cost: 0.05 + 0.06 = 0.11 > 0.10 cap.
        _write_llm_usage_line(trace_path, 0.05)
        _write_llm_usage_line(trace_path, 0.06)
        # Wait for the watcher to terminate the subprocess (≤ ~7s including
        # SIGTERM grace).
        deadline = time.time() + 8.0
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
    # SIGTERM produces returncode -SIGTERM on POSIX; SIGKILL escalation gives
    # -SIGKILL. Either is acceptable for the breach signaling.
    assert popen.returncode in (-signal.SIGTERM, -signal.SIGKILL), (
        f"unexpected returncode {popen.returncode}"
    )


# ----------------------------------------------------------------------------
# adc-harness-budget-test-02 — Wall timeout fires regardless of LLM events
# ----------------------------------------------------------------------------


def test_watcher_aborts_on_wall_timeout(tmp_path: pathlib.Path) -> None:
    trace_path = tmp_path / "run-wall.jsonl"
    # Pre-create with a non-LLM event so the file is readable but cost stays 0.
    with open(trace_path, "w", encoding="utf-8") as fh:
        fh.write(json.dumps({"event_type": "block_started", "block_id": "01"}) + "\n")
    cap = BudgetCap(
        max_cost_usd=100.0,
        max_wall_seconds=1,
        poll_interval_s=0.1,
        startup_grace_s=0.5,
    )
    popen = _spawn_sleeper(60.0)
    watcher = BudgetWatcher(trace_path=trace_path, cap=cap)
    try:
        watcher.start(popen.pid)
        # Wait for breach + signaling.
        deadline = time.time() + 10.0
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
    assert report.reason == "wall_exceeded"
    assert report.final_wall_seconds >= 1.0
    assert popen.returncode is not None


# ----------------------------------------------------------------------------
# adc-harness-budget-test-03 — Clean exit under cap → completed
# ----------------------------------------------------------------------------


def test_watcher_reports_completed_when_subprocess_exits_cleanly(
    tmp_path: pathlib.Path,
) -> None:
    trace_path = tmp_path / "run-ok.jsonl"
    # Pre-seed with a single small LLMUsage so the watcher has something to read.
    _write_llm_usage_line(trace_path, 0.001)

    cap = BudgetCap(
        max_cost_usd=10.0,
        max_wall_seconds=30,
        poll_interval_s=0.1,
        startup_grace_s=2.0,
    )
    popen = _spawn_clean_exit(after=0.3)
    watcher = BudgetWatcher(trace_path=trace_path, cap=cap)
    try:
        watcher.start(popen.pid)
        # Wait for the subprocess to exit on its own.
        popen.wait(timeout=5)
        # Give the watcher's poll loop a tick to notice and write the report.
        time.sleep(0.5)
    finally:
        report = watcher.stop()

    assert report.triggered is False
    assert report.reason in ("completed", "subprocess_crashed")
    assert report.reason == "completed"
    assert report.final_cost_usd == pytest.approx(0.001, abs=1e-6)
    assert report.final_wall_seconds < 30


# ----------------------------------------------------------------------------
# adc-harness-budget-test-04 — Trace unreadable → fail-closed
# ----------------------------------------------------------------------------


def test_trace_unreadable_triggers_fail_closed_abort(tmp_path: pathlib.Path) -> None:
    trace_path = tmp_path / "does" / "not" / "exist.jsonl"
    cap = BudgetCap(
        max_cost_usd=10.0,
        max_wall_seconds=30,
        poll_interval_s=0.1,
        startup_grace_s=0.5,
    )
    popen = _spawn_sleeper(60.0)
    watcher = BudgetWatcher(trace_path=trace_path, cap=cap)
    try:
        watcher.start(popen.pid)
        # Wait for grace to expire + breach signaling.
        deadline = time.time() + 10.0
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
    assert report.reason == "trace_unreadable"
    assert popen.returncode is not None


# ----------------------------------------------------------------------------
# adc-harness-budget-cons-03 — SIGKILL escalation when SIGTERM is ignored
# ----------------------------------------------------------------------------


def test_watcher_escalates_to_sigkill_when_subprocess_ignores_sigterm(
    tmp_path: pathlib.Path,
) -> None:
    """A subprocess that traps SIGTERM should still be killed via SIGKILL."""
    trace_path = tmp_path / "run-ignore-sigterm.jsonl"
    trace_path.touch()
    cap = BudgetCap(
        max_cost_usd=0.10,
        max_wall_seconds=20,
        poll_interval_s=0.1,
        startup_grace_s=2.0,
    )
    popen = _spawn_sigterm_ignorer(60.0)
    watcher = BudgetWatcher(trace_path=trace_path, cap=cap)
    try:
        watcher.start(popen.pid)
        time.sleep(0.2)
        # Trip the cost cap.
        _write_llm_usage_line(trace_path, 0.06)
        _write_llm_usage_line(trace_path, 0.06)
        # SIGTERM grace is 5s; allow up to 10s for full escalation.
        deadline = time.time() + 12.0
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
    assert popen.returncode is not None
    # The subprocess was killed by SIGKILL after ignoring SIGTERM.
    assert popen.returncode == -signal.SIGKILL, (
        f"expected SIGKILL escalation; got returncode={popen.returncode}"
    )
