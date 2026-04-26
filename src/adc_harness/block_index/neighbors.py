"""Parity-neighbor expansion.

Implements:
- ADC-IMPLEMENTS: adc-harness-blockindex-algo-05  (Neighbor Expansion)

Two blocks are neighbors iff they share at least one Parity source path or
test path. Used at index-build time (depth=1) to populate
``BlockRecord.parity_neighbors`` and at lookup time to expand
``BlockSlice.neighbors`` up to ``neighbor_depth`` levels.
"""
from __future__ import annotations

from .models import BlockRecord


# ADC-IMPLEMENTS: adc-harness-blockindex-algo-05
def expand_neighbors(
    record: BlockRecord,
    all_records: tuple[BlockRecord, ...],
    depth: int,
    visited: set[str] | None = None,
) -> tuple[str, ...]:
    """Return the IDs of blocks neighboring ``record`` up to ``depth`` levels.

    Block ``A`` is a neighbor of block ``B`` iff::

        A.block_id != B.block_id
        AND (set(A.parity_sources) ∩ set(B.parity_sources) != ∅
             OR set(A.parity_tests) ∩ set(B.parity_tests) != ∅)

    The relation is symmetric and not reflexive. Cycles are broken by the
    ``visited`` set (cumulative across recursion levels).
    """
    if depth <= 0:
        return ()
    visited = visited if visited is not None else set()
    visited.add(record.block_id)
    record_sources = set(str(p) for p in record.parity_sources)
    record_tests = set(str(p) for p in record.parity_tests)
    result: list[str] = []
    for other in all_records:
        if other.block_id in visited:
            continue
        if other.block_id == record.block_id:
            continue
        other_sources = set(str(p) for p in other.parity_sources)
        other_tests = set(str(p) for p in other.parity_tests)
        shares_source = bool(record_sources & other_sources)
        shares_test = bool(record_tests & other_tests)
        if shares_source or shares_test:
            result.append(other.block_id)
            visited.add(other.block_id)
            if depth > 1:
                result.extend(
                    expand_neighbors(other, all_records, depth - 1, visited)
                )
    return tuple(result)


__all__ = ["expand_neighbors"]
