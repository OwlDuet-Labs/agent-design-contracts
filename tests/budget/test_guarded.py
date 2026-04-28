"""Tests for guarded_invoke.

Validates Parity for:
- adc-harness-budget-tool-02 (guarded_invoke)

These tests use the real subprocess + watcher path but inject a fake
``adc_harness.runtime`` invocation by monkeypatching ``subprocess.Popen``
to spawn a tiny in-process Python script that writes a canned JSONL trace
and a canned stdout envelope. NO LLM calls.
"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys

import pytest

from src.adc_harness.budget.cap import BudgetCap, BudgetReport
from src.adc_harness.budget.guarded import (
    _PANIC_COST_EXCEEDED,
    _PANIC_TRACE_UNREADABLE,
    _PANIC_WALL_EXCEEDED,
    guarded_invoke,
)
from src.adc_harness.domain import ProofSuccess
from src.adc_harness.manager.bridge import CompilerPanic


pytestmark = pytest.mark.skipif(
    os.name != "posix",
    reason="guarded_invoke signaling exercised on POSIX semantics",
)


def _stub_runtime_script(
    trace_dir: pathlib.Path,
    *,
    cost_per_event: float = 0.001,
    n_events: int = 2,
    sleep_after: float = 0.0,
    exit_code: int = 0,
    final_sha: str = "abc123",
    step_id: str = "01_setup",
) -> str:
    """Render a Python source string that mimics the harness runtime.

    The script reads ``ADC_HARNESS_TRACE_DIR`` and ``ADC_HARNESS_RUN_ID``
    from the env, writes ``n_events`` ``llm_usage`` JSONL lines, sleeps
    ``sleep_after`` seconds, prints a canonical envelope on stdout, and
    exits with ``exit_code``.
    """
    return (
        "import json, os, pathlib, sys, time\n"
        f"trace_dir = pathlib.Path(os.environ['ADC_HARNESS_TRACE_DIR'])\n"
        f"run_id = os.environ['ADC_HARNESS_RUN_ID']\n"
        "trace_dir.mkdir(parents=True, exist_ok=True)\n"
        "trace_path = trace_dir / f'run-{run_id}.jsonl'\n"
        "with open(trace_path, 'a', encoding='utf-8') as fh:\n"
        f"    for i in range({n_events}):\n"
        f"        fh.write(json.dumps({{'event_type': 'llm_usage', 'cost_usd': {cost_per_event}}}) + '\\n')\n"
        "        fh.flush()\n"
        f"        time.sleep(0.05)\n"
        f"time.sleep({sleep_after})\n"
        "envelope = {\n"
        f"    'status': 'complete' if {exit_code} == 0 else ('halted_on_mismatch' if {exit_code} == 130 else 'escalated'),\n"
        f"    'final_sha': '{final_sha}',\n"
        f"    'results': [\n"
        f"        {{'variant': 'ProofSuccess', 'git_sha': '{final_sha}', 'step_id': '{step_id}', 'summary': 'ok'}}\n"
        "    ],\n"
        "}\n"
        "sys.stdout.write(json.dumps(envelope) + '\\n')\n"
        "sys.stdout.flush()\n"
        f"sys.exit({exit_code})\n"
    )


def _patch_popen_to_run_script(monkeypatch: pytest.MonkeyPatch, script_src: str) -> None:
    """Patch subprocess.Popen so guarded_invoke runs our stub script instead.

    The patched Popen accepts the same kwargs but replaces argv with one that
    runs ``script_src`` directly via ``python -c``.
    """
    real_popen = subprocess.Popen

    def fake_popen(argv, **kwargs):  # noqa: ANN001
        # Replace argv to run our stub. Preserve env / stdio kwargs.
        new_argv = [sys.executable, "-c", script_src]
        return real_popen(new_argv, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", fake_popen)


def test_guarded_invoke_wraps_completed_run(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Happy path: stub runtime exits cleanly under cap → ProofSuccess + completed report."""
    contract_path = tmp_path / "contract.yaml"
    contract_path.write_text("intent: stub\nglobal_rules: []\nsequence: []\n")
    trace_dir = tmp_path / "trace"

    script = _stub_runtime_script(trace_dir, cost_per_event=0.001, n_events=2, exit_code=0)
    _patch_popen_to_run_script(monkeypatch, script)

    cap = BudgetCap(
        max_cost_usd=1.0,
        max_wall_seconds=10,
        poll_interval_s=0.1,
        startup_grace_s=2.0,
    )

    result, report = guarded_invoke(
        contract_path=contract_path, cap=cap, trace_dir=trace_dir, run_id="g1"
    )

    assert isinstance(result, ProofSuccess)
    assert result.git_sha == "abc123"
    assert result.step_id == "01_setup"
    assert isinstance(report, BudgetReport)
    assert report.triggered is False
    assert report.reason in ("completed", "subprocess_crashed")
    assert report.reason == "completed"
    assert report.final_cost_usd == pytest.approx(0.002, abs=1e-6)


def test_guarded_invoke_returns_panic_on_cost_breach(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cost overrun → CompilerPanic with the cost sentinel exit code."""
    contract_path = tmp_path / "contract.yaml"
    contract_path.write_text("intent: stub\nglobal_rules: []\nsequence: []\n")
    trace_dir = tmp_path / "trace"

    # Stub emits 4 events of $0.10 each (total $0.40), then sleeps long enough
    # for the watcher to catch and SIGTERM.
    script = _stub_runtime_script(
        trace_dir, cost_per_event=0.10, n_events=4, sleep_after=20.0, exit_code=0
    )
    _patch_popen_to_run_script(monkeypatch, script)

    cap = BudgetCap(
        max_cost_usd=0.20,
        max_wall_seconds=30,
        poll_interval_s=0.1,
        startup_grace_s=2.0,
    )

    result, report = guarded_invoke(
        contract_path=contract_path, cap=cap, trace_dir=trace_dir, run_id="g2"
    )

    assert report.triggered is True
    assert report.reason == "cost_exceeded"
    assert isinstance(result, CompilerPanic)
    assert result.exit_code == _PANIC_COST_EXCEEDED
    assert "budget_exceeded:cost" in result.stderr_tail


def test_guarded_invoke_returns_panic_on_wall_breach(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Wall-clock overrun → CompilerPanic with the wall sentinel exit code."""
    contract_path = tmp_path / "contract.yaml"
    contract_path.write_text("intent: stub\nglobal_rules: []\nsequence: []\n")
    trace_dir = tmp_path / "trace"

    script = _stub_runtime_script(
        trace_dir, cost_per_event=0.0, n_events=0, sleep_after=20.0, exit_code=0
    )
    _patch_popen_to_run_script(monkeypatch, script)

    cap = BudgetCap(
        max_cost_usd=10.0,
        max_wall_seconds=1,
        poll_interval_s=0.1,
        startup_grace_s=0.5,
    )

    result, report = guarded_invoke(
        contract_path=contract_path, cap=cap, trace_dir=trace_dir, run_id="g3"
    )

    assert report.triggered is True
    assert report.reason == "wall_exceeded"
    assert isinstance(result, CompilerPanic)
    assert result.exit_code == _PANIC_WALL_EXCEEDED


def test_guarded_invoke_generates_run_id_when_omitted(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Caller may omit ``run_id``; the wrapper generates a uuid hex."""
    contract_path = tmp_path / "contract.yaml"
    contract_path.write_text("intent: stub\nglobal_rules: []\nsequence: []\n")
    trace_dir = tmp_path / "trace"

    script = _stub_runtime_script(trace_dir, cost_per_event=0.001, n_events=1, exit_code=0)
    _patch_popen_to_run_script(monkeypatch, script)

    cap = BudgetCap(
        max_cost_usd=1.0, max_wall_seconds=10, poll_interval_s=0.1,
        startup_grace_s=2.0,
    )

    result, report = guarded_invoke(
        contract_path=contract_path, cap=cap, trace_dir=trace_dir
    )
    # A trace file matching some uuid-hex should now exist.
    files = list(trace_dir.glob("run-*.jsonl"))
    assert len(files) == 1
    assert isinstance(report, BudgetReport)


def test_guarded_invoke_returns_report_object_with_cap_attached(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    contract_path = tmp_path / "contract.yaml"
    contract_path.write_text("intent: stub\nglobal_rules: []\nsequence: []\n")
    trace_dir = tmp_path / "trace"
    script = _stub_runtime_script(trace_dir, cost_per_event=0.0001, n_events=1, exit_code=0)
    _patch_popen_to_run_script(monkeypatch, script)
    cap = BudgetCap(
        max_cost_usd=2.5, max_wall_seconds=15, poll_interval_s=0.1,
        startup_grace_s=2.0,
    )
    result, report = guarded_invoke(
        contract_path=contract_path, cap=cap, trace_dir=trace_dir, run_id="g5"
    )
    # The report carries the cap that was supplied.
    assert report.cap.max_cost_usd == 2.5
    assert report.cap.max_wall_seconds == 15


def test_guarded_invoke_propagates_parent_path_to_subprocess(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Phase 8.5.1 Fix D: PATH must reach the harness subprocess.

    The prior sweep failed task 1 because the harness subprocess inherited a
    PATH without ``uv``/``pip``. ``guarded_invoke`` builds env via
    ``dict(os.environ)`` then ADDS ``ADC_HARNESS_*`` vars; this test pins
    that contract by spawning a stub that echoes its PATH and asserting our
    sentinel marker survives the round-trip.
    """
    sentinel = "/sentinel/8-5-1/path/marker"
    monkeypatch.setenv("PATH", f"{sentinel}:/usr/bin:/bin")

    contract_path = tmp_path / "contract.yaml"
    contract_path.write_text("intent: stub\nglobal_rules: []\nsequence: []\n")
    trace_dir = tmp_path / "trace"
    seen_path_file = tmp_path / "seen_path.txt"

    # Stub: write our PATH to a file the test can read, then emit the
    # canonical envelope so guarded_invoke is happy.
    script = (
        "import json, os, pathlib, sys\n"
        f"pathlib.Path(r'{seen_path_file}').write_text(os.environ.get('PATH', ''))\n"
        f"trace_dir = pathlib.Path(r'{trace_dir}')\n"
        "trace_dir.mkdir(parents=True, exist_ok=True)\n"
        "run_id = os.environ['ADC_HARNESS_RUN_ID']\n"
        "trace_path = trace_dir / f'run-{run_id}.jsonl'\n"
        "trace_path.write_text(json.dumps({'event_type': 'llm_usage', 'cost_usd': 0.0}) + '\\n')\n"
        "envelope = {'status': 'complete', 'final_sha': 'abc',\n"
        "    'results': [{'variant': 'ProofSuccess', 'git_sha': 'abc', 'step_id': '01', 'summary': 'ok'}]}\n"
        "sys.stdout.write(json.dumps(envelope) + '\\n')\n"
        "sys.exit(0)\n"
    )
    _patch_popen_to_run_script(monkeypatch, script)

    cap = BudgetCap(
        max_cost_usd=1.0, max_wall_seconds=10, poll_interval_s=0.1,
        startup_grace_s=2.0,
    )
    guarded_invoke(
        contract_path=contract_path, cap=cap, trace_dir=trace_dir, run_id="path-test"
    )

    seen = seen_path_file.read_text()
    assert sentinel in seen, (
        f"parent PATH sentinel {sentinel!r} did not reach harness subprocess; "
        f"saw PATH={seen!r}"
    )


# ---------------------------------------------------------------------------
# Phase 9a fix #4 — cwd kwarg pins the worker's working directory
# ---------------------------------------------------------------------------


def test_guarded_invoke_runs_subprocess_in_provided_cwd(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Phase 9a fix #4: cwd kwarg pins the spawned worker's working directory.

    Discovered mid-Stage-2 of Phase 9b: without an explicit cwd, the worker
    inherited the SCBench launcher's cwd (the slop-code monorepo), so the
    baseline gate's ``find . -type f`` saw thousands of unrelated files and
    the thrashing detector fired before any implementation.
    """
    contract_path = tmp_path / "contract.yaml"
    contract_path.write_text("intent: stub\nglobal_rules: []\nsequence: []\n")
    trace_dir = tmp_path / "trace"
    seen_cwd_file = tmp_path / "seen_cwd.txt"
    workspace = tmp_path / "expected_workspace"
    workspace.mkdir()

    script = (
        "import json, os, pathlib, sys\n"
        f"pathlib.Path(r'{seen_cwd_file}').write_text(os.getcwd())\n"
        f"trace_dir = pathlib.Path(r'{trace_dir}')\n"
        "trace_dir.mkdir(parents=True, exist_ok=True)\n"
        "run_id = os.environ['ADC_HARNESS_RUN_ID']\n"
        "trace_path = trace_dir / f'run-{run_id}.jsonl'\n"
        "trace_path.write_text(json.dumps({'event_type': 'llm_usage', 'cost_usd': 0.0}) + '\\n')\n"
        "envelope = {'status': 'complete', 'final_sha': 'abc',\n"
        "    'results': [{'variant': 'ProofSuccess', 'git_sha': 'abc', 'step_id': '01', 'summary': 'ok'}]}\n"
        "sys.stdout.write(json.dumps(envelope) + '\\n')\n"
        "sys.exit(0)\n"
    )
    _patch_popen_to_run_script(monkeypatch, script)

    cap = BudgetCap(
        max_cost_usd=1.0, max_wall_seconds=10, poll_interval_s=0.1,
        startup_grace_s=2.0,
    )
    guarded_invoke(
        contract_path=contract_path,
        cap=cap,
        trace_dir=trace_dir,
        run_id="cwd-test",
        cwd=workspace,
    )

    seen_cwd = seen_cwd_file.read_text().strip()
    # On macOS, /var/folders → /private/var/folders (symlink resolution).
    # Compare via realpath to be portable.
    assert pathlib.Path(seen_cwd).resolve() == workspace.resolve(), (
        f"worker subprocess ran in {seen_cwd!r}, expected {str(workspace)!r}"
    )


def test_guarded_invoke_inherits_caller_cwd_when_cwd_omitted(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When cwd is omitted, the worker inherits the caller's cwd (legacy default)."""
    contract_path = tmp_path / "contract.yaml"
    contract_path.write_text("intent: stub\nglobal_rules: []\nsequence: []\n")
    trace_dir = tmp_path / "trace"
    seen_cwd_file = tmp_path / "seen_cwd.txt"

    script = (
        "import json, os, pathlib, sys\n"
        f"pathlib.Path(r'{seen_cwd_file}').write_text(os.getcwd())\n"
        f"trace_dir = pathlib.Path(r'{trace_dir}')\n"
        "trace_dir.mkdir(parents=True, exist_ok=True)\n"
        "run_id = os.environ['ADC_HARNESS_RUN_ID']\n"
        "trace_path = trace_dir / f'run-{run_id}.jsonl'\n"
        "trace_path.write_text(json.dumps({'event_type': 'llm_usage', 'cost_usd': 0.0}) + '\\n')\n"
        "envelope = {'status': 'complete', 'final_sha': 'abc',\n"
        "    'results': [{'variant': 'ProofSuccess', 'git_sha': 'abc', 'step_id': '01', 'summary': 'ok'}]}\n"
        "sys.stdout.write(json.dumps(envelope) + '\\n')\n"
        "sys.exit(0)\n"
    )
    _patch_popen_to_run_script(monkeypatch, script)

    cap = BudgetCap(
        max_cost_usd=1.0, max_wall_seconds=10, poll_interval_s=0.1,
        startup_grace_s=2.0,
    )
    guarded_invoke(
        contract_path=contract_path,
        cap=cap,
        trace_dir=trace_dir,
        run_id="cwd-default-test",
        # cwd omitted → inherit caller cwd
    )

    seen_cwd = seen_cwd_file.read_text().strip()
    assert pathlib.Path(seen_cwd).resolve() == pathlib.Path.cwd().resolve()
