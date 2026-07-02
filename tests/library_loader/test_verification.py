"""Tests for src/adc_harness/library_loader/verification.py.

Validates Parity for:
- adc-library-loader-datamodel-04 (VerificationResult + compliance score formula)
"""
from __future__ import annotations

import dataclasses

import pytest

from src.adc_harness.library_loader.verification import (
    VerificationResult,
    compute_compliance_score,
)


# adc-library-loader-datamodel-04
def test_score_formula() -> None:
    # score = 0.5*(|found∩expected|/max(1,|expected|))
    #       + 0.5*(|matches|/max(1,|matches|+|missing|))

    # 4/5 markers, full interface match -> 0.5*0.8 + 0.5*1.0 = 0.9 (contract test-03).
    score = compute_compliance_score(
        markers_found=("a", "b", "c", "d"),
        markers_expected=("a", "b", "c", "d", "e"),
        interface_matches=("f1", "f2", "f3"),
        interface_missing=(),
    )
    assert score == pytest.approx(0.9)

    # Missing all interface symbols, no markers -> 0.0.
    zero = compute_compliance_score(
        markers_found=(),
        markers_expected=("x",),
        interface_matches=(),
        interface_missing=("f1", "f2"),
    )
    assert zero == pytest.approx(0.0)

    # No expectations at all -> both terms use max(1, 0)=1 denominator -> 0.0.
    empty = compute_compliance_score((), (), (), ())
    assert empty == pytest.approx(0.0)

    # Perfect: all markers, all interface -> 1.0.
    perfect = compute_compliance_score(
        markers_found=("a", "b"),
        markers_expected=("a", "b"),
        interface_matches=("f",),
        interface_missing=(),
    )
    assert perfect == pytest.approx(1.0)

    # Extra found markers not in expected do NOT inflate the score (set ∩).
    capped = compute_compliance_score(
        markers_found=("a", "b", "z", "z"),
        markers_expected=("a", "b"),
        interface_matches=("f",),
        interface_missing=(),
    )
    assert capped == pytest.approx(1.0)


def test_verification_result_is_frozen_with_defaults() -> None:
    result = VerificationResult()
    assert result.compliance_score == 0.0
    assert result.markers_found == ()
    assert result.markers_expected == ()
    assert result.interface_matches == ()
    assert result.interface_missing == ()
    assert result.trace == ""
    assert VerificationResult.__dataclass_params__.frozen is True
    with pytest.raises(dataclasses.FrozenInstanceError):
        result.compliance_score = 1.0  # type: ignore[misc]
