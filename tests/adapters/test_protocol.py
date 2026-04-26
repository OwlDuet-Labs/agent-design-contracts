"""Conformance tests for the RuntimeAdapter Protocol.

Validates Parity for:
- adc-harness-dispatcher-tool-03  (RuntimeAdapter Protocol)
- adc-harness-dispatcher-dm-02   (EventBusToken)
- adc-harness-dispatcher-cons-01 (Hook Subversion — interface assertion)

A ``FakeAdapter`` implements the Protocol with in-memory state. Concrete
adapter contracts (deferred) MUST parameterize this same suite over their
implementation. The tests exercise:

- All six Protocol methods are present and structurally typed correctly.
- ``register_agent_profile`` locks the tool whitelist after registration.
- ``dispatch_user_prompt`` returns a ``RoutedIntent`` Coproduct variant.
- ``handoff`` returns a ``ComputationResult`` Coproduct variant.
- ``suspend_event_bus`` / ``resume_event_bus`` round-trip with an
  ``EventBusToken``.
- ``resume_event_bus`` rejects tokens issued by a different adapter.
- ``read_role_definition`` returns markdown text.
"""
from __future__ import annotations

import pathlib
from datetime import datetime, timezone
from typing import Any

import pytest

from src.adc_harness.adapters import (
    EventBusToken,
    EventBusTokenMismatchError,
    RuntimeAdapter,
)
from src.adc_harness.dispatcher.classify import classify_intent
from src.adc_harness.dispatcher.intents import (
    NovelCommand,
    Query,
    RoutedIntent,
    RoutineCommand,
)
from src.adc_harness.domain import (
    ComputationResult,
    Escalation,
    ProofSuccess,
    TypeMismatch,
)


# ---------------------------------------------------------------------------
# FakeAdapter — in-memory Protocol implementation. The reference fake every
# concrete adapter MUST be able to drop in for.
# ---------------------------------------------------------------------------


class FakeAdapter:
    """In-memory Protocol implementation used as the conformance target."""

    adapter_id: str = "fake_adapter"

    def __init__(self) -> None:
        self.profiles: dict[str, dict[str, Any]] = {}
        self.role_text: dict[str, str] = {}
        self._suspended: bool = False
        self._scripted_intent: RoutedIntent = Query(
            prompt="", read_paths=(), rationale="default fake intent"
        )
        self._scripted_handoff: ComputationResult = ProofSuccess(
            git_sha="0" * 40, step_id="fake", summary="fake handoff"
        )

    # ----- Method 1: register_agent_profile -----------------------------------
    def register_agent_profile(
        self,
        profile_name: str,
        role_path: pathlib.Path,
        tier: str,
        tool_whitelist: tuple[str, ...],
    ) -> None:
        if profile_name in self.profiles:
            raise RuntimeError(
                f"register_agent_profile: {profile_name!r} already registered; "
                "tool whitelist is locked."
            )
        self.profiles[profile_name] = {
            "role_path": role_path,
            "tier": tier,
            "tool_whitelist": tuple(tool_whitelist),
        }

    # ----- Method 2: dispatch_user_prompt -------------------------------------
    def dispatch_user_prompt(self, prompt: str) -> RoutedIntent:
        # The fake delegates to the deterministic classifier so the conformance
        # test is exercising real behavior, not a stub.
        return classify_intent(prompt, ())

    # ----- Method 3: handoff --------------------------------------------------
    def handoff(
        self, target_profile: str, instructions: dict[str, Any]
    ) -> ComputationResult:
        return self._scripted_handoff

    # Test helpers
    def script_handoff(self, result: ComputationResult) -> None:
        self._scripted_handoff = result

    # ----- Methods 4 & 5: suspend / resume event bus --------------------------
    def suspend_event_bus(self) -> EventBusToken:
        self._suspended = True
        return EventBusToken.mint(self.adapter_id, payload=b"fake-bus-state")

    def resume_event_bus(self, token: EventBusToken) -> None:
        if token.created_by != self.adapter_id:
            raise EventBusTokenMismatchError(
                f"resume_event_bus: token issued by {token.created_by!r}, "
                f"this adapter is {self.adapter_id!r}"
            )
        self._suspended = False

    # ----- Method 6: read_role_definition -------------------------------------
    def read_role_definition(self, profile_name: str) -> str:
        return self.role_text.get(profile_name, "")

    # Test helpers
    def install_role(self, profile_name: str, text: str) -> None:
        self.role_text[profile_name] = text


# ---------------------------------------------------------------------------
# adc-harness-dispatcher-tool-03 — Protocol method coverage
# ---------------------------------------------------------------------------


def test_protocol_methods_present() -> None:
    """A FakeAdapter satisfies the structural type ``RuntimeAdapter``."""
    adapter = FakeAdapter()
    assert isinstance(adapter, RuntimeAdapter)
    # Every Protocol method must be callable on the fake.
    for method_name in (
        "register_agent_profile",
        "dispatch_user_prompt",
        "handoff",
        "suspend_event_bus",
        "resume_event_bus",
        "read_role_definition",
    ):
        assert callable(getattr(adapter, method_name)), (
            f"FakeAdapter is missing method {method_name}"
        )


def test_register_locks_tool_whitelist(tmp_path) -> None:
    """A second registration of the same profile is refused."""
    adapter = FakeAdapter()
    adapter.register_agent_profile(
        "analyst",
        tmp_path / "roles" / "analyst.md",
        tier="complex_logic",
        tool_whitelist=("read_file", "search_codebase", "run_bash_readonly"),
    )
    with pytest.raises(RuntimeError):
        adapter.register_agent_profile(
            "analyst",
            tmp_path / "roles" / "analyst.md",
            tier="complex_logic",
            tool_whitelist=("read_file", "write_file"),  # mutation tool
        )


def test_dispatch_returns_routed_intent() -> None:
    """``dispatch_user_prompt`` returns one of the three RoutedIntent variants."""
    adapter = FakeAdapter()
    intent = adapter.dispatch_user_prompt("audit the auth module")
    assert isinstance(intent, (Query, RoutineCommand, NovelCommand))


def test_handoff_returns_computation_result() -> None:
    """``handoff`` returns a ComputationResult variant."""
    adapter = FakeAdapter()
    result = adapter.handoff("analyst", {"prompt": "audit"})
    assert isinstance(result, (ProofSuccess, TypeMismatch, Escalation))


def test_handoff_returns_typemismatch_when_scripted() -> None:
    adapter = FakeAdapter()
    adapter.script_handoff(
        TypeMismatch(step_id="x", trace="boom", failed_command="pytest", turn_count=1)
    )
    result = adapter.handoff("harness_manager", {"mode": "routine", "prompt": "x"})
    assert isinstance(result, TypeMismatch)


# ---------------------------------------------------------------------------
# adc-harness-dispatcher-dm-02 — EventBusToken
# ---------------------------------------------------------------------------


def test_event_bus_token_is_frozen() -> None:
    """EventBusToken is frozen + slotted."""
    token = EventBusToken(
        created_by="test", created_at=datetime.now(timezone.utc), opaque_payload=b"x"
    )
    with pytest.raises((AttributeError, TypeError)):
        token.created_by = "other"  # type: ignore[misc]


def test_event_bus_token_mint_uses_utc() -> None:
    token = EventBusToken.mint("fake_adapter", payload=b"abc")
    assert token.created_by == "fake_adapter"
    assert token.opaque_payload == b"abc"
    assert token.created_at.tzinfo is not None


def test_token_rejected_by_foreign_adapter() -> None:
    """Adapter A's token cannot be resumed by adapter B."""
    adapter_a = FakeAdapter()
    adapter_b = FakeAdapter()
    adapter_b.adapter_id = "different_adapter"  # type: ignore[misc]
    token_from_a = adapter_a.suspend_event_bus()
    with pytest.raises(EventBusTokenMismatchError):
        adapter_b.resume_event_bus(token_from_a)


def test_suspend_resume_token_roundtrip() -> None:
    """The adapter that issued the token can resume normally."""
    adapter = FakeAdapter()
    token = adapter.suspend_event_bus()
    assert token.created_by == adapter.adapter_id
    assert adapter._suspended is True
    adapter.resume_event_bus(token)
    assert adapter._suspended is False


def test_resume_rejects_foreign_token() -> None:
    """Alias of test_token_rejected_by_foreign_adapter (Parity row name)."""
    adapter = FakeAdapter()
    foreign = EventBusToken.mint("some_other_adapter")
    with pytest.raises(EventBusTokenMismatchError):
        adapter.resume_event_bus(foreign)


# ---------------------------------------------------------------------------
# adc-harness-dispatcher-tool-03 — read_role_definition
# ---------------------------------------------------------------------------


def test_read_role_definition_returns_markdown() -> None:
    adapter = FakeAdapter()
    adapter.install_role("analyst", "# Analyst\nDisciplined reader.\n")
    text = adapter.read_role_definition("analyst")
    assert text.startswith("# Analyst")


def test_read_role_definition_unknown_returns_empty() -> None:
    """An unknown profile name yields the empty string (read-only contract)."""
    adapter = FakeAdapter()
    assert adapter.read_role_definition("not_registered") == ""


# ---------------------------------------------------------------------------
# Concrete adapters are deferred — assert the modules do not exist yet so
# any future attempt to add them without the binding contract is caught.
# ---------------------------------------------------------------------------


def test_concrete_adapters_are_deferred() -> None:
    """Per the contract's ``Note on Concrete Adapters``, the runtime-specific
    modules are deferred to per-runtime contracts. We document that here.
    """
    src = pathlib.Path("src/adc_harness/adapters")
    # The Protocol is defined in __init__.py; concrete adapters are NOT
    # added in this phase.
    forbidden_for_now = ("claude_code.py", "openclaw.py", "hermes.py")
    for name in forbidden_for_now:
        assert not (src / name).exists(), (
            f"{name} exists but should be deferred to a per-runtime contract"
        )
