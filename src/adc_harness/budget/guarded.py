"""guarded_invoke — convenience wrapper composing watcher + bridge.

Implements:
- ADC-IMPLEMENTS: adc-harness-budget-tool-02   (guarded_invoke)

Spawns the harness runtime as a subprocess (mirroring
``invoke_adc_compiler_typed``'s argv shape), attaches a ``BudgetWatcher`` to
its PID against a JSONL trace file at ``trace_dir / run-<id>.jsonl``, and
returns the harness result alongside the watcher's report.

On budget breach, the returned ``ManagerComputationResult`` is a
``CompilerPanic`` with a sentinel negative exit code identifying the
breach reason (-3 cost, -4 wall, -5 trace).
"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import uuid

from ..manager.bridge import (
    CompilerPanic,
    ManagerComputationResult,
    _decode_envelope,
    _result_from_envelope,
)
from ..sandbox import truncate_bottom
from .cap import BudgetCap, BudgetReport
from .watcher import BudgetWatcher


_STDERR_TRUNCATE_LIMIT: int = 2000


# Sentinel exit codes for the wrapper-side CompilerPanic. Negative because
# real subprocess exits cannot collide with these values.
_PANIC_COST_EXCEEDED: int = -3
_PANIC_WALL_EXCEEDED: int = -4
_PANIC_TRACE_UNREADABLE: int = -5


def _build_argv(contract_path: pathlib.Path, python_executable: str | None) -> list[str]:
    py = python_executable or sys.executable
    return [py, "-m", "adc_harness.runtime", "--contract", str(contract_path)]


def _panic_for_breach(
    report: BudgetReport,
    contract_path: pathlib.Path,
    argv: list[str],
    stderr_tail: str,
) -> CompilerPanic:
    """Map a triggered ``BudgetReport`` to a ``CompilerPanic`` variant."""
    if report.reason == "cost_exceeded":
        exit_code = _PANIC_COST_EXCEEDED
        prefix = f"budget_exceeded:cost ${report.final_cost_usd:.4f} > ${report.cap.max_cost_usd:.4f}"
    elif report.reason == "wall_exceeded":
        exit_code = _PANIC_WALL_EXCEEDED
        prefix = (
            f"budget_exceeded:wall {report.final_wall_seconds:.1f}s > "
            f"{report.cap.max_wall_seconds}s"
        )
    elif report.reason == "trace_unreadable":
        exit_code = _PANIC_TRACE_UNREADABLE
        prefix = "budget_exceeded:trace_unreadable"
    else:
        exit_code = -1
        prefix = f"budget_exceeded:{report.reason}"
    combined = prefix + ("\n" + stderr_tail if stderr_tail else "")
    truncated, _ = truncate_bottom(combined, _STDERR_TRUNCATE_LIMIT)
    return CompilerPanic(
        exit_code=exit_code,
        stderr_tail=truncated,
        contract_path=str(contract_path),
        invocation_command=tuple(argv),
    )


# ADC-IMPLEMENTS: adc-harness-budget-tool-02
def guarded_invoke(
    contract_path: pathlib.Path,
    cap: BudgetCap,
    trace_dir: pathlib.Path,
    *,
    run_id: str = "",
    python_executable: str | None = None,
    cwd: pathlib.Path | None = None,
) -> tuple[ManagerComputationResult, BudgetReport]:
    """Run the harness as a subprocess with a budget watcher attached.

    Returns ``(result, report)`` where ``result`` is the canonical
    manager-side variant (ProofSuccess / TypeMismatch / Escalation /
    CompilerPanic) and ``report`` is the watcher's final accounting.

    On budget breach (cost / wall / trace-unreadable), ``result`` is a
    ``CompilerPanic`` with a sentinel negative exit code; ``report.triggered``
    is ``True``.

    Phase 9a fix #4 (discovered mid-Stage 2): the optional ``cwd`` parameter
    is the working directory the worker subprocess runs in. When None (the
    test default), the worker inherits the caller's cwd. When SCBench drives
    us, ``cwd`` MUST be ``session.working_dir`` — otherwise the worker sees
    the entire SCBench monorepo as its workspace, the baseline gate floods
    the LLM with thousands of unrelated files, and the thrashing detector
    fires before any actual implementation happens.
    """
    contract_path = pathlib.Path(contract_path)
    trace_dir = pathlib.Path(trace_dir)
    trace_dir.mkdir(parents=True, exist_ok=True)

    if not run_id:
        run_id = uuid.uuid4().hex
    trace_path = trace_dir / f"run-{run_id}.jsonl"

    argv = _build_argv(contract_path, python_executable)

    # The runtime needs to know where to write its trace. v1 supplies the
    # run_id and trace_dir via env vars so a test runtime_factory can pick
    # them up; the production runtime will need wiring in a follow-up phase
    # (see contract block [Tool: guarded_invoke] note on Run-ID coordination).
    env = dict(os.environ)
    env["ADC_HARNESS_RUN_ID"] = run_id
    env["ADC_HARNESS_TRACE_DIR"] = str(trace_dir)

    popen = subprocess.Popen(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        cwd=str(cwd) if cwd is not None else None,
    )

    watcher = BudgetWatcher(trace_path=trace_path, cap=cap)
    watcher.start(popen.pid)

    # Block on the subprocess. Add 30s buffer for SIGTERM grace + jitter.
    wait_timeout = cap.max_wall_seconds + 30
    stdout_text = ""
    stderr_text = ""
    try:
        stdout_text, stderr_text = popen.communicate(timeout=wait_timeout)
    except subprocess.TimeoutExpired:
        # The watcher should have caught this; force-kill defensively.
        try:
            popen.kill()
        except OSError:
            pass
        try:
            stdout_text, stderr_text = popen.communicate(timeout=5)
        except (subprocess.TimeoutExpired, OSError):
            stdout_text = ""
            stderr_text = ""

    report = watcher.stop()
    exit_code = popen.returncode if popen.returncode is not None else -1

    stderr_tail, _ = truncate_bottom(stderr_text or "", _STDERR_TRUNCATE_LIMIT)

    # Budget-breach short-circuit: synthesize CompilerPanic.
    if report.triggered and report.reason in (
        "cost_exceeded",
        "wall_exceeded",
        "trace_unreadable",
    ):
        return (
            _panic_for_breach(report, contract_path, argv, stderr_tail),
            report,
        )

    # Normal path: map exit code → variant via the existing bridge logic.
    if exit_code in (0, 130, 140):
        envelope = _decode_envelope(stdout_text or "")
        try:
            result = _result_from_envelope(envelope, exit_code)
            return result, report
        except ValueError:
            pass  # fall through to CompilerPanic

    panic = CompilerPanic(
        exit_code=exit_code,
        stderr_tail=stderr_tail,
        contract_path=str(contract_path),
        invocation_command=tuple(argv),
    )
    return panic, report


__all__ = [
    "guarded_invoke",
]
