"""Tests for the handoff_to_agent tool.

Validates Parity for:
- adc-harness-dispatcher-tool-01 (handoff_to_agent)
"""
from __future__ import annotations

import pytest

from src.adc_harness.dispatcher.handoff import (
    HandoffInstructionsError,
    HandoffTargetError,
    build_instructions_for,
    handoff_to_agent,
    register_adapter_handoff,
)
from src.adc_harness.dispatcher.intents import (
    NovelCommand,
    Query,
    RoutineCommand,
)


@pytest.fixture
def captured_handoffs():
    captured: list[tuple[str, dict]] = []

    def _capture(target: str, instructions: dict) -> None:
        captured.append((target, dict(instructions)))

    register_adapter_handoff(_capture)
    yield captured
    register_adapter_handoff(None)


# adc-harness-dispatcher-tool-01: validates target string
def test_handoff_validates_target_string(captured_handoffs) -> None:
    with pytest.raises(HandoffTargetError):
        handoff_to_agent("bogus_target", {"prompt": "hi"})
    with pytest.raises(HandoffTargetError):
        handoff_to_agent("", {"prompt": "hi"})
    # Valid targets succeed and are captured.
    handoff_to_agent("analyst", {"prompt": "hi"})
    handoff_to_agent("harness_manager", {"mode": "routine", "prompt": "x"})
    assert [t for t, _ in captured_handoffs] == ["analyst", "harness_manager"]


def test_handoff_target_must_be_string(captured_handoffs) -> None:
    with pytest.raises(HandoffTargetError):
        handoff_to_agent(123, {"prompt": "hi"})  # type: ignore[arg-type]


# adc-harness-dispatcher-tool-01: rejects free-form (non-dict) instructions
def test_handoff_rejects_freeform_instructions(captured_handoffs) -> None:
    """Instructions MUST be a JSON-serializable dict, not free text."""
    with pytest.raises(HandoffInstructionsError):
        handoff_to_agent("analyst", "do the thing")  # type: ignore[arg-type]
    with pytest.raises(HandoffInstructionsError):
        handoff_to_agent("analyst", ["a", "b"])  # type: ignore[arg-type]
    with pytest.raises(HandoffInstructionsError):
        handoff_to_agent("analyst", None)  # type: ignore[arg-type]


def test_handoff_rejects_non_serializable_dict(captured_handoffs) -> None:
    """A dict containing non-JSON values is rejected."""
    class _NotJson:
        pass

    with pytest.raises(HandoffInstructionsError):
        handoff_to_agent("analyst", {"bad": _NotJson()})


# adc-harness-dispatcher-tool-01: mode flag required for harness_manager
def test_handoff_mode_flag_required_for_manager(captured_handoffs) -> None:
    with pytest.raises(HandoffInstructionsError):
        handoff_to_agent("harness_manager", {"prompt": "hi"})  # missing mode
    with pytest.raises(HandoffInstructionsError):
        handoff_to_agent("harness_manager", {"mode": "bogus", "prompt": "hi"})


def test_handoff_manager_routine_mode_passes(captured_handoffs) -> None:
    handoff_to_agent("harness_manager", {"mode": "routine", "prompt": "x"})
    target, instructions = captured_handoffs[0]
    assert target == "harness_manager"
    assert instructions["mode"] == "routine"


def test_handoff_manager_novel_mode_passes(captured_handoffs) -> None:
    handoff_to_agent("harness_manager", {"mode": "novel", "prompt": "x"})
    target, instructions = captured_handoffs[0]
    assert target == "harness_manager"
    assert instructions["mode"] == "novel"


# adc-harness-dispatcher-tool-01: caller does not resume after handoff
def test_handoff_does_not_resume_caller(captured_handoffs) -> None:
    """``handoff_to_agent`` returns ``None`` — control transferred, not borrowed.

    Assertion: the function's return value is None and any code that runs
    *after* it must do so explicitly (not as a "resume"). The capturing
    adapter has already pretended to run the target; the dispatcher's
    session is conceptually over.
    """
    return_value = handoff_to_agent("analyst", {"prompt": "audit"})
    assert return_value is None


# adc-harness-dispatcher-tool-01: defensive — no adapter registered
def test_handoff_raises_without_adapter() -> None:
    """Calling ``handoff_to_agent`` with no adapter registered fails loudly."""
    register_adapter_handoff(None)
    with pytest.raises(RuntimeError, match="no runtime adapter"):
        handoff_to_agent("analyst", {"prompt": "hi"})


# Coverage of build_instructions_for (used by Dispatcher.dispatch)
def test_build_instructions_for_query() -> None:
    target, instructions = build_instructions_for(
        Query(prompt="audit", read_paths=("src/foo.py",), rationale="r")
    )
    assert target == "analyst"
    assert instructions["prompt"] == "audit"
    assert instructions["read_paths"] == ["src/foo.py"]


def test_build_instructions_for_routine() -> None:
    target, instructions = build_instructions_for(
        RoutineCommand(prompt="run x", target_contract_id="adc-x-001", rationale="r")
    )
    assert target == "harness_manager"
    assert instructions["mode"] == "routine"
    assert instructions["target_contract_id"] == "adc-x-001"


def test_build_instructions_for_novel() -> None:
    target, instructions = build_instructions_for(
        NovelCommand(prompt="build x", working_directory="/work", rationale="r")
    )
    assert target == "harness_manager"
    assert instructions["mode"] == "novel"
    assert instructions["working_directory"] == "/work"
