"""Tests for the RoutedIntent Coproduct.

Validates Parity for:
- adc-harness-dispatcher-dm-01 (RoutedIntent / Query / RoutineCommand / NovelCommand)
"""
from __future__ import annotations

import pathlib

import pytest

from src.adc_harness._test_utils.match_check import check_match_exhaustiveness
from src.adc_harness.dispatcher.intents import (
    NovelCommand,
    Query,
    ROUTED_INTENT_VARIANTS,
    RoutedIntent,
    RoutineCommand,
)


# adc-harness-dispatcher-dm-01: variants are frozen dataclasses
def test_all_variants_are_frozen_dataclasses() -> None:
    """``Query``, ``RoutineCommand``, and ``NovelCommand`` are all frozen + slotted."""
    for cls in (Query, RoutineCommand, NovelCommand):
        instance = cls()
        # Frozen — direct attribute assignment raises.
        with pytest.raises((AttributeError, TypeError)):
            instance.prompt = "mutated"  # type: ignore[misc]


def test_query_defaults_eliminate_optional() -> None:
    q = Query()
    assert q.prompt == ""
    assert q.read_paths == ()
    assert q.rationale == ""


def test_routine_command_defaults_eliminate_optional() -> None:
    rc = RoutineCommand()
    assert rc.prompt == ""
    assert rc.target_contract_id == ""
    assert rc.rationale == ""


def test_novel_command_defaults_eliminate_optional() -> None:
    nc = NovelCommand()
    assert nc.prompt == ""
    assert nc.working_directory == ""
    assert nc.rationale == ""


def test_variants_are_hashable() -> None:
    """Frozen + slotted dataclasses with hashable fields are hashable."""
    s = {
        Query(prompt="a"),
        RoutineCommand(prompt="b", target_contract_id="adc-x-001"),
        NovelCommand(prompt="c", working_directory="/tmp"),
    }
    assert len(s) == 3


def test_routed_intent_variants_tuple_listed() -> None:
    """The export ``ROUTED_INTENT_VARIANTS`` matches the three variant names."""
    assert ROUTED_INTENT_VARIANTS == ("Query", "RoutineCommand", "NovelCommand")


# adc-harness-dispatcher-dm-01 — match-exhaustiveness over RoutedIntent
def test_match_exhaustiveness() -> None:
    """Every match over ``RoutedIntent`` in dispatcher modules is exhaustive."""
    for module in (
        pathlib.Path("src/adc_harness/dispatcher/handoff.py"),
        pathlib.Path("src/adc_harness/dispatcher/classify.py"),
        pathlib.Path("src/adc_harness/dispatcher/dispatcher.py"),
    ):
        violations = check_match_exhaustiveness(module, sum_type="RoutedIntent")
        assert violations == [], f"violations in {module}: {violations}"
