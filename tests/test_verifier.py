"""Tests for src/adc_harness/verifier.py — Phase 5 Intersection-type verifier.

Validates Parity for:
- adc-harness-runtime-algo-02      (CumulativeVerifier)
- adc-harness-runtime-datamodel-01 (VerifierOutcome)

Phase 8.4 additions cover the per-step file-presence pre-check
(``[TestScenario: Per-Step File Presence] <adc-harness-runtime-test-05>``).
"""
from __future__ import annotations

import dataclasses
import os
import pathlib
import time

import pytest

from src.adc_harness.domain import SequenceStep
from src.adc_harness.verifier import CumulativeVerifier, VerifierOutcome


# adc-harness-runtime-datamodel-01
def test_outcome_is_frozen() -> None:
    outcome = VerifierOutcome(passed=True)
    assert dataclasses.is_dataclass(outcome)
    with pytest.raises(dataclasses.FrozenInstanceError):
        outcome.passed = False  # type: ignore[misc]


def _step(
    step_id: str,
    success_command: str,
    expected_outputs: tuple[pathlib.Path, ...] = (),
) -> SequenceStep:
    return SequenceStep(
        step_id=step_id,
        success_command=success_command,
        expected_outputs=expected_outputs,
    )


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


# -----------------------------------------------------------------------------
# Phase 8.4 — Per-step file-presence pre-check
# adc-harness-runtime-test-05
# -----------------------------------------------------------------------------


def test_presence_check_passes_when_outputs_exist_and_fresh(tmp_path) -> None:
    """A step that creates its declared output AFTER step_started_at passes."""
    verifier = CumulativeVerifier(repo_root=str(tmp_path))
    step_started_at = time.time()
    # Worker writes a fresh file after step_started_at.
    output_file = tmp_path / "app.py"
    # Sleep a tiny amount to guarantee mtime > step_started_at on filesystems
    # whose mtime resolution is coarser than monotonic().
    time.sleep(0.01)
    output_file.write_text("# fresh\n")
    step = _step("01_writes_app", "true", expected_outputs=(pathlib.Path("app.py"),))
    outcome = verifier.verify(step, step_started_at=step_started_at)
    assert outcome.passed is True
    assert outcome.failed_step_id == ""
    # Ledger MUST have been extended once both presence + local pass.
    assert verifier.ledger == (("01_writes_app", "true"),)


def test_presence_check_fails_when_output_missing(tmp_path) -> None:
    """A step whose declared output was never written fails before success_command runs."""
    verifier = CumulativeVerifier(repo_root=str(tmp_path))
    step_started_at = time.time()
    # Worker did NOTHING — output file is missing.
    step = _step(
        "01_no_op",
        "true",  # would trivially pass if the local command ran
        expected_outputs=(pathlib.Path("missing.py"),),
    )
    outcome = verifier.verify(step, step_started_at=step_started_at)
    assert outcome.passed is False
    assert outcome.failed_step_id == "01_no_op"
    assert "missing" in outcome.trace
    assert "missing.py" in outcome.trace
    # Ledger MUST NOT have been extended.
    assert verifier.ledger == ()


def test_presence_check_fails_when_output_stale(tmp_path) -> None:
    """A pre-existing artifact (mtime <= step_started_at) is rejected as stale."""
    verifier = CumulativeVerifier(repo_root=str(tmp_path))
    # Pre-existing file BEFORE the step starts — exactly the Phase 8.3 loophole
    # case where step N "passes" because step N-1 already wrote the artifact.
    stale_file = tmp_path / "leftover.py"
    stale_file.write_text("# pre-existing\n")
    # Force mtime into the past so it is unambiguously <= step_started_at,
    # regardless of monotonic clock skew.
    past = time.time() - 60.0
    os.utime(stale_file, (past, past))
    # Captured AFTER the file existed but with mtime forced to the past, so
    # the file is unambiguously "stale" relative to the threshold.
    step_started_at = time.time()
    step = _step(
        "02_no_op_after_prior",
        "true",
        expected_outputs=(pathlib.Path("leftover.py"),),
    )
    outcome = verifier.verify(step, step_started_at=step_started_at)
    assert outcome.passed is False
    assert outcome.failed_step_id == "02_no_op_after_prior"
    assert "stale" in outcome.trace
    assert "leftover.py" in outcome.trace
    assert verifier.ledger == ()


def test_presence_check_skipped_when_expected_outputs_empty(tmp_path) -> None:
    """Backwards compatibility: empty expected_outputs reduces to v1 behavior."""
    verifier = CumulativeVerifier(repo_root=str(tmp_path))
    step = _step("01_legacy", "true", expected_outputs=())
    # No timestamp passed → defaults to 0.0 (the v1-compatible call shape).
    outcome = verifier.verify(step)
    assert outcome.passed is True
    assert verifier.ledger == (("01_legacy", "true"),)


def test_intersection_still_runs_after_presence_passes(tmp_path) -> None:
    """Pre-check passing does not bypass the local + ledger checks."""
    verifier = CumulativeVerifier(repo_root=str(tmp_path))
    step_started_at = time.time()
    # Output exists and is fresh (presence check will pass)…
    time.sleep(0.01)
    (tmp_path / "out.py").write_text("# fresh\n")
    # …but the local success_command fails. The verify MUST report failure
    # from the local command, not silently pass on the presence check.
    step = _step(
        "01_writes_then_fails",
        "false",  # exit 1
        expected_outputs=(pathlib.Path("out.py"),),
    )
    outcome = verifier.verify(step, step_started_at=step_started_at)
    assert outcome.passed is False
    assert outcome.failed_step_id == "01_writes_then_fails"
    # Ledger MUST NOT have been extended (local failed).
    assert verifier.ledger == ()
