"""CQRS Dispatcher package.

Implements the runtime-agnostic pieces of ``adc-harness-dispatcher-005.md``:

- ``intents``        — RoutedIntent Coproduct (Query | RoutineCommand | NewContract | RefineContract | RefactorIntoExisting)
- ``classify``       — Pattern-first intent classifier
- ``handoff``        — Synchronous control-transfer primitive
- ``discovery``      — list_adc_contracts utility
- ``analyst``        — Read-only Analyst registration + tool envelope
- ``readonly_bash``  — Allowlist constants for run_bash_readonly
- ``bash_validator`` — Compositional shell validator
- ``dispatcher``     — Stateless dispatch helper

Concrete runtime adapters (claude_code / openclaw / hermes) live in
``src/adc_harness/adapters/`` per ``[Implementation: Runtime Adapters]``.
"""
from .analyst import (
    ANALYST_READONLY_TOOLSET,
    AnalystSession,
    AnalystToolRegistrationError,
    MUTATION_TOOLS,
    ReadOnlyBashRejection,
    register_analyst,
)
from .bash_validator import ValidationOutcome, validate_readonly_bash
from .classify import classify_intent
from .discovery import ContractListing, list_adc_contracts
from .dispatcher import DispatchRecord, dispatch
from .handoff import (
    HandoffInstructionsError,
    HandoffTargetError,
    build_instructions_for,
    handoff_to_agent,
    register_adapter_handoff,
)
from .intents import (
    NewContract,
    NovelCommand,  # deprecated alias for NewContract — kept for back-compat
    Query,
    RefactorIntoExisting,
    RefineContract,
    RoutedIntent,
    RoutineCommand,
)
from .llm_classifier import (
    DISPATCHER_SYSTEM_PROMPT,
    LLMDispatcher,
    ROUTE_TO_AGENT_SCHEMA,
    build_haiku_dispatcher_system_block,
)
from .readonly_bash import DEFAULT_ALLOWLIST, DEFAULT_ENV_VAR_ALLOWLIST


def construct_dispatcher_session() -> "DispatcherSession":
    """Per-call factory returning a fresh stateless session.

    Mirrors ``[Constraint: Dispatcher Stateless] <adc-harness-dispatcher-cons-02>``:
    each user prompt gets a fresh session — no shared memory across dispatches.
    """
    return DispatcherSession()


class DispatcherSession:
    """Stateless dispatcher session.

    Holds a frozen single-tool whitelist (``handoff_to_agent``); attempts to
    register additional tools raise ``DispatcherToolRegistrationError``.
    """

    DISPATCHER_TOOLSET: tuple[str, ...] = ("handoff_to_agent",)

    def __init__(self) -> None:
        self._tools: tuple[str, ...] = self.DISPATCHER_TOOLSET

    @property
    def tools(self) -> tuple[str, ...]:
        return self._tools

    def register_tool(self, name: str) -> None:
        raise DispatcherToolRegistrationError(
            f"Dispatcher exposes exactly one tool ({self.DISPATCHER_TOOLSET[0]!r}); "
            f"refused to register {name!r}"
        )


class DispatcherToolRegistrationError(RuntimeError):
    """Raised when a runtime adapter tries to attach extra tools to the dispatcher."""


__all__ = [
    "ANALYST_READONLY_TOOLSET",
    "AnalystSession",
    "AnalystToolRegistrationError",
    "ContractListing",
    "DEFAULT_ALLOWLIST",
    "DEFAULT_ENV_VAR_ALLOWLIST",
    "DISPATCHER_SYSTEM_PROMPT",
    "DispatchRecord",
    "DispatcherSession",
    "DispatcherToolRegistrationError",
    "HandoffInstructionsError",
    "HandoffTargetError",
    "LLMDispatcher",
    "MUTATION_TOOLS",
    "NewContract",
    "NovelCommand",
    "Query",
    "ROUTE_TO_AGENT_SCHEMA",
    "ReadOnlyBashRejection",
    "RefactorIntoExisting",
    "RefineContract",
    "RoutedIntent",
    "RoutineCommand",
    "ValidationOutcome",
    "build_haiku_dispatcher_system_block",
    "build_instructions_for",
    "classify_intent",
    "construct_dispatcher_session",
    "dispatch",
    "handoff_to_agent",
    "list_adc_contracts",
    "register_adapter_handoff",
    "register_analyst",
    "validate_readonly_bash",
]
