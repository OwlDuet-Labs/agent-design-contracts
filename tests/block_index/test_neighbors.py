"""Unit tests for ``expand_neighbors``.

Covers:
- A shared source path creates a neighbor edge.
- A shared test path creates a neighbor edge.
- Neighborhood is symmetric.
- Neighborhood is not reflexive.
- Cycles are broken by the visited set.
- ``depth=1`` excludes neighbors-of-neighbors.
"""
from __future__ import annotations

import pathlib

from src.adc_harness.block_index.models import BlockRecord
from src.adc_harness.block_index.neighbors import expand_neighbors


def _record(
    block_id: str,
    sources: tuple[pathlib.Path, ...] = (),
    tests: tuple[pathlib.Path, ...] = (),
) -> BlockRecord:
    return BlockRecord(
        block_id=block_id, parity_sources=sources, parity_tests=tests
    )


def test_shared_source_creates_neighbor_edge() -> None:
    p = pathlib.Path("src/x.py")
    a = _record("a", sources=(p,))
    b = _record("b", sources=(p,))
    n = expand_neighbors(a, (a, b), depth=1)
    assert "b" in n


def test_shared_test_creates_neighbor_edge() -> None:
    p = pathlib.Path("tests/test_x.py")
    a = _record("a", tests=(p,))
    b = _record("b", tests=(p,))
    n = expand_neighbors(a, (a, b), depth=1)
    assert "b" in n


def test_neighborhood_is_symmetric() -> None:
    p = pathlib.Path("src/x.py")
    a = _record("a", sources=(p,))
    b = _record("b", sources=(p,))
    assert "b" in expand_neighbors(a, (a, b), depth=1)
    assert "a" in expand_neighbors(b, (a, b), depth=1)


def test_neighborhood_is_not_reflexive() -> None:
    p = pathlib.Path("src/x.py")
    a = _record("a", sources=(p,))
    n = expand_neighbors(a, (a,), depth=1)
    assert "a" not in n


def test_cycles_broken_by_visited_set() -> None:
    """A → B → A cycle must terminate; ``visited`` prevents infinite recursion."""
    p1 = pathlib.Path("src/p1.py")
    p2 = pathlib.Path("src/p2.py")
    a = _record("a", sources=(p1,))
    b = _record("b", sources=(p1, p2))
    c = _record("c", sources=(p2,))
    n = expand_neighbors(a, (a, b, c), depth=2)
    # 'a' must not appear in its own neighbor list even at depth=2.
    assert "a" not in n
    # And the result is finite — no recursion explosion.
    assert len(n) <= 3


def test_depth_one_excludes_neighbors_of_neighbors() -> None:
    p1 = pathlib.Path("src/p1.py")
    p2 = pathlib.Path("src/p2.py")
    a = _record("a", sources=(p1,))
    b = _record("b", sources=(p1, p2))
    c = _record("c", sources=(p2,))
    # depth=1: a should see b (shared p1) but not c (only via b).
    n = expand_neighbors(a, (a, b, c), depth=1)
    assert "b" in n
    assert "c" not in n


def test_depth_two_includes_neighbors_of_neighbors() -> None:
    p1 = pathlib.Path("src/p1.py")
    p2 = pathlib.Path("src/p2.py")
    a = _record("a", sources=(p1,))
    b = _record("b", sources=(p1, p2))
    c = _record("c", sources=(p2,))
    n = expand_neighbors(a, (a, b, c), depth=2)
    assert "b" in n
    assert "c" in n


def test_depth_zero_returns_empty() -> None:
    p = pathlib.Path("src/x.py")
    a = _record("a", sources=(p,))
    b = _record("b", sources=(p,))
    n = expand_neighbors(a, (a, b), depth=0)
    assert n == ()
