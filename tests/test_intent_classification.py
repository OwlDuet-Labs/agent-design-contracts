"""Tests for the IntentClassification algorithm.

Validates Parity for:
- adc-harness-dispatcher-algo-01 (IntentClassification)
- adc-harness-dispatcher-test-01 (Audit Prompt Routes to Analyst)
- adc-harness-dispatcher-test-02 (Existing-Contract Prompt Routes to Routine)
- adc-harness-dispatcher-test-03 (New-Feature Prompt Routes to Novel)
- adc-harness-dispatcher-test-04 (Ambiguous Prompt Defaults to Analyst)

The classifier is a pure deterministic function. Tests assert variant
identity + rationale substring + payload field correctness.
"""
from __future__ import annotations

import pathlib

import pytest

from src.adc_harness.dispatcher.classify import classify_intent
from src.adc_harness.dispatcher.discovery import ContractListing
from src.adc_harness.dispatcher.intents import (
    NovelCommand,
    Query,
    RoutedIntent,
    RoutineCommand,
)


def _payment_listing() -> ContractListing:
    return ContractListing(
        contract_id="adc-payment-processor-001",
        title="Payment Processor",
        path="/tmp/contracts/adc-payment-processor-001.md",
        status="proposed",
    )


# adc-harness-dispatcher-test-01 — audit → Analyst
def test_audit_keyword_routes_to_query() -> None:
    """A read-only audit prompt produces a ``Query`` variant."""
    intent = classify_intent("audit auth routes for SQL injection risk", ())
    assert isinstance(intent, Query)
    assert "matched query keyword" in intent.rationale
    assert intent.prompt == "audit auth routes for SQL injection risk"


def test_review_keyword_routes_to_query() -> None:
    intent = classify_intent("review the manager loop for off-by-one", ())
    assert isinstance(intent, Query)


def test_explain_keyword_routes_to_query() -> None:
    intent = classify_intent("explain how the bridge maps exit codes", ())
    assert isinstance(intent, Query)


# adc-harness-dispatcher-test-02 — run-existing → Routine
def test_explicit_contract_id_routes_to_routine() -> None:
    """A prompt mentioning a contract_id resolves to RoutineCommand with that id."""
    listing = _payment_listing()
    intent = classify_intent(
        "run the existing adc-payment-processor-001 contract",
        (listing,),
    )
    assert isinstance(intent, RoutineCommand)
    assert intent.target_contract_id == "adc-payment-processor-001"
    assert "matched existing contract" in intent.rationale


def test_explicit_contract_title_routes_to_routine() -> None:
    """A prompt referring to the title (case-insensitive) also routes to Routine."""
    listing = _payment_listing()
    intent = classify_intent("execute the payment processor for me", (listing,))
    assert isinstance(intent, RoutineCommand)
    assert intent.target_contract_id == "adc-payment-processor-001"


def test_routine_keyword_without_contract_id_routes_to_routine_disambiguate() -> None:
    """``run`` keyword with at least one available contract → routine, empty contract id."""
    listing = _payment_listing()
    intent = classify_intent("run the contract for me, please", (listing,))
    assert isinstance(intent, RoutineCommand)
    # Either resolved to the listing OR left blank for disambiguation; both are
    # the contract's accepted shapes.
    assert intent.target_contract_id in {"adc-payment-processor-001", ""}


def test_routine_keyword_with_no_contracts_falls_through() -> None:
    """When no contracts are available, ``run`` alone should NOT classify as routine.

    The decision tree explicitly gates the routine-keyword branch on
    ``len(available_contracts) > 0``.
    """
    intent = classify_intent("run it", ())
    # Falls through to defaults; either ambiguous-Query or novel-keyword path.
    # ``run`` is not a query keyword and not a novel keyword on its own.
    assert isinstance(intent, Query)


# adc-harness-dispatcher-test-03 — build-new → Novel
def test_novel_keyword_routes_to_novel() -> None:
    """A ``build a new ...`` prompt produces a NovelCommand."""
    intent = classify_intent(
        "build a new Stripe webhook feature with idempotent retry", ()
    )
    assert isinstance(intent, NovelCommand)
    assert "matched novel keyword" in intent.rationale


def test_design_keyword_routes_to_novel() -> None:
    intent = classify_intent("design a circuit breaker module", ())
    assert isinstance(intent, NovelCommand)


def test_novel_uses_provided_working_directory() -> None:
    intent = classify_intent(
        "design a new payment service",
        (),
        working_directory="/work/proj",
    )
    assert isinstance(intent, NovelCommand)
    assert intent.working_directory == "/work/proj"


def test_novel_falls_back_to_cwd_when_working_directory_blank(tmp_path) -> None:
    """When ``working_directory`` is unset, NovelCommand fills it from os.getcwd()."""
    import os

    saved = os.getcwd()
    os.chdir(tmp_path)
    try:
        intent = classify_intent("design a new payment service", ())
        assert isinstance(intent, NovelCommand)
        assert intent.working_directory == str(tmp_path)
    finally:
        os.chdir(saved)


# adc-harness-dispatcher-test-04 — ambiguous → Analyst
def test_ambiguous_prompt_defaults_to_query() -> None:
    """A prompt matching no keyword set falls through to the read-only default."""
    intent = classify_intent("the thing in the file we discussed", ())
    assert isinstance(intent, Query)
    assert "ambiguous" in intent.rationale


def test_empty_prompt_returns_query() -> None:
    intent = classify_intent("", ())
    assert isinstance(intent, Query)
    assert intent.prompt == ""
    assert "empty" in intent.rationale.lower()


# --- Priority-overlap edge cases ---


def test_query_priority_over_novel_on_overlap() -> None:
    """Query+Novel overlap → Query wins (read-only is always safe)."""
    intent = classify_intent(
        "explain why we should add a new payment feature", ()
    )
    assert isinstance(intent, Query)


def test_novel_priority_over_routine_on_overlap() -> None:
    """Routine+Novel overlap (no explicit contract id) → Novel wins.

    Drafting a new contract is reversible; running the wrong existing contract
    may not be.
    """
    intent = classify_intent("execute the new payment scheduler from scratch", ())
    assert isinstance(intent, NovelCommand)


# --- Determinism / purity ---


def test_classify_is_pure() -> None:
    """Calling classify twice with the same input returns the same variant + rationale."""
    listing = _payment_listing()
    a = classify_intent("audit the foo module", (listing,))
    b = classify_intent("audit the foo module", (listing,))
    assert type(a) is type(b)
    assert a.rationale == b.rationale


def test_classify_does_no_io(tmp_path, monkeypatch) -> None:
    """classify_intent does not read the filesystem.

    We monkeypatch ``open`` to raise; if classify_intent attempts file I/O
    the test fails immediately.
    """
    real_open = open

    def _refusing_open(*_args, **_kwargs):
        raise AssertionError("classify_intent must not perform file I/O")

    monkeypatch.setattr("builtins.open", _refusing_open)
    try:
        intent = classify_intent("explain the code", ())
        assert isinstance(intent, Query)
    finally:
        monkeypatch.setattr("builtins.open", real_open)
