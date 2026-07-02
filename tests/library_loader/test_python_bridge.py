"""Tests for src/adc_harness/library_loader/bridges/python_bridge.py.

Validates Parity for:
- adc-library-loader-tool-04 (PythonBridge)
"""
from __future__ import annotations

from pathlib import Path

from src.adc_harness.library_loader.bridges.python_bridge import PythonBridge
from src.adc_harness.library_loader.metadata import (
    BridgeType,
    LanguageType,
    LibraryMetadata,
)

_FIXTURE = Path(__file__).parent / "fixtures" / "simple_python_lib"


# adc-library-loader-tool-04
def test_introspects_public_symbols() -> None:
    meta = LibraryMetadata(
        name="simple_python_lib",
        path=str(_FIXTURE),
        language=LanguageType.PYTHON,
        bridge=BridgeType.DIRECT_IMPORT,
    )
    symbols = PythonBridge().introspect(meta)
    # __all__ is honored; only functions/classes are returned, sorted+deduped.
    assert symbols == ("TaskStore", "complete_task", "create_task", "list_tasks")


# adc-library-loader-tool-04
def test_unimportable_returns_empty_tuple(tmp_path: Path) -> None:
    # A path with no importable module -> () (low compliance, not a raise).
    meta = LibraryMetadata(
        path=str(tmp_path),
        language=LanguageType.PYTHON,
        bridge=BridgeType.DIRECT_IMPORT,
    )
    assert PythonBridge().introspect(meta) == ()
