"""Bottom-anchored slice truncation.

Implements:
- ADC-IMPLEMENTS: adc-harness-blockindex-algo-04  (Bottom-Anchored Slice Truncation)

Drops content from the bottom of a ``BlockSlice`` so the most important pieces
— the contract excerpt and the earliest source markers — are preserved. The
contract excerpt is preserved unconditionally; truncating it would defeat the
purpose. Mirrors ``[Algorithm: Bottom-Truncation] <adc-harness-core-algo-03>``
at the slice-payload layer per ``[Constraint: Paranoid I/O]
<adc-harness-core-constraint-05>``.
"""
from __future__ import annotations

import dataclasses

from .models import BlockSlice, SourceExcerpt


# ADC-IMPLEMENTS: adc-harness-blockindex-algo-04
def truncate_bottom(slice_: BlockSlice, max_chars: int = 2000) -> BlockSlice:
    """Return a new ``BlockSlice`` whose ``total_chars()`` is at most ``max_chars``.

    Truncation order (each step short-circuits on budget met):

    1. Drop tail entries from ``slice_.neighbors``.
    2. Drop tail entries from ``slice_.test_excerpts``.
    3. Drop tail entries from ``slice_.source_excerpts``.
    4. Within the last remaining ``SourceExcerpt`` (if any), truncate its
       ``text`` from the bottom, prepending a ``[…truncated N chars…]\n``
       marker if any text was dropped.
    5. The ``contract_excerpt`` is preserved unconditionally. If it alone
       exceeds ``max_chars``, the returned slice has empty source/test
       excerpts, empty neighbors, and the contract excerpt unchanged.
    """
    if slice_.total_chars() <= max_chars:
        return slice_
    s = slice_

    # Step 1: drop tail neighbors.
    while s.neighbors and s.total_chars() > max_chars:
        s = dataclasses.replace(s, neighbors=s.neighbors[:-1])

    # Step 2: drop tail test_excerpts.
    while s.test_excerpts and s.total_chars() > max_chars:
        s = dataclasses.replace(s, test_excerpts=s.test_excerpts[:-1])

    # Step 3: drop tail source_excerpts (but stop short of the very last
    # one — we'd rather truncate its body than drop it entirely so the
    # worker still has at least one source anchor).
    while len(s.source_excerpts) > 1 and s.total_chars() > max_chars:
        s = dataclasses.replace(s, source_excerpts=s.source_excerpts[:-1])

    # Step 4: truncate within the last remaining SourceExcerpt.
    if s.total_chars() > max_chars and s.source_excerpts:
        last = s.source_excerpts[-1]
        overage = s.total_chars() - max_chars
        new_text_len = max(0, len(last.text) - overage)
        truncated_text = _truncate_text_bottom(last.text, new_text_len)
        new_last = dataclasses.replace(last, text=truncated_text)
        s = dataclasses.replace(
            s, source_excerpts=s.source_excerpts[:-1] + (new_last,)
        )

    # Step 5: if still over budget (contract_excerpt alone is oversize),
    # drop the last source excerpt as well — preserve the contract excerpt
    # unconditionally.
    if s.total_chars() > max_chars:
        s = dataclasses.replace(s, source_excerpts=(), test_excerpts=(), neighbors=())

    return s


def _truncate_text_bottom(text: str, target_len: int) -> str:
    """Truncate ``text`` from the bottom to ``target_len`` characters.

    If any text was dropped, prepend a ``[…truncated N chars…]`` marker so the
    consumer can see content was elided. The marker counts toward the length
    budget; we shrink ``target_len`` accordingly.
    """
    if target_len >= len(text):
        return text
    if target_len <= 0:
        return ""
    dropped = len(text) - target_len
    marker = f"[…truncated {dropped} chars…]\n"
    if len(marker) >= target_len:
        # No room for the head + marker; just return a marker-only stub.
        return marker[:target_len]
    head_len = target_len - len(marker)
    return text[:head_len] + marker


__all__ = ["truncate_bottom"]


def _excerpt_total_chars(ex: SourceExcerpt) -> int:
    """Helper retained for future extension; currently equivalent to ``len(ex.text)``."""
    return len(ex.text)
