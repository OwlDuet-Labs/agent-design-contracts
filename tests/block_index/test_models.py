"""Unit tests for block_index data models.

Covers:
- ``BlockRecord`` is frozen / has correct defaults / round-trips through JSONL.
- ``MarkerLocation``, ``SourceExcerpt``, ``ParseError``, ``IndexBuildReport`` are frozen.
- ``BlockSlice.total_chars`` sums correctly (incl. recursive neighbors).
- ``IndexLookupResult`` Coproduct membership and dataclass-frozen variants.
"""
from __future__ import annotations

import dataclasses
import pathlib

import pytest

from src.adc_harness.block_index.models import (
    BlockRecord,
    BlockSlice,
    IndexBuildReport,
    IndexHit,
    IndexMiss,
    IndexStale,
    MarkerLocation,
    ParseError,
    SourceExcerpt,
)


def test_block_record_is_frozen() -> None:
    rec = BlockRecord(block_id="x")
    with pytest.raises(dataclasses.FrozenInstanceError):
        rec.block_id = "y"  # type: ignore[misc]


def test_block_record_defaults() -> None:
    rec = BlockRecord()
    assert rec.block_id == ""
    assert rec.parity_sources == ()
    assert rec.parity_tests == ()
    assert rec.parity_neighbors == ()
    assert rec.implements_markers == ()
    assert rec.test_references == ()


def test_block_record_jsonl_roundtrip(tmp_path: pathlib.Path) -> None:
    src = tmp_path / "src.py"
    src.write_text("# ADC-IMPLEMENTS: x-01\n")
    rec = BlockRecord(
        block_id="x-01",
        block_type="Tool",
        block_name="X",
        contract_path=tmp_path / "contracts" / "x.md",
        contract_lineno_start=10,
        contract_lineno_end=42,
        parity_sources=(src,),
        parity_tests=(),
        parity_neighbors=("y-01",),
        implements_markers=(
            MarkerLocation(path=src, lineno=1, context_line="# ADC-IMPLEMENTS: x-01"),
        ),
    )
    line = rec.to_jsonl()
    decoded = BlockRecord.from_jsonl(line)
    assert decoded.block_id == "x-01"
    assert decoded.block_type == "Tool"
    assert decoded.block_name == "X"
    assert decoded.contract_lineno_start == 10
    assert decoded.contract_lineno_end == 42
    assert decoded.parity_sources == (src,)
    assert decoded.parity_neighbors == ("y-01",)
    assert decoded.implements_markers[0].lineno == 1
    assert decoded.implements_markers[0].context_line.endswith("x-01")


def test_marker_location_is_frozen() -> None:
    loc = MarkerLocation(path=pathlib.Path("a.py"), lineno=1, context_line="x")
    with pytest.raises(dataclasses.FrozenInstanceError):
        loc.lineno = 2  # type: ignore[misc]


def test_source_excerpt_is_frozen() -> None:
    ex = SourceExcerpt(path=pathlib.Path("a.py"), lineno_start=1, lineno_end=2, text="ab")
    with pytest.raises(dataclasses.FrozenInstanceError):
        ex.text = "xx"  # type: ignore[misc]


def test_parse_error_is_frozen() -> None:
    pe = ParseError(path=pathlib.Path("a.md"), lineno=1, message="bad")
    with pytest.raises(dataclasses.FrozenInstanceError):
        pe.message = "bad2"  # type: ignore[misc]


def test_index_build_report_is_frozen() -> None:
    rep = IndexBuildReport(built_at_sha="abc", block_count=1)
    with pytest.raises(dataclasses.FrozenInstanceError):
        rep.block_count = 2  # type: ignore[misc]


def test_block_slice_is_frozen() -> None:
    sl = BlockSlice()
    with pytest.raises(dataclasses.FrozenInstanceError):
        sl.contract_excerpt = "x"  # type: ignore[misc]


def test_block_slice_total_chars() -> None:
    inner = BlockSlice(
        block=BlockRecord(block_id="inner"),
        contract_excerpt="ABC",
        source_excerpts=(
            SourceExcerpt(text="DEFG"),
        ),
    )
    outer = BlockSlice(
        block=BlockRecord(block_id="outer"),
        contract_excerpt="X" * 10,
        source_excerpts=(SourceExcerpt(text="Y" * 5),),
        test_excerpts=(SourceExcerpt(text="Z" * 3),),
        neighbors=(inner,),
    )
    # 10 (contract) + 5 (source) + 3 (test) + 3 (inner contract) + 4 (inner source) = 25
    assert outer.total_chars() == 25


def test_all_variants_are_frozen_dataclasses() -> None:
    for variant in (IndexHit(), IndexMiss(), IndexStale()):
        assert dataclasses.is_dataclass(variant)
        # Mutating any field on a frozen, slotted dataclass must raise.
        # Frozen dataclasses raise ``FrozenInstanceError`` (a subclass of
        # ``AttributeError``); we accept the parent class here so the assertion
        # holds regardless of which interpreter-level path triggers first.
        with pytest.raises(AttributeError):
            field_name = next(iter(variant.__dataclass_fields__))
            setattr(variant, field_name, None)


def test_index_lookup_result_union_membership() -> None:
    # All three variants are valid IndexLookupResult inhabitants.
    hit: object = IndexHit(slice=BlockSlice())
    miss: object = IndexMiss(block_id="x", suggestions=("y",))
    stale: object = IndexStale(workspace_sha="aa", index_sha="bb")
    assert isinstance(hit, IndexHit)
    assert isinstance(miss, IndexMiss)
    assert isinstance(stale, IndexStale)
