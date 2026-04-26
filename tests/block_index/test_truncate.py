"""Unit tests for ``truncate_bottom``.

Covers:
- Under-budget slices pass through unchanged.
- Tail neighbors are dropped first.
- Test excerpts are dropped next.
- Source excerpts are dropped after that (down to the last one).
- The last source excerpt is body-truncated rather than dropped.
- The contract excerpt is preserved unconditionally.
- An oversized contract excerpt returns a slice with no ancillary excerpts
  (degenerate but well-formed).
"""
from __future__ import annotations

from src.adc_harness.block_index.models import (
    BlockRecord,
    BlockSlice,
    SourceExcerpt,
)
from src.adc_harness.block_index.truncate import truncate_bottom


def _excerpt(text: str) -> SourceExcerpt:
    return SourceExcerpt(text=text)


def _slice(
    contract: str = "",
    sources: tuple[SourceExcerpt, ...] = (),
    tests: tuple[SourceExcerpt, ...] = (),
    neighbors: tuple[BlockSlice, ...] = (),
) -> BlockSlice:
    return BlockSlice(
        block=BlockRecord(block_id="x"),
        contract_excerpt=contract,
        source_excerpts=sources,
        test_excerpts=tests,
        neighbors=neighbors,
    )


def test_under_budget_passthrough() -> None:
    s = _slice(contract="abc", sources=(_excerpt("def"),))
    out = truncate_bottom(s, max_chars=2000)
    assert out is s or out == s
    assert out.total_chars() == s.total_chars()


def test_drops_neighbors_first() -> None:
    big_neighbor = _slice(contract="x" * 1000)
    s = _slice(
        contract="c" * 100,
        sources=(_excerpt("s" * 100),),
        tests=(_excerpt("t" * 100),),
        neighbors=(big_neighbor,),
    )
    out = truncate_bottom(s, max_chars=400)
    assert out.neighbors == ()
    # Tail entries dropped after neighbors only if still over budget.
    assert out.total_chars() <= 400


def test_then_drops_test_excerpts() -> None:
    s = _slice(
        contract="c" * 100,
        sources=(_excerpt("s" * 100),),
        tests=(_excerpt("t" * 200),),
    )
    out = truncate_bottom(s, max_chars=300)
    assert out.test_excerpts == ()
    assert out.total_chars() <= 300


def test_then_drops_source_excerpts() -> None:
    s = _slice(
        contract="c" * 50,
        sources=(_excerpt("a" * 200), _excerpt("b" * 200), _excerpt("c" * 200)),
    )
    out = truncate_bottom(s, max_chars=300)
    assert len(out.source_excerpts) >= 1
    # The earliest excerpt (head of the tuple) is preserved over later ones.
    assert out.source_excerpts[0].text.startswith("a")
    assert out.total_chars() <= 300


def test_truncates_within_last_excerpt() -> None:
    s = _slice(
        contract="c" * 100,
        sources=(_excerpt("a" * 1000),),
    )
    out = truncate_bottom(s, max_chars=300)
    assert len(out.source_excerpts) == 1
    assert out.total_chars() <= 300
    # The truncated excerpt should mark the truncation.
    assert "truncated" in out.source_excerpts[0].text


def test_truncate_preserves_contract_excerpt() -> None:
    """The contract excerpt is the smallest semantic unit; never dropped."""
    contract = "CONTRACT EXCERPT — preserve me\n" * 5  # well under 2000 alone
    s = _slice(
        contract=contract,
        sources=tuple(_excerpt("s" * 500) for _ in range(5)),
        tests=tuple(_excerpt("t" * 500) for _ in range(5)),
    )
    pre_total = s.total_chars()
    assert pre_total > 2000
    out = truncate_bottom(s, max_chars=2000)
    assert out.total_chars() <= 2000
    assert out.contract_excerpt == contract
    # Tail entries dropped: prefix preserved.
    surviving = out.source_excerpts + out.test_excerpts
    assert len(surviving) < 10


def test_oversized_contract_excerpt_returns_solo() -> None:
    big_contract = "X" * 5000
    s = _slice(
        contract=big_contract,
        sources=(_excerpt("a" * 500),),
        tests=(_excerpt("b" * 500),),
        neighbors=(_slice(contract="n" * 500),),
    )
    out = truncate_bottom(s, max_chars=2000)
    assert out.contract_excerpt == big_contract
    assert out.source_excerpts == ()
    assert out.test_excerpts == ()
    assert out.neighbors == ()


def test_truncation_order_neighbors_then_tests_then_sources() -> None:
    """Verify the documented truncation order via incremental budgets."""
    s = _slice(
        contract="c" * 50,
        sources=(_excerpt("s" * 50),),
        tests=(_excerpt("t" * 50),),
        neighbors=(_slice(contract="n" * 50),),
    )
    # Total: 50 + 50 + 50 + 50 = 200. Budget 175 → drop the tail neighbor (50).
    out = truncate_bottom(s, max_chars=175)
    assert out.neighbors == ()
    # Test and source still present (50+50+50 = 150 ≤ 175).
    assert len(out.test_excerpts) == 1
    assert len(out.source_excerpts) == 1
