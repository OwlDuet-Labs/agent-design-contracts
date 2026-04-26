"""Algebraic data types for the queryable block index.

Implements:
- ADC-IMPLEMENTS: adc-harness-blockindex-dm-01  (BlockRecord)
- ADC-IMPLEMENTS: adc-harness-blockindex-dm-02  (MarkerLocation)
- ADC-IMPLEMENTS: adc-harness-blockindex-dm-03  (SourceExcerpt)
- ADC-IMPLEMENTS: adc-harness-blockindex-dm-04  (BlockSlice)
- ADC-IMPLEMENTS: adc-harness-blockindex-dm-05  (IndexLookupResult Coproduct: IndexHit | IndexMiss | IndexStale)
- ADC-IMPLEMENTS: adc-harness-blockindex-dm-06  (IndexBuildReport)
- ADC-IMPLEMENTS: adc-harness-blockindex-dm-07  (ParseError)

All members are ``frozen=True, slots=True`` per
``[Constraint: Algebraic Data Types] <adc-harness-core-constraint-02>``. Defaults
eliminate ``Optional`` per ``[Constraint: Coproducts Only] <adc-harness-core-constraint-03>``.
"""
from __future__ import annotations

import dataclasses
import json
import pathlib
from dataclasses import dataclass
from typing import Union


# ADC-IMPLEMENTS: adc-harness-blockindex-dm-02
@dataclass(frozen=True, slots=True)
class MarkerLocation:
    """One ``ADC-IMPLEMENTS`` marker (or test reference) location.

    See ``[DataModel: MarkerLocation] <adc-harness-blockindex-dm-02>``.
    """

    path: pathlib.Path = pathlib.Path()
    lineno: int = 0
    context_line: str = ""


# ADC-IMPLEMENTS: adc-harness-blockindex-dm-03
@dataclass(frozen=True, slots=True)
class SourceExcerpt:
    """A windowed slice of a source/test file anchored on a marker.

    See ``[DataModel: SourceExcerpt] <adc-harness-blockindex-dm-03>``.
    """

    path: pathlib.Path = pathlib.Path()
    lineno_start: int = 0
    lineno_end: int = 0
    text: str = ""


# ADC-IMPLEMENTS: adc-harness-blockindex-dm-01
@dataclass(frozen=True, slots=True)
class BlockRecord:
    """One row per indexed design block.

    See ``[DataModel: BlockRecord] <adc-harness-blockindex-dm-01>``. Each line
    of ``.adc/index/blocks.jsonl`` deserializes to one ``BlockRecord``.
    """

    block_id: str = ""
    block_type: str = ""
    block_name: str = ""
    contract_path: pathlib.Path = pathlib.Path()
    contract_lineno_start: int = 0
    contract_lineno_end: int = 0
    parity_sources: tuple[pathlib.Path, ...] = ()
    parity_tests: tuple[pathlib.Path, ...] = ()
    parity_neighbors: tuple[str, ...] = ()
    implements_markers: tuple[MarkerLocation, ...] = ()
    test_references: tuple[MarkerLocation, ...] = ()

    def to_jsonl(self) -> str:
        """Serialize this record to a single JSONL line.

        ``pathlib.Path`` is rendered as its string form; tuples become arrays.
        """
        payload = {
            "block_id": self.block_id,
            "block_type": self.block_type,
            "block_name": self.block_name,
            "contract_path": str(self.contract_path),
            "contract_lineno_start": self.contract_lineno_start,
            "contract_lineno_end": self.contract_lineno_end,
            "parity_sources": [str(p) for p in self.parity_sources],
            "parity_tests": [str(p) for p in self.parity_tests],
            "parity_neighbors": list(self.parity_neighbors),
            "implements_markers": [_marker_to_dict(m) for m in self.implements_markers],
            "test_references": [_marker_to_dict(m) for m in self.test_references],
        }
        return json.dumps(payload, sort_keys=False)

    @classmethod
    def from_jsonl(cls, line: str) -> "BlockRecord":
        """Deserialize a JSONL line back into a ``BlockRecord``."""
        data = json.loads(line)
        return cls(
            block_id=str(data.get("block_id", "")),
            block_type=str(data.get("block_type", "")),
            block_name=str(data.get("block_name", "")),
            contract_path=pathlib.Path(str(data.get("contract_path", ""))),
            contract_lineno_start=int(data.get("contract_lineno_start", 0)),
            contract_lineno_end=int(data.get("contract_lineno_end", 0)),
            parity_sources=tuple(
                pathlib.Path(p) for p in data.get("parity_sources", []) or ()
            ),
            parity_tests=tuple(
                pathlib.Path(p) for p in data.get("parity_tests", []) or ()
            ),
            parity_neighbors=tuple(str(n) for n in data.get("parity_neighbors", []) or ()),
            implements_markers=tuple(
                _marker_from_dict(m) for m in data.get("implements_markers", []) or ()
            ),
            test_references=tuple(
                _marker_from_dict(m) for m in data.get("test_references", []) or ()
            ),
        )


def _marker_to_dict(m: MarkerLocation) -> dict:
    return {
        "path": str(m.path),
        "lineno": m.lineno,
        "context_line": m.context_line,
    }


def _marker_from_dict(d: dict) -> MarkerLocation:
    return MarkerLocation(
        path=pathlib.Path(str(d.get("path", ""))),
        lineno=int(d.get("lineno", 0)),
        context_line=str(d.get("context_line", "")),
    )


# ADC-IMPLEMENTS: adc-harness-blockindex-dm-04
@dataclass(frozen=True, slots=True)
class BlockSlice:
    """The payload returned by ``lookup_block`` on ``IndexHit``.

    Bundles the block's contract excerpt with windowed slices of every Parity-
    referenced source/test file plus (recursively, depth-bounded) Parity-neighbor
    blocks. See ``[DataModel: BlockSlice] <adc-harness-blockindex-dm-04>``.
    """

    block: BlockRecord = dataclasses.field(default_factory=BlockRecord)
    contract_excerpt: str = ""
    source_excerpts: tuple[SourceExcerpt, ...] = ()
    test_excerpts: tuple[SourceExcerpt, ...] = ()
    neighbors: tuple["BlockSlice", ...] = ()

    def total_chars(self) -> int:
        """Total character cost of the rendered slice.

        Sum of contract_excerpt + every source/test excerpt's text + recursive
        ``total_chars()`` of every neighbor.
        """
        total = len(self.contract_excerpt)
        for ex in self.source_excerpts:
            total += len(ex.text)
        for ex in self.test_excerpts:
            total += len(ex.text)
        for nb in self.neighbors:
            total += nb.total_chars()
        return total

    def truncate_bottom(self, max_chars: int = 2000) -> "BlockSlice":
        """Return a new ``BlockSlice`` whose ``total_chars()`` is at most ``max_chars``.

        Delegates to ``[Algorithm: Bottom-Anchored Slice Truncation]
        <adc-harness-blockindex-algo-04>``. The contract excerpt is preserved
        unconditionally — see the algorithm docstring for the full ordering.
        """
        # Local import to avoid a circular module dependency at load time.
        from .truncate import truncate_bottom

        return truncate_bottom(self, max_chars=max_chars)


# ADC-IMPLEMENTS: adc-harness-blockindex-dm-05
@dataclass(frozen=True, slots=True)
class IndexHit:
    """Coproduct variant: the queried block was found and a slice materialized."""

    slice: BlockSlice = dataclasses.field(default_factory=BlockSlice)


# ADC-IMPLEMENTS: adc-harness-blockindex-dm-05
@dataclass(frozen=True, slots=True)
class IndexMiss:
    """Coproduct variant: the queried block_id was not found.

    ``suggestions`` holds up to 5 known IDs sharing a substring with the query,
    ranked by descending overlap.
    """

    block_id: str = ""
    suggestions: tuple[str, ...] = ()


# ADC-IMPLEMENTS: adc-harness-blockindex-dm-05
@dataclass(frozen=True, slots=True)
class IndexStale:
    """Coproduct variant: the on-disk index does not match the current workspace SHA."""

    workspace_sha: str = ""
    index_sha: str = ""


# ADC-IMPLEMENTS: adc-harness-blockindex-dm-05
IndexLookupResult = Union[IndexHit, IndexMiss, IndexStale]
"""The Coproduct (Sum type) bounding every ``lookup_block`` return.

Mirrors the discipline of ``[DataModel: ComputationResult]
<adc-harness-core-datamodel-06>``. Consumers MUST dispatch via ``match/case``
covering all three variants per ``[Constraint: Coproducts Only]
<adc-harness-core-constraint-03>``. Statically enforced by ``[Tool:
MatchExhaustivenessChecker] <adc-harness-runtime-tool-03>`` with the registry
entry ``{"IndexLookupResult": ("IndexHit", "IndexMiss", "IndexStale")}``.
"""


# ADC-IMPLEMENTS: adc-harness-blockindex-dm-07
@dataclass(frozen=True, slots=True)
class ParseError:
    """A single non-fatal parse error encountered during index build.

    See ``[DataModel: ParseError] <adc-harness-blockindex-dm-07>``.
    """

    path: pathlib.Path = pathlib.Path()
    lineno: int = 0
    message: str = ""


# ADC-IMPLEMENTS: adc-harness-blockindex-dm-06
@dataclass(frozen=True, slots=True)
class IndexBuildReport:
    """The result of ``rebuild_block_index``.

    See ``[DataModel: IndexBuildReport] <adc-harness-blockindex-dm-06>``.
    """

    built_at_sha: str = ""
    block_count: int = 0
    marker_count: int = 0
    parse_errors: tuple[ParseError, ...] = ()
    duration_ms: int = 0


__all__ = [
    "BlockRecord",
    "BlockSlice",
    "IndexBuildReport",
    "IndexHit",
    "IndexLookupResult",
    "IndexMiss",
    "IndexStale",
    "MarkerLocation",
    "ParseError",
    "SourceExcerpt",
]
