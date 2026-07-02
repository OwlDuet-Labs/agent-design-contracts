"""Verification result model for the Universal Library Loader.

- ADC-IMPLEMENTS: adc-library-loader-datamodel-04   (VerificationResult)

Ported (Phase 10) and reconciled to the contract. PR #8's ``VerificationResult``
was a large mutable dataclass with a ``compliance_score`` *property* that mixed
signature-mismatch and marker logic. The contract replaces it with a *frozen*
dataclass whose ``compliance_score`` is a plain float field, computed by an
explicit formula (see ``compute_compliance_score``). Contract wins.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .metadata import LibraryMetadata


# ADC-IMPLEMENTS: adc-library-loader-datamodel-04
@dataclass(frozen=True)
class VerificationResult:
    """Output of ``LibraryVerifier.verify``.

    Compliance is reported as a score in ``[0.0, 1.0]`` plus structured
    diagnostics. Frozen; every field defaulted so a degenerate result
    (unreadable path, no bridge) is a valid value rather than an exception.
    """

    library: LibraryMetadata = field(default_factory=LibraryMetadata)
    compliance_score: float = 0.0
    markers_found: tuple[str, ...] = field(default_factory=tuple)
    markers_expected: tuple[str, ...] = field(default_factory=tuple)
    interface_matches: tuple[str, ...] = field(default_factory=tuple)
    interface_missing: tuple[str, ...] = field(default_factory=tuple)
    trace: str = ""


def compute_compliance_score(
    markers_found: tuple[str, ...],
    markers_expected: tuple[str, ...],
    interface_matches: tuple[str, ...],
    interface_missing: tuple[str, ...],
) -> float:
    """Weighted blend of marker-coverage and interface-match.

    Exactly the contract formula (datamodel-04 "Compliance Score Formula")::

        score = 0.5 * (|found ∩ expected| / max(1, |expected|))
              + 0.5 * (|matches| / max(1, |matches| + |missing|))

    Set intersection is used for the marker term so extra markers in source
    that are not expected do not inflate the score, and duplicates cannot
    over-count. Result is clamped into ``[0.0, 1.0]`` defensively.
    """
    expected_set = set(markers_expected)
    found_set = set(markers_found)
    marker_term = len(found_set & expected_set) / max(1, len(expected_set))

    match_count = len(interface_matches)
    interface_term = match_count / max(1, match_count + len(interface_missing))

    score = 0.5 * marker_term + 0.5 * interface_term
    return max(0.0, min(1.0, score))


__all__ = [
    "VerificationResult",
    "compute_compliance_score",
]
