"""Tests for the LLM-backed dispatcher (Phase 8.5.7).

Validates Parity for:
- adc-harness-dispatcher-algo-01 (LLMBased Classification)
- adc-harness-dispatcher-agent-01 (Dispatcher — LLM-first)
- adc-harness-dispatcher-tool-04 (route_to_agent tool schema)

NO LLM CALLS. Every test injects a fake client returning canned tool calls.
The Haiku 4.5 client is wired in production via runtime_wiring.py but is
exercised live only in Phase 8.5.8.
"""
from __future__ import annotations

from collections import deque
from typing import Any

import pytest

from src.adc_harness.dispatcher.discovery import ContractListing
from src.adc_harness.dispatcher.intents import (
    NewContract,
    Query,
    RefactorIntoExisting,
    RefineContract,
    RoutineCommand,
)
from src.adc_harness.dispatcher.llm_classifier import (
    DISPATCHER_SYSTEM_PROMPT,
    LLMDispatcher,
    ROUTE_TO_AGENT_SCHEMA,
    build_haiku_dispatcher_system_block,
)
from src.adc_harness.worker import LLMResponse, ToolCall


# -----------------------------------------------------------------------------
# Fake client — mirrors tests/e2e/_scripted_client.ScriptedClient but kept
# local here so this test file stays self-contained.
# -----------------------------------------------------------------------------


class _ScriptedClient:
    """Plays back a queue of pre-built ``LLMResponse`` objects."""

    def __init__(self, responses: list[LLMResponse]) -> None:
        self._responses: deque[LLMResponse] = deque(responses)
        self.calls: list[tuple[list[Any], list[dict[str, Any]]]] = []

    def generate(
        self, context: list[Any], tools: list[dict[str, Any]]
    ) -> LLMResponse:
        self.calls.append((list(context), list(tools)))
        if not self._responses:
            return LLMResponse()
        return self._responses.popleft()


class _RaisingClient:
    """Always raises on generate — used to exercise the network-fail fallback."""

    def __init__(self, exc: Exception | None = None) -> None:
        self._exc = exc or RuntimeError("synthetic network failure")
        self.call_count = 0

    def generate(self, context, tools):
        self.call_count += 1
        raise self._exc


def _route_call(name: str = "route_to_agent", **args: Any) -> ToolCall:
    return ToolCall(name=name, arguments=dict(args), tool_use_id="toolu_test")


def _route_response(name: str = "route_to_agent", **args: Any) -> LLMResponse:
    return LLMResponse(
        tool_calls=(_route_call(name=name, **args),),
        summary="",
        usage=None,
    )


# -----------------------------------------------------------------------------
# Variant: each shape routes correctly
# -----------------------------------------------------------------------------


def test_routes_query_when_target_is_analyst() -> None:
    client = _ScriptedClient([
        _route_response(
            target="analyst",
            prompt="audit foo",
            read_paths=["src/foo.py"],
            rationale="user asked to audit",
        )
    ])
    dispatcher = LLMDispatcher(client, log_warnings=False)
    intent = dispatcher.classify("audit foo")
    assert isinstance(intent, Query)
    assert intent.read_paths == ("src/foo.py",)
    assert intent.rationale == "user asked to audit"


def test_routes_routine_command_when_mode_routine() -> None:
    client = _ScriptedClient([
        _route_response(
            target="harness_manager",
            mode="routine",
            prompt="run the payment processor",
            target_contract_id="adc-payment-001",
            rationale="explicit reference to existing contract",
        )
    ])
    dispatcher = LLMDispatcher(client, log_warnings=False)
    intent = dispatcher.classify("run the payment processor")
    assert isinstance(intent, RoutineCommand)
    assert intent.target_contract_id == "adc-payment-001"


def test_routes_new_contract_when_mode_novel() -> None:
    client = _ScriptedClient([
        _route_response(
            target="harness_manager",
            mode="novel",
            prompt="design a circuit breaker",
            working_directory="/proj",
            rationale="genuine new architectural work",
        )
    ])
    dispatcher = LLMDispatcher(client, log_warnings=False)
    intent = dispatcher.classify("design a circuit breaker")
    assert isinstance(intent, NewContract)
    assert intent.working_directory == "/proj"


def test_routes_refine_contract_when_mode_refine() -> None:
    """The Phase 8.5.7 split: RefineContract (cheap-tier) is distinct from NewContract."""
    client = _ScriptedClient([
        _route_response(
            target="harness_manager",
            mode="refine",
            prompt="add 3DS support to adc-payment-001",
            target_contract_id="adc-payment-001",
            rationale="iterative refinement of existing contract",
        )
    ])
    dispatcher = LLMDispatcher(client, log_warnings=False)
    intent = dispatcher.classify("add 3DS support to adc-payment-001")
    assert isinstance(intent, RefineContract)
    assert intent.target_contract_id == "adc-payment-001"
    assert "iterative" in intent.rationale


def test_routes_refactor_into_existing_when_mode_refactor() -> None:
    """The Phase 8.5.7 split: RefactorIntoExisting is distinct from NewContract."""
    client = _ScriptedClient([
        _route_response(
            target="harness_manager",
            mode="refactor",
            prompt="consolidate duplicate validation in src/adc_harness/manager/",
            target_modules=["src/adc_harness/manager/contract_schema.py", "src/adc_harness/manager/mutator.py"],
            rationale="refactor across two modules",
        )
    ])
    dispatcher = LLMDispatcher(client, log_warnings=False)
    intent = dispatcher.classify("consolidate duplicate validation in src/adc_harness/manager/")
    assert isinstance(intent, RefactorIntoExisting)
    assert intent.target_modules == (
        "src/adc_harness/manager/contract_schema.py",
        "src/adc_harness/manager/mutator.py",
    )


# -----------------------------------------------------------------------------
# Schema enforcement: per-variant required fields
# -----------------------------------------------------------------------------


def test_refine_without_target_contract_id_falls_back() -> None:
    client = _ScriptedClient([
        _route_response(
            target="harness_manager",
            mode="refine",
            prompt="extend the user model",
            # MISSING target_contract_id
            rationale="should fail schema check",
        )
    ])
    dispatcher = LLMDispatcher(client, log_warnings=False)
    intent = dispatcher.classify("extend the user model")
    # Falls back to rule-based — which sees no novel/query/routine match and
    # returns a default Query (or NewContract if "extend" matches a keyword).
    # Either way the LLM-routed RefineContract is NOT what was returned.
    assert not isinstance(intent, RefineContract)
    assert dispatcher.fallback_events
    assert "schema violation" in dispatcher.fallback_events[-1]


def test_refactor_without_target_modules_falls_back() -> None:
    client = _ScriptedClient([
        _route_response(
            target="harness_manager",
            mode="refactor",
            prompt="refactor the auth module",
            target_modules=[],  # EMPTY
            rationale="should fail schema check",
        )
    ])
    dispatcher = LLMDispatcher(client, log_warnings=False)
    intent = dispatcher.classify("refactor the auth module")
    assert not isinstance(intent, RefactorIntoExisting)
    assert dispatcher.fallback_events
    assert "schema violation" in dispatcher.fallback_events[-1]


def test_routine_without_target_contract_id_falls_back() -> None:
    client = _ScriptedClient([
        _route_response(
            target="harness_manager",
            mode="routine",
            prompt="run something",
            # MISSING target_contract_id
            rationale="should fail schema check",
        )
    ])
    dispatcher = LLMDispatcher(client, log_warnings=False)
    intent = dispatcher.classify("run something")
    assert not isinstance(intent, RoutineCommand)
    assert dispatcher.fallback_events


def test_unknown_target_falls_back() -> None:
    client = _ScriptedClient([
        _route_response(
            target="not_a_real_agent",
            prompt="hello",
            rationale="should fail target check",
        )
    ])
    dispatcher = LLMDispatcher(client, log_warnings=False)
    dispatcher.classify("hello")
    assert dispatcher.fallback_events
    assert "schema violation" in dispatcher.fallback_events[-1] or "unknown target" in dispatcher.fallback_events[-1]


def test_unknown_mode_falls_back() -> None:
    client = _ScriptedClient([
        _route_response(
            target="harness_manager",
            mode="bogus_mode",
            prompt="hello",
            rationale="should fail mode check",
        )
    ])
    dispatcher = LLMDispatcher(client, log_warnings=False)
    dispatcher.classify("hello")
    assert dispatcher.fallback_events


# -----------------------------------------------------------------------------
# Fallback triggers
# -----------------------------------------------------------------------------


def test_network_exception_triggers_fallback() -> None:
    client = _RaisingClient(RuntimeError("connection refused"))
    dispatcher = LLMDispatcher(client, log_warnings=False)
    intent = dispatcher.classify("audit the auth module")
    # Falls back to rule-based; "audit" is a Query keyword.
    assert isinstance(intent, Query)
    assert dispatcher.fallback_events
    assert "llm error" in dispatcher.fallback_events[-1]
    assert "connection refused" in dispatcher.fallback_events[-1]


def test_no_tool_calls_triggers_fallback() -> None:
    client = _ScriptedClient([LLMResponse(tool_calls=(), summary="I refuse to classify.")])
    dispatcher = LLMDispatcher(client, log_warnings=False)
    intent = dispatcher.classify("audit the auth module")
    assert isinstance(intent, Query)  # rule-based path
    assert "no tool calls" in dispatcher.fallback_events[-1]


def test_wrong_tool_name_triggers_fallback() -> None:
    client = _ScriptedClient([
        _route_response(name="not_route_to_agent", target="analyst", prompt="x", rationale="y")
    ])
    dispatcher = LLMDispatcher(client, log_warnings=False)
    dispatcher.classify("audit the foo")
    assert "wrong tool" in dispatcher.fallback_events[-1]


def test_empty_prompt_uses_fallback_directly() -> None:
    """Empty prompt short-circuits to fallback — no LLM call."""
    client = _ScriptedClient([])
    dispatcher = LLMDispatcher(client, log_warnings=False)
    intent = dispatcher.classify("")
    assert isinstance(intent, Query)
    # The client was NOT called.
    assert client.calls == []


def test_fallback_works_with_no_api_key_path() -> None:
    """A dispatcher with a raising client always succeeds via fallback.

    This is the CI / offline path — the rule-based classifier is the
    fail-closed safety net. It always returns a RoutedIntent.
    """
    client = _RaisingClient()
    dispatcher = LLMDispatcher(client, log_warnings=False)
    for prompt in [
        "audit the foo",
        "build a new feature",
        "the thing",
    ]:
        intent = dispatcher.classify(prompt)
        assert intent is not None  # always succeeds


# -----------------------------------------------------------------------------
# Tool schema sanity
# -----------------------------------------------------------------------------


def test_route_to_agent_schema_has_required_shape() -> None:
    """The tool schema is the contract surface; tests pin down the shape."""
    assert ROUTE_TO_AGENT_SCHEMA["name"] == "route_to_agent"
    assert "input_schema" in ROUTE_TO_AGENT_SCHEMA
    schema = ROUTE_TO_AGENT_SCHEMA["input_schema"]
    assert schema["type"] == "object"
    assert schema["additionalProperties"] is False
    # Top-level required: target, prompt, rationale.
    assert set(schema["required"]) == {"target", "prompt", "rationale"}
    # All five conditional fields documented.
    props = schema["properties"]
    for name in (
        "target",
        "mode",
        "prompt",
        "target_contract_id",
        "working_directory",
        "target_modules",
        "read_paths",
        "rationale",
    ):
        assert name in props, f"schema missing field {name!r}"
    # Modes enumerated for the four manager variants.
    assert set(props["mode"]["enum"]) == {"routine", "novel", "refine", "refactor"}
    # Targets enumerated.
    assert set(props["target"]["enum"]) == {"analyst", "harness_manager"}


def test_system_prompt_describes_all_five_variants() -> None:
    """Defensive check: the prompt names every variant + every distinguishing case."""
    p = DISPATCHER_SYSTEM_PROMPT
    for needle in (
        "Query",
        "RoutineCommand",
        "NewContract",
        "RefineContract",
        "RefactorIntoExisting",
    ):
        assert needle in p, f"system prompt missing {needle!r}"
    # The cheap-tier vs planner-tier distinction must be in the prompt so the
    # model picks RefineContract over NewContract on iterations.
    assert "CHEAPER" in p or "iterat" in p.lower()


def test_haiku_dispatcher_system_block_attaches_cache_control() -> None:
    """Production system block carries cache_control for prefix caching."""
    block = build_haiku_dispatcher_system_block()
    assert block["type"] == "text"
    assert block["text"] == DISPATCHER_SYSTEM_PROMPT
    assert block["cache_control"] == {"type": "ephemeral"}


# -----------------------------------------------------------------------------
# Determinism + ordering
# -----------------------------------------------------------------------------


def test_classify_calls_client_once_per_call() -> None:
    """One classify → exactly one generate call (no retries on success)."""
    client = _ScriptedClient([
        _route_response(target="analyst", prompt="x", rationale="y", read_paths=[])
    ])
    dispatcher = LLMDispatcher(client, log_warnings=False)
    dispatcher.classify("x")
    assert len(client.calls) == 1


def test_fallback_events_ring_buffer_caps_at_100() -> None:
    """Fallback events list is bounded — won't grow unboundedly under repeated failures."""
    client = _RaisingClient()
    dispatcher = LLMDispatcher(client, log_warnings=False)
    for i in range(150):
        dispatcher.classify(f"prompt {i}")
    assert len(dispatcher.fallback_events) == 100


# -----------------------------------------------------------------------------
# Integration with available_contracts (LLM doesn't see the listing in our
# minimal prompt design, but the fallback uses it).
# -----------------------------------------------------------------------------


def test_fallback_uses_available_contracts_for_routine_resolution() -> None:
    """When LLM fails, rule-based classifier still resolves explicit contract refs."""
    listing = ContractListing(
        contract_id="adc-payment-processor-001",
        title="Payment Processor",
        path="/tmp/c.md",
        status="proposed",
    )
    client = _RaisingClient()
    dispatcher = LLMDispatcher(client, log_warnings=False)
    intent = dispatcher.classify(
        "execute adc-payment-processor-001 please",
        (listing,),
    )
    assert isinstance(intent, RoutineCommand)
    assert intent.target_contract_id == "adc-payment-processor-001"
