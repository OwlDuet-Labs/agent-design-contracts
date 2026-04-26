"""Block-index query path.

Implements:
- ADC-IMPLEMENTS: adc-harness-blockindex-tool-01  (lookup_block)
- ADC-IMPLEMENTS: adc-harness-blockindex-cons-01  (Index is Additive Context)

Returns a ``IndexLookupResult`` Coproduct (``IndexHit | IndexMiss | IndexStale``).
Never raises; never auto-rebuilds.
"""
from __future__ import annotations

import json
import pathlib

from ..sandbox import SandboxedEnvironment
from .models import (
    BlockRecord,
    BlockSlice,
    IndexHit,
    IndexLookupResult,
    IndexMiss,
    IndexStale,
    SourceExcerpt,
)
from .staleness import check_staleness


MAX_NEIGHBOR_DEPTH: int = 2
"""Upper bound on ``neighbor_depth``. Deeper expansions are rejected."""

MAX_SOURCE_WINDOW: int = 100
"""Upper bound on ``source_window`` (lines per excerpt)."""

DEFAULT_NEIGHBOR_DEPTH: int = 1
DEFAULT_SOURCE_WINDOW: int = 20
DEFAULT_MAX_CHARS: int = 2000


# ADC-IMPLEMENTS: adc-harness-blockindex-tool-01
def lookup_block(
    block_id: str,
    neighbor_depth: int = DEFAULT_NEIGHBOR_DEPTH,
    source_window: int = DEFAULT_SOURCE_WINDOW,
    workspace: pathlib.Path | None = None,
    sandbox: SandboxedEnvironment | None = None,
) -> IndexLookupResult:
    """Query the on-disk block index for ``block_id``.

    Parameters mirror ``[Tool: lookup_block] <adc-harness-blockindex-tool-01>``.
    The optional ``workspace`` argument lets the caller (typically the runtime)
    point the lookup at a specific repo root; defaults to ``Path.cwd()``.

    Behavior:

    1. Read ``.adc/index/meta.json``; if absent or stale → ``IndexStale``.
    2. Stream ``.adc/index/blocks.jsonl`` for a matching record. If no match
       → ``IndexMiss`` with up to 5 substring-overlap suggestions.
    3. Materialize the slice (contract excerpt + windowed source/test
       excerpts + recursive neighbor slices up to ``neighbor_depth``).
    4. Apply ``BlockSlice.truncate_bottom(2000)`` per ``[Algorithm: Bottom-
       Anchored Slice Truncation] <adc-harness-blockindex-algo-04>``.
    5. Return ``IndexHit(slice=...)``.

    Bounds:
    - ``neighbor_depth`` clamped to ``[0, MAX_NEIGHBOR_DEPTH]``; values above
      the bound raise ``ValueError`` (caller bug, not user input).
    - ``source_window`` clamped likewise.
    """
    if neighbor_depth < 0 or neighbor_depth > MAX_NEIGHBOR_DEPTH:
        raise ValueError(
            f"lookup_block: neighbor_depth={neighbor_depth} outside "
            f"[0, {MAX_NEIGHBOR_DEPTH}]"
        )
    if source_window < 0 or source_window > MAX_SOURCE_WINDOW:
        raise ValueError(
            f"lookup_block: source_window={source_window} outside "
            f"[0, {MAX_SOURCE_WINDOW}]"
        )
    workspace = pathlib.Path(workspace).resolve() if workspace else pathlib.Path.cwd()
    sandbox = sandbox or SandboxedEnvironment()

    is_stale, head_sha, index_sha = check_staleness(workspace, sandbox)
    if is_stale:
        return IndexStale(workspace_sha=head_sha, index_sha=index_sha)

    blocks_path = workspace / ".adc" / "index" / "blocks.jsonl"
    if not blocks_path.exists():
        return IndexStale(workspace_sha=head_sha, index_sha=index_sha)

    all_records = _load_records(blocks_path)
    by_id: dict[str, BlockRecord] = {r.block_id: r for r in all_records}
    record = by_id.get(block_id)
    if record is None:
        suggestions = _suggest_ids(block_id, by_id.keys())
        return IndexMiss(block_id=block_id, suggestions=suggestions)

    visited: set[str] = set()
    slice_ = _materialize_slice(
        record, by_id, neighbor_depth, source_window, visited
    )
    truncated = slice_.truncate_bottom(DEFAULT_MAX_CHARS)
    return IndexHit(slice=truncated)


def _load_records(blocks_path: pathlib.Path) -> tuple[BlockRecord, ...]:
    """Stream the JSONL store into a tuple of ``BlockRecord``s.

    Malformed lines are skipped silently — the file is regenerable, and a
    half-applied write would have been replaced by ``rebuild_block_index``.
    """
    records: list[BlockRecord] = []
    try:
        text = blocks_path.read_text()
    except OSError:
        return ()
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            records.append(BlockRecord.from_jsonl(line))
        except (json.JSONDecodeError, ValueError, KeyError):
            continue
    return tuple(records)


def _suggest_ids(query: str, known_ids) -> tuple[str, ...]:
    """Return up to 5 known IDs sharing a substring with ``query``.

    Ranking: descending length of longest common substring with ``query``;
    ties broken alphabetically.
    """
    scored: list[tuple[int, str]] = []
    for kid in known_ids:
        overlap = _longest_common_substring_length(query, kid)
        if overlap > 0:
            scored.append((overlap, kid))
    scored.sort(key=lambda pair: (-pair[0], pair[1]))
    return tuple(kid for _, kid in scored[:5])


def _longest_common_substring_length(a: str, b: str) -> int:
    """Length of the longest common substring of ``a`` and ``b``."""
    if not a or not b:
        return 0
    n, m = len(a), len(b)
    # Rolling rows to keep memory O(min(n, m)).
    if m < n:
        a, b = b, a
        n, m = m, n
    prev = [0] * (m + 1)
    best = 0
    for i in range(1, n + 1):
        curr = [0] * (m + 1)
        ai = a[i - 1]
        for j in range(1, m + 1):
            if ai == b[j - 1]:
                curr[j] = prev[j - 1] + 1
                if curr[j] > best:
                    best = curr[j]
        prev = curr
    return best


def _materialize_slice(
    record: BlockRecord,
    by_id: dict[str, BlockRecord],
    neighbor_depth: int,
    source_window: int,
    visited: set[str],
) -> BlockSlice:
    """Materialize a ``BlockSlice`` for ``record``, recursing up to depth.

    Cycle break: ``visited`` is keyed on ``block_id`` and is mutated as we
    descend so a block is never re-expanded within a single ``lookup_block``
    call.
    """
    visited.add(record.block_id)
    contract_excerpt = _read_contract_excerpt(record)
    source_excerpts = tuple(
        _materialize_excerpt(m.path, m.lineno, source_window)
        for m in record.implements_markers
    )
    test_excerpts = tuple(
        _materialize_excerpt(m.path, m.lineno, source_window)
        for m in record.test_references
    )
    neighbors: tuple[BlockSlice, ...] = ()
    if neighbor_depth > 0:
        neighbor_slices: list[BlockSlice] = []
        for nid in record.parity_neighbors:
            if nid in visited:
                continue
            neighbor = by_id.get(nid)
            if neighbor is None:
                continue
            neighbor_slices.append(
                _materialize_slice(
                    neighbor, by_id, neighbor_depth - 1, source_window, visited
                )
            )
        neighbors = tuple(neighbor_slices)
    return BlockSlice(
        block=record,
        contract_excerpt=contract_excerpt,
        source_excerpts=source_excerpts,
        test_excerpts=test_excerpts,
        neighbors=neighbors,
    )


def _read_contract_excerpt(record: BlockRecord) -> str:
    """Read lines ``[contract_lineno_start..contract_lineno_end]`` from the contract."""
    if not record.contract_path or not record.contract_path.exists():
        return ""
    try:
        text = record.contract_path.read_text()
    except OSError:
        return ""
    lines = text.splitlines()
    start = max(1, record.contract_lineno_start)
    end = min(len(lines), record.contract_lineno_end)
    if start > end:
        return ""
    return "\n".join(lines[start - 1 : end])


def _materialize_excerpt(
    path: pathlib.Path, marker_lineno: int, source_window: int
) -> SourceExcerpt:
    """Read an ``N``-line window centered on ``marker_lineno`` from ``path``."""
    if not path.exists() or not path.is_file():
        return SourceExcerpt(path=path, lineno_start=0, lineno_end=0, text="")
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return SourceExcerpt(path=path, lineno_start=0, lineno_end=0, text="")
    lines = text.splitlines()
    half = source_window // 2
    start = max(1, marker_lineno - half)
    end = min(len(lines), marker_lineno + (source_window - half))
    excerpt_text = "\n".join(lines[start - 1 : end])
    return SourceExcerpt(
        path=path, lineno_start=start, lineno_end=end, text=excerpt_text
    )


__all__ = [
    "DEFAULT_MAX_CHARS",
    "DEFAULT_NEIGHBOR_DEPTH",
    "DEFAULT_SOURCE_WINDOW",
    "MAX_NEIGHBOR_DEPTH",
    "MAX_SOURCE_WINDOW",
    "lookup_block",
]
