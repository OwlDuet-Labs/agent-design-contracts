"""Tests for the Dispatcher agent.

Validates Parity for:
- adc-harness-dispatcher-agent-01 (Dispatcher)
- adc-harness-dispatcher-cons-02  (Dispatcher Stateless)
- adc-harness-dispatcher-test-06  (Dispatcher Has Only One Tool)

The Dispatcher is stateless and exposes exactly one tool (``handoff_to_agent``).
Tests use a fake adapter handler registered via ``register_adapter_handoff``
to capture the dispatcher's terminal action.
"""
from __future__ import annotations

import pathlib

import pytest

from src.adc_harness._test_utils.match_check import check_match_exhaustiveness
from src.adc_harness.dispatcher import (
    DispatcherSession,
    DispatcherToolRegistrationError,
    classify_intent,
    construct_dispatcher_session,
    dispatch,
    register_adapter_handoff,
)
from src.adc_harness.dispatcher.discovery import ContractListing
from src.adc_harness.dispatcher.intents import NovelCommand, Query, RoutineCommand


@pytest.fixture
def captured_handoffs():
    """Register a capturing adapter and return the list it appends to.

    The fixture clears the registration on teardown so tests cannot leak
    handlers into one another.
    """
    captured: list[tuple[str, dict]] = []

    def _capture(target: str, instructions: dict) -> None:
        captured.append((target, dict(instructions)))

    register_adapter_handoff(_capture)
    yield captured
    register_adapter_handoff(None)


def _payment_listing() -> ContractListing:
    return ContractListing(
        contract_id="adc-payment-processor-001",
        title="Payment Processor",
        path="/tmp/contracts/adc-payment-processor-001.md",
        status="proposed",
    )


# adc-harness-dispatcher-agent-01: Dispatcher routes Query → analyst
def test_dispatcher_routes_query_intent(captured_handoffs) -> None:
    record = dispatch("audit the auth module", ())
    assert record.intent_variant == "Query"
    assert record.target == "analyst"
    assert len(captured_handoffs) == 1
    target, instructions = captured_handoffs[0]
    assert target == "analyst"
    assert instructions["prompt"] == "audit the auth module"


# adc-harness-dispatcher-agent-01: Dispatcher routes Routine → harness_manager (routine)
def test_dispatcher_routes_routine_command_intent(captured_handoffs) -> None:
    listing = _payment_listing()
    record = dispatch("run adc-payment-processor-001", (listing,))
    assert record.intent_variant == "RoutineCommand"
    assert record.target == "harness_manager"
    target, instructions = captured_handoffs[0]
    assert target == "harness_manager"
    assert instructions["mode"] == "routine"
    assert instructions["target_contract_id"] == "adc-payment-processor-001"


# adc-harness-dispatcher-agent-01: Dispatcher routes Novel → harness_manager (novel)
def test_dispatcher_routes_novel_command_intent(captured_handoffs, tmp_path) -> None:
    """Phase 8.5.7: NovelCommand → NewContract; mode label remains 'novel'."""
    record = dispatch(
        "build a new Stripe webhook feature",
        (),
        working_directory=str(tmp_path),
    )
    # NewContract is the canonical name; NovelCommand is the deprecated alias.
    assert record.intent_variant == "NewContract"
    assert record.target == "harness_manager"
    target, instructions = captured_handoffs[0]
    assert target == "harness_manager"
    assert instructions["mode"] == "novel"
    assert instructions["working_directory"] == str(tmp_path)


# adc-harness-dispatcher-test-04: Ambiguous prompt → Analyst
def test_dispatcher_defaults_ambiguous_to_analyst(captured_handoffs) -> None:
    record = dispatch("the thing in the file we discussed", ())
    assert record.intent_variant == "Query"
    assert record.target == "analyst"
    target, instructions = captured_handoffs[0]
    assert target == "analyst"
    assert "ambiguous" in instructions["rationale"]


# adc-harness-dispatcher-test-06: Dispatcher has exactly one tool
def test_dispatcher_has_only_handoff_tool() -> None:
    session = construct_dispatcher_session()
    assert session.tools == ("handoff_to_agent",)
    assert len(session.tools) == 1


def test_dispatcher_session_exposes_only_handoff_tool() -> None:
    """Alias used by the contract Parity row."""
    session = DispatcherSession()
    assert session.tools == ("handoff_to_agent",)


def test_dispatcher_refuses_extra_tools() -> None:
    session = construct_dispatcher_session()
    with pytest.raises(DispatcherToolRegistrationError):
        session.register_tool("read_file")
    with pytest.raises(DispatcherToolRegistrationError):
        session.register_tool("invoke_adc_compiler")


# adc-harness-dispatcher-cons-02: Stateless — fresh session per call
def test_dispatcher_session_constructed_per_call() -> None:
    """Each ``construct_dispatcher_session`` returns a fresh object.

    The factory MUST NOT return a cached singleton: state accumulation across
    invocations creates classification drift.
    """
    a = construct_dispatcher_session()
    b = construct_dispatcher_session()
    assert a is not b
    assert a.tools == b.tools


def test_dispatcher_does_not_remember_prior_dispatches(captured_handoffs) -> None:
    """A novel-command dispatch followed by an audit returns a Query — no bias."""
    dispatch("build a new auth module", ())
    dispatch("audit the auth module", ())
    assert captured_handoffs[0][0] == "harness_manager"  # first: novel
    assert captured_handoffs[1][0] == "analyst"          # second: query, no novel bias


# adc-harness-dispatcher-test-01: Audit prompt routes to Analyst
def test_audit_routes_to_analyst(captured_handoffs) -> None:
    record = dispatch("audit auth routes for SQL injection risk", ())
    assert record.target == "analyst"
    assert captured_handoffs[0][0] == "analyst"
    # Manager target must NOT be invoked.
    targets = {target for target, _ in captured_handoffs}
    assert "harness_manager" not in targets


# adc-harness-dispatcher-test-02: Existing-contract prompt routes to routine mode
def test_existing_contract_routes_to_routine_mode(captured_handoffs) -> None:
    listing = _payment_listing()
    record = dispatch("run the existing payment-processor contract", (listing,))
    target, instructions = captured_handoffs[0]
    assert target == "harness_manager"
    assert instructions["mode"] == "routine"
    # Either resolved id from title OR blank-for-disambiguation; both shapes
    # satisfy the contract.
    assert "target_contract_id" in instructions


# adc-harness-dispatcher-test-03: New-feature prompt routes to novel mode
def test_new_feature_routes_to_novel_mode(captured_handoffs) -> None:
    record = dispatch("build a new Stripe webhook feature with idempotent retry", ())
    target, instructions = captured_handoffs[0]
    assert target == "harness_manager"
    assert instructions["mode"] == "novel"


# adc-harness-dispatcher-test-04: Ambiguous defaults to analyst
def test_ambiguous_defaults_to_analyst(captured_handoffs) -> None:
    record = dispatch("the thing in the file we discussed", ())
    assert record.target == "analyst"


# Match-exhaustiveness over RoutedIntent in handoff.build_instructions_for
def test_match_is_exhaustive() -> None:
    """``build_instructions_for`` matches all three RoutedIntent variants.

    The function uses a ``case _:`` raising arm as an explicit defensive
    guard; the checker treats raising wildcards as exhaustive.
    """
    violations = check_match_exhaustiveness(
        pathlib.Path("src/adc_harness/dispatcher/handoff.py"),
        sum_type="RoutedIntent",
    )
    assert violations == [], f"unexpected match violations: {violations}"
