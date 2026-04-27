"""Tests for the RoutedIntent Coproduct.

Validates Parity for:
- adc-harness-dispatcher-dm-01 (RoutedIntent: 5-variant Coproduct)

Phase 8.5.7: Coproduct expanded from 3 to 5 variants. ``NovelCommand`` is
preserved as a deprecated alias of ``NewContract`` for backwards compat.
"""
from __future__ import annotations

import pathlib

import pytest

from src.adc_harness._test_utils.match_check import check_match_exhaustiveness
from src.adc_harness.dispatcher.intents import (
    NewContract,
    NovelCommand,
    Query,
    ROUTED_INTENT_VARIANTS,
    RefactorIntoExisting,
    RefineContract,
    RoutedIntent,
    RoutineCommand,
)


# adc-harness-dispatcher-dm-01: every variant is a frozen + slotted dataclass
def test_all_variants_are_frozen_dataclasses() -> None:
    """All five variants are frozen + slotted."""
    for cls in (
        Query,
        RoutineCommand,
        NewContract,
        RefineContract,
        RefactorIntoExisting,
    ):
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


def test_new_contract_defaults_eliminate_optional() -> None:
    nc = NewContract()
    assert nc.prompt == ""
    assert nc.working_directory == ""
    assert nc.rationale == ""


def test_refine_contract_defaults_eliminate_optional() -> None:
    rc = RefineContract()
    assert rc.prompt == ""
    assert rc.target_contract_id == ""
    assert rc.rationale == ""


def test_refactor_into_existing_defaults_eliminate_optional() -> None:
    ri = RefactorIntoExisting()
    assert ri.prompt == ""
    assert ri.target_modules == ()
    assert ri.rationale == ""


def test_novel_command_is_alias_of_new_contract() -> None:
    """``NovelCommand`` is a deprecated alias of ``NewContract`` (same class).

    External callers and pre-Phase-8.5.7 internal code import ``NovelCommand``;
    the alias guarantees those imports keep resolving and the runtime type is
    identical (so ``isinstance`` and pattern-match arms continue to work).
    """
    assert NovelCommand is NewContract
    instance = NovelCommand(prompt="foo", working_directory="/tmp")
    assert isinstance(instance, NewContract)
    assert isinstance(instance, NovelCommand)


def test_variants_are_hashable() -> None:
    """Frozen + slotted dataclasses with hashable fields are hashable."""
    s = {
        Query(prompt="a"),
        RoutineCommand(prompt="b", target_contract_id="adc-x-001"),
        NewContract(prompt="c", working_directory="/tmp"),
        RefineContract(prompt="d", target_contract_id="adc-y-001"),
        RefactorIntoExisting(prompt="e", target_modules=("src/foo.py",)),
    }
    assert len(s) == 5


def test_routed_intent_variants_tuple_listed() -> None:
    """The export ``ROUTED_INTENT_VARIANTS`` matches the five variant names."""
    assert ROUTED_INTENT_VARIANTS == (
        "Query",
        "RoutineCommand",
        "NewContract",
        "RefineContract",
        "RefactorIntoExisting",
    )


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
