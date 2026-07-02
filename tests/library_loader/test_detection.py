"""Tests for src/adc_harness/library_loader/detection.py.

Validates Parity for:
- adc-library-loader-algo-01 (detect_language)
- adc-library-loader-test-01 (Language Detection Priority)
"""
from __future__ import annotations

from pathlib import Path

from src.adc_harness.library_loader.detection import detect_language
from src.adc_harness.library_loader.metadata import LanguageType


# adc-library-loader-algo-01 / adc-library-loader-test-01
def test_metadata_takes_priority_over_extensions(tmp_path: Path) -> None:
    # A tree with pyproject.toml AND a majority of .dart files is PYTHON:
    # project-metadata signal beats the extension census (contract pass criteria).
    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n")
    for i in range(5):
        (tmp_path / f"mod{i}.dart").write_text("void main() {}\n")
    (tmp_path / "one.py").write_text("x = 1\n")
    assert detect_language(str(tmp_path)) is LanguageType.PYTHON


# adc-library-loader-algo-01
def test_extension_plurality_fallback(tmp_path: Path) -> None:
    # No metadata files -> plurality of recognized extensions wins.
    for i in range(4):
        (tmp_path / f"m{i}.dart").write_text("void main() {}\n")
    (tmp_path / "solo.rs").write_text("fn main() {}\n")
    assert detect_language(str(tmp_path)) is LanguageType.DART


# adc-library-loader-algo-01
def test_empty_tree_returns_unknown(tmp_path: Path) -> None:
    # Empty / unrecognized tree -> UNKNOWN, never raises.
    assert detect_language(str(tmp_path)) is LanguageType.UNKNOWN
    (tmp_path / "notes.txt").write_text("hello\n")
    assert detect_language(str(tmp_path)) is LanguageType.UNKNOWN


def test_missing_path_returns_unknown_without_raising() -> None:
    # A non-existent path is UNKNOWN, not an exception (verify() is total).
    assert detect_language("/tmp/adc-ull-nonexistent-xyz-123") is LanguageType.UNKNOWN


def test_each_metadata_indicator(tmp_path: Path) -> None:
    cases = {
        "package.json": LanguageType.NODE,
        "Cargo.toml": LanguageType.RUST,
        "go.mod": LanguageType.GO,
        "pom.xml": LanguageType.JAVA,
        "pubspec.yaml": LanguageType.DART,
    }
    for filename, expected in cases.items():
        d = tmp_path / expected.value
        d.mkdir()
        (d / filename).write_text("{}\n")
        assert detect_language(str(d)) is expected
