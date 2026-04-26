"""Runtime adapter Protocol and shared types.

Implements:
- ADC-IMPLEMENTS: adc-harness-dispatcher-tool-03  (RuntimeAdapter Protocol)
- ADC-IMPLEMENTS: adc-harness-dispatcher-dm-02   (EventBusToken)
- ADC-IMPLEMENTS: adc-harness-dispatcher-cons-01 (Hook Subversion — interface)
- ADC-IMPLEMENTS: adc-harness-dispatcher-impl-01 (Runtime Adapters scope)

Concrete adapters (Claude Code, OpenClaw, Hermes) are deferred to per-runtime
contracts. This module specifies the structural type every adapter MUST
satisfy. The contract block ``<adc-harness-dispatcher-tool-03>`` is the
formal binding target for those future contracts.

The module exports:

- ``RuntimeAdapter`` — Python ``Protocol`` (PEP 544) with six methods.
- ``EventBusToken`` — opaque handle returned by ``suspend_event_bus``;
  matched-pair-checked by ``resume_event_bus``.
- ``EventBusTokenMismatchError`` — raised when an adapter receives a token
  it did not issue (defense against cross-adapter contamination).
"""
from __future__ import annotations

import pathlib
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol, runtime_checkable

from ..domain import ComputationResult
from ..dispatcher.intents import RoutedIntent


class EventBusTokenMismatchError(RuntimeError):
    """Raised when an adapter is asked to resume a token issued by a different adapter."""


# Sentinel for the default ``created_at`` value. A real adapter mints fresh
# tokens via ``EventBusToken.mint`` which fills in a current UTC datetime.
_EPOCH_UTC: datetime = datetime(1970, 1, 1, tzinfo=timezone.utc)


# ADC-IMPLEMENTS: adc-harness-dispatcher-dm-02
@dataclass(frozen=True, slots=True)
class EventBusToken:
    """Opaque handle returned by ``RuntimeAdapter.suspend_event_bus``.

    The token's contract is auditability + matched-pair enforcement: only the
    adapter whose ``adapter_id`` equals ``created_by`` may accept the token
    for resume. ``opaque_payload`` is ``bytes`` (not a dict) so frontend code
    cannot accidentally introspect or mutate adapter-private state.
    """

    created_by: str = ""
    created_at: datetime = _EPOCH_UTC
    opaque_payload: bytes = b""

    @staticmethod
    def mint(adapter_id: str, payload: bytes = b"") -> "EventBusToken":
        """Construct a fresh token tagged by the adapter id and a UTC timestamp."""
        return EventBusToken(
            created_by=adapter_id,
            created_at=datetime.now(timezone.utc),
            opaque_payload=payload,
        )


# ADC-IMPLEMENTS: adc-harness-dispatcher-tool-03
@runtime_checkable
class RuntimeAdapter(Protocol):
    """Structural type every concrete runtime adapter MUST satisfy.

    The Protocol is ``runtime_checkable`` so tests can ``isinstance`` against it
    when validating fakes. Every method is synchronous; no streaming, no async.
    """

    adapter_id: str

    def register_agent_profile(
        self,
        profile_name: str,
        role_path: pathlib.Path,
        tier: str,
        tool_whitelist: tuple[str, ...],
    ) -> None:
        """Load a role markdown into the host runtime's agent system.

        ``tool_whitelist`` is locked at registration: subsequent adapter
        attempts to expand it MUST raise. This is how the dispatcher's
        single-tool guarantee and the Analyst's read-only envelope survive
        crossing the runtime boundary.
        """
        ...

    def dispatch_user_prompt(self, prompt: str) -> RoutedIntent:
        """Route a user prompt through the dispatcher session.

        Returns the classification Coproduct ``RoutedIntent``. Synchronous;
        no streaming.
        """
        ...

    def handoff(
        self,
        target_profile: str,
        instructions: dict[str, Any],
    ) -> ComputationResult:
        """Synchronously transfer control to ``target_profile``.

        Suspends the caller, runs the target to completion, returns the
        target's terminal ``ComputationResult``.
        """
        ...

    def suspend_event_bus(self) -> EventBusToken:
        """Stop the host runtime's hook system from firing.

        Returns an opaque ``EventBusToken`` tagged with this adapter's
        ``adapter_id``. Called at the start of an ``invoke_adc_compiler``
        subprocess run; the matched ``resume_event_bus`` call is required
        before the manager session ends.
        """
        ...

    def resume_event_bus(self, token: EventBusToken) -> None:
        """Restore normal event flow using the supplied token.

        ``token.created_by`` MUST equal this adapter's ``adapter_id``;
        a mismatch raises ``EventBusTokenMismatchError``.
        """
        ...

    def read_role_definition(self, profile_name: str) -> str:
        """Return the markdown role text for the named profile. Read-only."""
        ...


__all__ = [
    "EventBusToken",
    "EventBusTokenMismatchError",
    "RuntimeAdapter",
]
