"""Intersection-Type cumulative verifier.

Implements:
- ADC-IMPLEMENTS: adc-harness-runtime-algo-02      (CumulativeVerifier)
- ADC-IMPLEMENTS: adc-harness-runtime-datamodel-01 (VerifierOutcome)

The verifier maintains a ledger of all success commands that have previously
passed. Verifying step *N* runs three layers in order:

  0. Per-step file-presence pre-check (Phase 8.4) — each ``step.expected_outputs``
     path must exist and have ``mtime > step_started_at``. Skipped when
     ``expected_outputs`` is empty (backwards compatible). This is the
     structural guard against the Phase 8.3 "no-op step" loophole where a broad
     ``success_command`` like ``pytest tests/ -q`` could trivially pass on
     artifacts created by earlier steps without the current step doing any
     work.
  1. Local invariant — ``step.success_command`` must exit 0.
  2. Intersection — every previously-passing success_command in the ledger
     must STILL pass. A regression in any prior invariant fails the verify
     with the prior step's identifier.

All three layers must pass for a successful ``VerifierOutcome``. The ledger
is extended only after layer 2 succeeds, so a regression cannot pollute
future verifications.
"""
from __future__ import annotations

import pathlib
import shlex
from dataclasses import dataclass

from .domain import SequenceStep
from .sandbox import SandboxedEnvironment


# ADC-IMPLEMENTS: adc-harness-runtime-datamodel-01
@dataclass(frozen=True, slots=True)
class VerifierOutcome:
    """Result type returned by ``CumulativeVerifier.verify``."""

    passed: bool = False
    failed_step_id: str = ""
    trace: str = ""


# ADC-IMPLEMENTS: adc-harness-runtime-algo-02
class CumulativeVerifier:
    """Maintains an ordered ledger of step success commands.

    ``verify(step)`` runs the step's local command first (short-circuiting the
    common case), then re-runs every prior ledger command. Ledger extension
    happens *after* the full intersection passes, so a regression cannot
    pollute future verifications.
    """

    def __init__(self, repo_root: str, sandbox: SandboxedEnvironment | None = None) -> None:
        self.repo_root = repo_root
        self.sandbox = sandbox or SandboxedEnvironment()
        self._ledger: list[tuple[str, str]] = []

    @property
    def ledger(self) -> tuple[tuple[str, str], ...]:
        """Read-only view of the ledger as a tuple-of-tuples."""
        return tuple(self._ledger)

    def verify(
        self,
        step: SequenceStep,
        step_started_at: float = 0.0,
    ) -> VerifierOutcome:
        """Verify ``step`` against (a) file-presence, (b) local command, (c) ledger.

        ``step_started_at`` is a wall-clock timestamp (``time.time()``)
        captured by the orchestrator immediately before the worker begins
        this step. It is the freshness threshold for the file-presence
        pre-check: each declared output must have ``mtime > step_started_at``
        to count as fresh. Wall-clock is required because filesystem
        ``st_mtime`` is wall-clock — comparing it to a monotonic clock value
        would be a category error. Default ``0.0`` makes any pre-existing
        file count as fresh, preserving backwards compatibility with callers
        that do not yet pass the field.
        """
        # 0. Per-step file-presence pre-check (Phase 8.4).
        #    Cheap and deterministic; runs first so a "no-op" step that wrote
        #    nothing fails before we waste a subprocess on success_command.
        if step.expected_outputs:
            missing_or_stale: list[str] = []
            for rel_path in step.expected_outputs:
                abs_path = (pathlib.Path(self.repo_root) / rel_path).resolve()
                if not abs_path.exists():
                    missing_or_stale.append(f"missing: {rel_path}")
                    continue
                try:
                    mtime = abs_path.stat().st_mtime
                except OSError as exc:
                    missing_or_stale.append(f"stat failed for {rel_path}: {exc}")
                    continue
                if mtime <= step_started_at:
                    missing_or_stale.append(
                        f"stale (mtime <= step_started_at): {rel_path}"
                    )
            if missing_or_stale:
                trace = "expected_outputs check failed:\n" + "\n".join(
                    missing_or_stale
                )
                return VerifierOutcome(
                    passed=False,
                    failed_step_id=step.step_id,
                    trace=trace,
                )
        # 1. Local invariant — short-circuits the common case.
        local_result = self.sandbox.run(shlex.split(step.success_command), cwd=self.repo_root)
        if local_result.exit_code != 0:
            return VerifierOutcome(
                passed=False,
                failed_step_id=step.step_id,
                trace=local_result.output,
            )
        # 2. Intersection: every prior invariant must STILL hold.
        for prior_id, prior_cmd in self._ledger:
            prior_result = self.sandbox.run(shlex.split(prior_cmd), cwd=self.repo_root)
            if prior_result.exit_code != 0:
                return VerifierOutcome(
                    passed=False,
                    failed_step_id=prior_id,
                    trace=prior_result.output,
                )
        # 3. Extend ledger only after full intersection passes.
        self._ledger.append((step.step_id, step.success_command))
        return VerifierOutcome(passed=True, failed_step_id="", trace="")


__all__ = ["CumulativeVerifier", "VerifierOutcome"]
