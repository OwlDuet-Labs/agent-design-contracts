"""Intersection-Type cumulative verifier.

Implements:
- ADC-IMPLEMENTS: adc-harness-runtime-algo-02      (CumulativeVerifier)
- ADC-IMPLEMENTS: adc-harness-runtime-datamodel-01 (VerifierOutcome)

The verifier maintains a ledger of all success commands that have previously
passed; verifying step *N* re-runs all of them plus *N*'s own command. A
regression in any prior invariant promotes the result to a failure with the
prior step's identifier.
"""
from __future__ import annotations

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

    def verify(self, step: SequenceStep) -> VerifierOutcome:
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
