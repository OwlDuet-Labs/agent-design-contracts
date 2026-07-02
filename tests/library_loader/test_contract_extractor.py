"""Tests for src/adc_harness/library_loader/contract_extractor.py.

Validates Parity for:
- adc-library-loader-tool-03 (ContractExtractor)
"""
from __future__ import annotations

from pathlib import Path

from src.adc_harness.library_loader.contract_extractor import (
    ContractExpectations,
    ContractExtractor,
)

_SAMPLE = """---
contract_id: "adc-sample-001"
---

### [DataModel: Foo] <adc-sample-datamodel-01>
Some prose.

**Parity:**
- **Implementation Scope:** `src/pkg/foo.py::Foo`
- **Tests:** `tests/test_foo.py`

### [Tool: Bar] <adc-sample-tool-01>
**Parity:**
- **File:** `src/pkg/bar.py::Bar`
- **Implementation Scope:** `src/pkg/`
"""


# adc-library-loader-tool-03
def test_extract_markers_globs_and_symbols(tmp_path: Path) -> None:
    contract = tmp_path / "c.md"
    contract.write_text(_SAMPLE, encoding="utf-8")
    exp = ContractExtractor().extract(str(contract))
    assert exp.expected_markers == (
        "adc-sample-datamodel-01",
        "adc-sample-tool-01",
    )
    # Implementation-scope / File paths, symbol suffixes split off.
    assert "src/pkg/foo.py" in exp.implementation_globs
    assert "src/pkg/bar.py" in exp.implementation_globs
    assert "src/pkg/" in exp.implementation_globs
    assert exp.expected_symbols == ("Bar", "Foo")


# adc-library-loader-tool-03
def test_missing_file_yields_empty_expectations() -> None:
    exp = ContractExtractor().extract("/tmp/adc-ull-no-such-contract.md")
    assert exp == ContractExpectations()
    assert exp.expected_markers == ()
    assert exp.implementation_globs == ()
    assert exp.expected_symbols == ()


# adc-library-loader-tool-03
def test_no_parity_sections_is_valid(tmp_path: Path) -> None:
    contract = tmp_path / "bare.md"
    contract.write_text("### [DataModel: X] <adc-x-01>\nno parity here\n", encoding="utf-8")
    exp = ContractExtractor().extract(str(contract))
    assert exp.expected_markers == ("adc-x-01",)
    assert exp.implementation_globs == ()
    assert exp.expected_symbols == ()
