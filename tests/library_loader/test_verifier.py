"""Tests for src/adc_harness/library_loader/verifier.py (+ package __init__).

Validates Parity for:
- adc-library-loader-tool-01 (LibraryVerifier / load_library)
- adc-library-loader-test-03 (End-to-End Verification on Sample Library)
"""
from __future__ import annotations

from pathlib import Path

import pytest

from src.adc_harness.library_loader import LibraryVerifier, load_library
from src.adc_harness.library_loader.contract_extractor import ContractExpectations
from src.adc_harness.library_loader.metadata import BridgeType, LanguageType

_FIXTURE = Path(__file__).parent / "fixtures" / "simple_python_lib"


class _FakeExtractor:
    """Extractor stub so the E2E test does not depend on a real contract file."""

    def __init__(self, expectations: ContractExpectations) -> None:
        self._exp = expectations

    def extract(self, contract_path: str) -> ContractExpectations:  # noqa: ARG002
        return self._exp


# adc-library-loader-test-03 (Python, high compliance)
def test_python_library_high_compliance() -> None:
    # Expect 4 of the fixture's 4 markers found + full interface match.
    exp = ContractExpectations(
        expected_markers=(
            "fixture-lib-01",
            "fixture-lib-create-task",
            "fixture-lib-list-tasks",
            "fixture-lib-complete-task",
        ),
        implementation_globs=("tests/.../simple_python_lib/",),
        expected_symbols=("create_task", "list_tasks", "complete_task", "TaskStore"),
    )
    verifier = LibraryVerifier(contract_extractor=_FakeExtractor(exp))
    result = verifier.verify(str(_FIXTURE), "ignored-by-fake-extractor")
    assert result.library.language is LanguageType.PYTHON
    assert result.library.bridge is BridgeType.DIRECT_IMPORT
    assert set(result.interface_matches) == {
        "create_task",
        "list_tasks",
        "complete_task",
        "TaskStore",
    }
    assert result.interface_missing == ()
    # All 4 markers present + full interface -> 1.0. (With one marker missing
    # it would be 0.9, per contract test-03's "4/5 markers ≈ 0.9" example.)
    assert result.compliance_score == pytest.approx(1.0)


# adc-library-loader-test-03 (partial markers -> ~0.9)
def test_partial_markers_scores_point_nine() -> None:
    exp = ContractExpectations(
        expected_markers=(
            "fixture-lib-01",
            "fixture-lib-create-task",
            "fixture-lib-list-tasks",
            "fixture-lib-complete-task",
            "fixture-lib-nonexistent",  # 5th marker: expected but NOT in source
        ),
        expected_symbols=("create_task", "list_tasks", "complete_task", "TaskStore"),
    )
    verifier = LibraryVerifier(contract_extractor=_FakeExtractor(exp))
    result = verifier.verify(str(_FIXTURE), "ignored")
    # 4/5 markers, full interface -> 0.5*0.8 + 0.5*1.0 = 0.9.
    assert result.compliance_score == pytest.approx(0.9)


# adc-library-loader-test-03 (unreadable path -> 0.0, no raise)
def test_unreadable_path_scores_zero_without_raising() -> None:
    exp = ContractExpectations(expected_symbols=("whatever",))
    verifier = LibraryVerifier(contract_extractor=_FakeExtractor(exp))
    result = verifier.verify("/tmp/adc-ull-nonexistent-lib-xyz", "ignored")
    assert result.compliance_score == pytest.approx(0.0)
    assert result.library.language is LanguageType.UNKNOWN
    assert result.library.bridge is BridgeType.NONE
    # interface_missing populated (contract test-03 Dart criterion analog).
    assert result.interface_missing == ("whatever",)
    assert result.trace != ""  # diagnostic present


# adc-library-loader-tool-01 (load_library convenience)
def test_load_library_returns_symbols_and_metadata() -> None:
    entry_points, metadata = load_library(str(_FIXTURE))
    assert metadata.language is LanguageType.PYTHON
    assert metadata.bridge is BridgeType.DIRECT_IMPORT
    assert "create_task" in entry_points
    assert metadata.entry_points == entry_points


def test_load_library_unknown_tree_is_total(tmp_path: Path) -> None:
    entry_points, metadata = load_library(str(tmp_path))
    assert entry_points == ()
    assert metadata.language is LanguageType.UNKNOWN
    assert metadata.bridge is BridgeType.NONE
