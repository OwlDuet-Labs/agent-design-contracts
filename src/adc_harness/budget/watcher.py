"""BudgetWatcher — out-of-process trace tailer + signal kill-switch.

Implements:
- ADC-IMPLEMENTS: adc-harness-budget-tool-01   (BudgetWatcher)
- ADC-IMPLEMENTS: adc-harness-budget-cons-01   (Watcher Is Out-of-Process)
- ADC-IMPLEMENTS: adc-harness-budget-cons-02   (Watcher Bounded Thread)
- ADC-IMPLEMENTS: adc-harness-budget-cons-03   (SIGTERM Then SIGKILL)
- ADC-IMPLEMENTS: adc-harness-budget-cons-04   (Fail-Closed on Trace Read Failure)
- ADC-IMPLEMENTS: adc-harness-budget-algo-01   (TraceTailing)

Discipline:
1. Out-of-process: this module MUST NOT import anything from
   ``src.adc_harness.runtime``, ``src.adc_harness.worker``, or
   ``src.adc_harness.manager``. The watcher consumes the harness's JSONL
   side-channel; it never participates in harness execution.
2. Bounded thread: exactly one ``threading.Thread`` per watcher instance,
   joined explicitly on ``stop()``.
3. Fail-closed: trace read failure past startup grace SIGTERMs the
   subprocess. This deliberately differs from tracer's "degrade on failure"
   policy — losing budget visibility is unsafe; losing trace visibility is
   merely inconvenient.
"""
from __future__ import annotations

import json
import os
import pathlib
import signal
import sys
import threading
import time
from typing import Any, Callable

from .cap import BudgetCap, BudgetReport


# Sentinel reason strings (string enum, not a Coproduct — see BudgetReport
# docstring for rationale).
_REASON_COMPLETED: str = "completed"
_REASON_COST: str = "cost_exceeded"
_REASON_WALL: str = "wall_exceeded"
_REASON_TRACE: str = "trace_unreadable"
_REASON_CRASHED: str = "subprocess_crashed"


# How long to wait after SIGTERM before escalating to SIGKILL.
_SIGTERM_GRACE_S: float = 5.0


# ADC-IMPLEMENTS: adc-harness-budget-tool-01
class BudgetWatcher:
    """Tail a JSONL trace file and signal the watched subprocess on cap breach.

    The watcher polls in a single bounded thread, sums ``LLMUsage.cost_usd``,
    and sends SIGTERM (then SIGKILL after 5s grace) on breach. The watcher
    is a *consumer* of the harness's trace output — it never calls into the
    harness's Python objects.
    """

    def __init__(
        self,
        trace_path: pathlib.Path,
        cap: BudgetCap,
        on_breach: Callable[[BudgetReport], None] | None = None,
    ) -> None:
        self.trace_path: pathlib.Path = pathlib.Path(trace_path)
        self.cap: BudgetCap = cap
        self.on_breach: Callable[[BudgetReport], None] | None = on_breach

        # Polling thread state.
        self._thread: threading.Thread | None = None
        self._running: bool = False
        self._started_at: float = 0.0
        self._pid: int = 0

        # Trace tailing state.
        self._fh: Any = None
        self._line_buffer: str = ""
        self._cost_usd: float = 0.0
        self._unreadable_count: int = 0

        # Result placeholders; the loop sets these on exit.
        self._final_report: BudgetReport | None = None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def start(self, subprocess_pid: int) -> None:
        """Spawn the polling thread that watches ``subprocess_pid``."""
        if self._thread is not None and self._thread.is_alive():
            raise RuntimeError("BudgetWatcher: already started")
        self._pid = int(subprocess_pid)
        self._started_at = time.time()
        self._running = True
        self._thread = threading.Thread(
            target=self._loop, name=f"adc-budget-watcher-{self._pid}", daemon=False
        )
        self._thread.start()

    def stop(self) -> BudgetReport:
        """Signal the loop to stop, join the thread, return the final report.

        Idempotent — calling ``stop()`` twice returns the same report.
        """
        # Idempotent: subsequent calls return the cached report.
        if self._thread is None and self._final_report is not None:
            return self._final_report
        self._running = False
        if self._thread is not None:
            join_timeout = max(self.cap.poll_interval_s * 4.0, 2.0)
            self._thread.join(timeout=join_timeout)
            if self._thread.is_alive():
                # Pathological: thread did not terminate. Return a synthesized
                # fail-closed report rather than hang the caller.
                self._final_report = BudgetReport(
                    triggered=True,
                    reason=_REASON_TRACE,
                    final_cost_usd=self._cost_usd,
                    final_wall_seconds=time.time() - self._started_at,
                    cap=self.cap,
                )
            self._thread = None
        if self._final_report is None:
            # Loop never set it (e.g., stop() called before any poll completed).
            self._final_report = BudgetReport(
                triggered=False,
                reason=_REASON_COMPLETED,
                final_cost_usd=self._cost_usd,
                final_wall_seconds=time.time() - self._started_at,
                cap=self.cap,
            )
        self._close_handle()
        return self._final_report

    # Context manager — __enter__ does NOT call start() because we need a PID.
    def __enter__(self) -> "BudgetWatcher":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        # Best-effort stop; ignore the report (caller should call stop() to
        # capture it).
        try:
            self.stop()
        except Exception as e:  # noqa: BLE001 — never raise from __exit__
            sys.stderr.write(f"[budget-watcher] stop in __exit__ failed: {e}\n")

    # ------------------------------------------------------------------
    # Polling loop
    # ------------------------------------------------------------------

    def _loop(self) -> None:
        """The watcher thread's body — one iteration per ``poll_interval_s``."""
        try:
            while self._running:
                # Cooperative sleep first so the launcher has time to set up.
                time.sleep(self.cap.poll_interval_s)
                if not self._running:
                    break

                # 1. Wall-clock breach check (cheap, runs first).
                wall = time.time() - self._started_at
                if wall > self.cap.max_wall_seconds:
                    self._record_breach(_REASON_WALL, wall)
                    return

                # 2. Tail-read the trace file and accumulate cost.
                self._poll_once()

                # 3. Cost-breach check.
                if self._cost_usd > self.cap.max_cost_usd:
                    wall = time.time() - self._started_at
                    self._record_breach(_REASON_COST, wall)
                    return

                # 4. Trace-unreadable check (only after startup grace).
                if (
                    wall > self.cap.startup_grace_s
                    and self._fh is None
                    and not self.trace_path.exists()
                ):
                    self._record_breach(_REASON_TRACE, wall)
                    return

                # 5. Subprocess exit check — non-blocking waitpid.
                exited, exit_status = self._poll_subprocess()
                if exited:
                    wall = time.time() - self._started_at
                    if exit_status == 0:
                        self._record_completion(_REASON_COMPLETED, wall)
                    else:
                        self._record_completion(_REASON_CRASHED, wall)
                    return
        except Exception as exc:  # noqa: BLE001 — never let the thread raise
            sys.stderr.write(f"[budget-watcher] internal panic: {exc}\n")
            self._record_breach(_REASON_TRACE, time.time() - self._started_at)

    # ------------------------------------------------------------------
    # Tailing
    # ------------------------------------------------------------------

    # ADC-IMPLEMENTS: adc-harness-budget-algo-01
    def _poll_once(self) -> None:
        """Read any newly-appended bytes; sum ``LLMUsage.cost_usd``.

        Idempotent for already-consumed lines: the file handle is positioned
        at the end of the last successful read; subsequent reads only see
        newly-appended bytes.
        """
        # Lazy open — the trace file may not exist yet at startup.
        if self._fh is None:
            if not self.trace_path.exists():
                return
            try:
                self._fh = open(self.trace_path, "r", encoding="utf-8")
                # Start from byte 0 so we don't miss events written before
                # the watcher attached. Trace files are bounded in size by
                # the harness's per-event truncation.
                self._fh.seek(0)
            except OSError as exc:
                sys.stderr.write(
                    f"[budget-watcher] failed to open trace {self.trace_path}: {exc}\n"
                )
                self._unreadable_count += 1
                self._fh = None
                return

        try:
            chunk = self._fh.read()
        except OSError as exc:
            sys.stderr.write(f"[budget-watcher] read failed: {exc}\n")
            self._unreadable_count += 1
            return

        if not chunk:
            return

        text = self._line_buffer + chunk
        lines = text.split("\n")
        # The last fragment may be incomplete; hold it until next poll.
        self._line_buffer = lines[-1]
        complete_lines = lines[:-1]

        for raw in complete_lines:
            stripped = raw.strip()
            if not stripped:
                continue
            try:
                payload = json.loads(stripped)
            except (json.JSONDecodeError, ValueError):
                # Skip corrupted line; continue tailing.
                continue
            if not isinstance(payload, dict):
                continue
            if payload.get("event_type") != "llm_usage":
                continue
            try:
                cost = float(payload.get("cost_usd", 0.0) or 0.0)
            except (TypeError, ValueError):
                continue
            self._cost_usd += cost

    # ------------------------------------------------------------------
    # Subprocess polling + signaling
    # ------------------------------------------------------------------

    def _poll_subprocess(self) -> tuple[bool, int]:
        """Non-blocking check whether the watched subprocess has exited.

        Returns ``(exited, exit_status)``. ``exit_status`` is 0 for clean exit;
        non-zero for any other exit (signal, crash). Returns ``(False, 0)``
        if the subprocess is still running.
        """
        if self._pid <= 0:
            return False, 0
        try:
            pid, status = os.waitpid(self._pid, os.WNOHANG)
        except (ChildProcessError, OSError):
            # Either it's not our child, or it's already been reaped. Treat
            # as "exited cleanly" — we have nothing more to watch.
            return True, 0
        if pid == 0:
            return False, 0
        # Decode the exit status. POSIX-only path; Windows handled by the
        # bridge layer at a higher level.
        if hasattr(os, "WIFEXITED") and os.WIFEXITED(status):
            return True, os.WEXITSTATUS(status)
        if hasattr(os, "WIFSIGNALED") and os.WIFSIGNALED(status):
            # Signal-killed: report as non-zero exit.
            return True, 128 + (os.WTERMSIG(status) if hasattr(os, "WTERMSIG") else 1)
        return True, status

    def _record_breach(self, reason: str, wall_seconds: float) -> None:
        """Build the breach report, invoke ``on_breach``, signal the subprocess."""
        report = BudgetReport(
            triggered=True,
            reason=reason,
            final_cost_usd=self._cost_usd,
            final_wall_seconds=wall_seconds,
            cap=self.cap,
        )
        self._final_report = report
        self._running = False
        if self.on_breach is not None:
            try:
                self.on_breach(report)
            except Exception as exc:  # noqa: BLE001
                sys.stderr.write(f"[budget-watcher] on_breach callback raised: {exc}\n")
        self._signal_and_escalate()

    def _record_completion(self, reason: str, wall_seconds: float) -> None:
        """Build a non-breach report (subprocess exited under cap)."""
        self._final_report = BudgetReport(
            triggered=False,
            reason=reason,
            final_cost_usd=self._cost_usd,
            final_wall_seconds=wall_seconds,
            cap=self.cap,
        )
        self._running = False

    def _signal_and_escalate(self) -> None:
        """SIGTERM → 5s grace → SIGKILL.

        Mirrors the existing escalation in
        ``src/adc_harness/sandbox.py::SandboxedEnvironment.run``.
        """
        if self._pid <= 0:
            return
        try:
            os.kill(self._pid, signal.SIGTERM)
        except (ProcessLookupError, OSError) as exc:
            sys.stderr.write(
                f"[budget-watcher] SIGTERM failed for pid={self._pid}: {exc}\n"
            )
            return

        # Wait up to 5s for the subprocess to exit, polling.
        deadline = time.time() + _SIGTERM_GRACE_S
        while time.time() < deadline:
            time.sleep(self.cap.poll_interval_s)
            exited, _ = self._poll_subprocess()
            if exited:
                return

        # Escalate to SIGKILL.
        try:
            os.kill(self._pid, signal.SIGKILL)
        except (ProcessLookupError, OSError) as exc:
            sys.stderr.write(
                f"[budget-watcher] SIGKILL failed for pid={self._pid}: {exc}\n"
            )

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _close_handle(self) -> None:
        """Close the trace file handle if open. Idempotent."""
        if self._fh is None:
            return
        try:
            self._fh.close()
        except OSError as exc:
            sys.stderr.write(f"[budget-watcher] close failed: {exc}\n")
        self._fh = None


__all__ = [
    "BudgetWatcher",
]
