"""Tests for the match-exhaustiveness AST checker.

Validates Parity for:
- adc-harness-runtime-tool-03      (MatchExhaustivenessChecker)
- adc-harness-runtime-datamodel-03 (ExhaustivenessViolation)
"""
from __future__ import annotations

import dataclasses
import pathlib

import pytest

from src.adc_harness._test_utils.match_check import (
    DEFAULT_VARIANT_REGISTRY,
    ExhaustivenessViolation,
    check_match_exhaustiveness,
)


# adc-harness-runtime-datamodel-03
def test_violation_is_frozen() -> None:
    v = ExhaustivenessViolation(
        file_path=pathlib.Path("/tmp/x.py"),
        lineno=10,
        missing_variants=("ProofSuccess",),
        match_subject="result",
    )
    assert dataclasses.is_dataclass(v)
    with pytest.raises(dataclasses.FrozenInstanceError):
        v.lineno = 11  # type: ignore[misc]
    assert v.missing_variants == ("ProofSuccess",)


# adc-harness-runtime-tool-03
def test_returns_empty_on_full_coverage(tmp_path) -> None:
    src = tmp_path / "covered.py"
    src.write_text(
        """
from typing import Union
from src.adc_harness.domain import ProofSuccess, TypeMismatch, Escalation, ComputationResult


def consume(result: ComputationResult) -> str:
    match result:
        case ProofSuccess():
            return "p"
        case TypeMismatch():
            return "t"
        case Escalation():
            return "e"
"""
    )
    violations = check_match_exhaustiveness(src, sum_type="ComputationResult")
    assert violations == []


def test_returns_violation_on_missing_variant(tmp_path) -> None:
    src = tmp_path / "missing.py"
    src.write_text(
        """
from src.adc_harness.domain import ProofSuccess, TypeMismatch, Escalation, ComputationResult


def consume(result: ComputationResult) -> str:
    match result:
        case ProofSuccess():
            return "p"
        case TypeMismatch():
            return "t"
"""
    )
    violations = check_match_exhaustiveness(src, sum_type="ComputationResult")
    assert len(violations) == 1
    assert "Escalation" in violations[0].missing_variants
    assert violations[0].match_subject == "result"


def test_raising_wildcard_treated_as_exhaustive(tmp_path) -> None:
    src = tmp_path / "raising_wild.py"
    src.write_text(
        """
from src.adc_harness.domain import ProofSuccess, TypeMismatch, Escalation, ComputationResult


def consume(result: ComputationResult) -> str:
    match result:
        case ProofSuccess():
            return "p"
        case _:
            raise RuntimeError("unhandled variant")
"""
    )
    violations = check_match_exhaustiveness(src, sum_type="ComputationResult")
    assert violations == []


def test_non_raising_wildcard_treated_as_violation(tmp_path) -> None:
    src = tmp_path / "non_raising_wild.py"
    src.write_text(
        """
from src.adc_harness.domain import ProofSuccess, TypeMismatch, Escalation, ComputationResult


def consume(result: ComputationResult) -> str:
    match result:
        case ProofSuccess():
            return "p"
        case _:
            return "swallowed"
"""
    )
    violations = check_match_exhaustiveness(src, sum_type="ComputationResult")
    assert len(violations) == 1
    # Non-raising wildcard absorbs all variants → list every variant as missing.
    assert set(violations[0].missing_variants) == {
        "ProofSuccess",
        "TypeMismatch",
        "Escalation",
    }


def test_skips_match_over_unrelated_type(tmp_path) -> None:
    """A match over a non-Coproduct type is outside this checker's mandate."""
    src = tmp_path / "unrelated.py"
    src.write_text(
        """
def consume(value: int) -> str:
    match value:
        case 1:
            return "one"
        case _:
            return "other"
"""
    )
    violations = check_match_exhaustiveness(src, sum_type="ComputationResult")
    assert violations == []


def test_default_registry_has_known_coproducts() -> None:
    assert "ComputationResult" in DEFAULT_VARIANT_REGISTRY
    assert set(DEFAULT_VARIANT_REGISTRY["ComputationResult"]) == {
        "ProofSuccess",
        "TypeMismatch",
        "Escalation",
    }


def test_unknown_sum_type_raises(tmp_path) -> None:
    src = tmp_path / "x.py"
    src.write_text("x = 1\n")
    with pytest.raises(ValueError, match="unknown sum_type"):
        check_match_exhaustiveness(src, sum_type="MadeUpCoproduct")


def test_variant_registry_extension_works(tmp_path) -> None:
    src = tmp_path / "manager.py"
    src.write_text(
        """
class ProofSuccess: pass
class TypeMismatch: pass
class Escalation: pass
class CompilerPanic: pass


def consume(result: "ManagerComputationResult") -> str:
    match result:
        case ProofSuccess():
            return "ps"
        case TypeMismatch():
            return "tm"
        case Escalation():
            return "esc"
        case CompilerPanic():
            return "panic"
"""
    )
    violations = check_match_exhaustiveness(
        src,
        sum_type="ManagerComputationResult",
        variant_registry={
            "ManagerComputationResult": (
                "ProofSuccess",
                "TypeMismatch",
                "Escalation",
                "CompilerPanic",
            )
        },
    )
    assert violations == []
