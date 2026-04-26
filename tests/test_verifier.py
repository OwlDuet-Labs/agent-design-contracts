"""Tests for src/adc_harness/verifier.py — Phase 5 Intersection-type verifier.

Validates Parity for:
- adc-harness-runtime-algo-02      (CumulativeVerifier)
- adc-harness-runtime-datamodel-01 (VerifierOutcome)
"""
from __future__ import annotations

import dataclasses

import pytest

from src.adc_harness.domain import SequenceStep
from src.adc_harness.verifier import CumulativeVerifier, VerifierOutcome


# adc-harness-runtime-datamodel-01
def test_outcome_is_frozen() -> None:
    outcome = VerifierOutcome(passed=True)
    assert dataclasses.is_dataclass(outcome)
    with pytest.raises(dataclasses.FrozenInstanceError):
        outcome.passed = False  # type: ignore[misc]


def _step(step_id: str, success_command: str) -> SequenceStep:
    return SequenceStep(step_id=step_id, success_command=success_command)


# adc-harness-runtime-algo-02
def test_verify_passes_when_all_invariants_hold(tmp_path) -> None:
    """Local pass + no prior ledger ⇒ pass + ledger extended."""
    verifier = CumulativeVerifier(repo_root=str(tmp_path))
    step = _step("01_first", "true")  # exit 0
    outcome = verifier.verify(step)
    assert outcome.passed is True
    assert outcome.failed_step_id == ""
    assert verifier.ledger == (("01_first", "true"),)


def test_verify_fails_on_local_command(tmp_path) -> None:
    """A local command failure produces failed_step_id == this step's id."""
    verifier = CumulativeVerifier(repo_root=str(tmp_path))
    step = _step("02_local_fail", "false")  # exit 1
    outcome = verifier.verify(step)
    assert outcome.passed is False
    assert outcome.failed_step_id == "02_local_fail"
    # Ledger unchanged on failure.
    assert verifier.ledger == ()


def test_ledger_not_extended_on_failure(tmp_path) -> None:
    verifier = CumulativeVerifier(repo_root=str(tmp_path))
    # Add a passing prior so the ledger is non-empty before the failure.
    assert verifier.verify(_step("01_pass", "true")).passed is True
    pre_ledger = verifier.ledger
    outcome = verifier.verify(_step("02_fail", "false"))
    assert outcome.passed is False
    # Ledger MUST NOT include 02_fail.
    assert verifier.ledger == pre_ledger


def test_verify_fails_when_prior_invariant_regresses(tmp_path) -> None:
    """Local passes, but a prior ledger command starts failing → fail with prior id."""
    flag_file = tmp_path / "flag"
    flag_file.write_text("ok")
    # Prior command: fails when /tmp/flag is missing.
    prior_command = f"test -f {flag_file}"
    verifier = CumulativeVerifier(repo_root=str(tmp_path))
    assert verifier.verify(_step("01_prior", prior_command)).passed is True
    # Now the second step's local command passes…
    flag_file.unlink()
    # …but the prior ledger entry now regresses.
    outcome = verifier.verify(_step("02_local_pass", "true"))
    assert outcome.passed is False
    assert outcome.failed_step_id == "01_prior"
    # Ledger MUST NOT have been extended with 02_local_pass.
    assert verifier.ledger == (("01_prior", prior_command),)


def test_ledger_extension_order(tmp_path) -> None:
    """Sequential successful verifies append to the ledger in order."""
    verifier = CumulativeVerifier(repo_root=str(tmp_path))
    for i in range(1, 4):
        step = _step(f"0{i}_step", "true")
        assert verifier.verify(step).passed is True
    assert [sid for sid, _ in verifier.ledger] == ["01_step", "02_step", "03_step"]
