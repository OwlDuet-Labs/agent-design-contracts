"""Tests for src/adc_harness/router.py — Phase 1 router.

Validates Parity for:
- adc-harness-core-tool-01 (DynamicModelRouter)
"""
from __future__ import annotations

import pytest

from src.adc_harness.router import VALID_COMPLEXITIES, DynamicModelRouter


class _FakeClient:
    def __init__(self, name: str) -> None:
        self.name = name


# adc-harness-core-tool-01
def test_route_returns_correct_client() -> None:
    planning = _FakeClient("opus")
    complex_ = _FakeClient("sonnet")
    routine = _FakeClient("haiku")
    router = DynamicModelRouter(
        {"planning": planning, "complex_logic": complex_, "routine_coding": routine}
    )
    assert router.route("planning") is planning
    assert router.route("complex_logic") is complex_
    assert router.route("routine_coding") is routine


def test_unknown_complexity_raises() -> None:
    router = DynamicModelRouter({"planning": _FakeClient("opus")})
    with pytest.raises(ValueError, match="unknown complexity"):
        router.route("nonexistent")


def test_known_complexities_property() -> None:
    router = DynamicModelRouter({"complex_logic": _FakeClient("a"), "planning": _FakeClient("b")})
    # Returned tuple is sorted, immutable.
    assert router.known_complexities == ("complex_logic", "planning")


def test_router_does_not_share_state_with_caller() -> None:
    """Defensive copy: mutating the input mapping after construction is a no-op."""
    src_map = {"planning": _FakeClient("a")}
    router = DynamicModelRouter(src_map)
    src_map["planning"] = _FakeClient("hijacked")
    assert router.route("planning").name == "a"


def test_valid_complexities_constant_includes_all_three_tiers() -> None:
    assert set(VALID_COMPLEXITIES) == {"planning", "complex_logic", "routine_coding"}
