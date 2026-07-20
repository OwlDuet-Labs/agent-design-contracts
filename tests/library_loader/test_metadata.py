"""Tests for src/adc_harness/library_loader/metadata.py.

Validates Parity for:
- adc-library-loader-datamodel-01 (LanguageType)
- adc-library-loader-datamodel-02 (BridgeType)
- adc-library-loader-datamodel-03 (LibraryMetadata)
"""
from __future__ import annotations

import dataclasses

import pytest

from src.adc_harness.library_loader.metadata import (
    BridgeType,
    LanguageType,
    LibraryMetadata,
    select_bridge,
)


# adc-library-loader-datamodel-01
def test_language_type_string_values() -> None:
    # str-Enum: members compare equal to their string values.
    assert LanguageType.PYTHON == "python"
    assert LanguageType.DART == "dart"
    assert LanguageType.UNKNOWN == "unknown"
    # UNKNOWN is the sentinel in place of Optional.
    assert LanguageType.UNKNOWN.value == "unknown"
    # Exactly the contract-declared members, no more.
    assert {m.value for m in LanguageType} == {
        "python",
        "node",
        "rust",
        "go",
        "java",
        "dart",
        "unknown",
    }


# adc-library-loader-datamodel-02
def test_bridge_type_selection_policy() -> None:
    # Contract Selection Policy (datamodel-02).
    assert select_bridge(LanguageType.PYTHON) is BridgeType.DIRECT_IMPORT
    assert select_bridge(LanguageType.NODE) is BridgeType.RPC_SUBPROCESS
    assert select_bridge(LanguageType.DART) is BridgeType.RPC_SUBPROCESS
    assert select_bridge(LanguageType.RUST) is BridgeType.CLI_FALLBACK
    assert select_bridge(LanguageType.GO) is BridgeType.CLI_FALLBACK
    assert select_bridge(LanguageType.JAVA) is BridgeType.CLI_FALLBACK
    # UNKNOWN (and anything without a bridge) -> NONE sentinel.
    assert select_bridge(LanguageType.UNKNOWN) is BridgeType.NONE
    assert {m.value for m in BridgeType} == {
        "direct_import",
        "rpc_subprocess",
        "cli_fallback",
        "none",
    }


# adc-library-loader-datamodel-03
def test_library_metadata_defaults() -> None:
    meta = LibraryMetadata()
    # Every field defaulted; absence encoded via ""/UNKNOWN/NONE/() — no None.
    assert meta.name == ""
    assert meta.path == ""
    assert meta.language is LanguageType.UNKNOWN
    assert meta.bridge is BridgeType.NONE
    assert meta.version == ""
    assert meta.entry_points == ()
    # Frozen dataclass — assignment raises.
    assert dataclasses.is_dataclass(meta)
    assert LibraryMetadata.__dataclass_params__.frozen is True
    with pytest.raises(dataclasses.FrozenInstanceError):
        meta.name = "x"  # type: ignore[misc]
