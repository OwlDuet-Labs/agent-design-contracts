"""Queryable block index for task-minified worker context.

Implements contract ``contracts/harness/adc-harness-block-index-006.md``.

The index makes the Parity-section + ``ADC-IMPLEMENTS`` marker graph queryable
by ``MorphismEvaluator`` so the worker is handed a slice of context tied to
the morphism it is evaluating instead of reconstructing that subset via
``read_file`` and ``grep`` every turn.
"""
from __future__ import annotations

from .build import rebuild_block_index
from .lookup import MAX_NEIGHBOR_DEPTH, MAX_SOURCE_WINDOW, lookup_block
from .models import (
    BlockRecord,
    BlockSlice,
    IndexBuildReport,
    IndexHit,
    IndexLookupResult,
    IndexMiss,
    IndexStale,
    MarkerLocation,
    ParseError,
    SourceExcerpt,
)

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
    "MAX_NEIGHBOR_DEPTH",
    "MAX_SOURCE_WINDOW",
    "lookup_block",
    "rebuild_block_index",
]
