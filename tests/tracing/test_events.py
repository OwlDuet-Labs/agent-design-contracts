"""Tests for src/adc_harness/tracing/events.py — TraceEvent ADT.

Validates Parity for:
- adc-harness-tracing-dm-01    (TraceEvent Coproduct, 10 variants as of Phase 8.5.2)
- adc-harness-tracing-cons-04  (Bottom-Truncated Event Payloads)
"""
from __future__ import annotations

import dataclasses
import json
from typing import get_args

import pytest

from src.adc_harness.tracing.events import (
    BlockEnded,
    BlockStarted,
    LLMUsage,
    RollbackPerformed,
    ThrashingDetected,
    ToolCalled,
    ToolReturned,
    TraceEvent,
    TurnEnded,
    TurnStarted,
    WorkspaceUnchanged,
    event_from_dict,
)


# adc-harness-tracing-dm-01
def test_all_variants_are_frozen_dataclasses() -> None:
    """Every TraceEvent variant is a frozen dataclass with slots."""
    for cls in (
        BlockStarted,
        BlockEnded,
        TurnStarted,
        TurnEnded,
        ToolCalled,
        ToolReturned,
        ThrashingDetected,
        RollbackPerformed,
        WorkspaceUnchanged,
        LLMUsage,
    ):
        assert dataclasses.is_dataclass(cls)
        instance = cls()
        with pytest.raises(dataclasses.FrozenInstanceError):
            instance.event_type = "tampered"  # type: ignore[misc]


def test_event_type_discriminator_set() -> None:
    """Each variant carries a unique event_type string."""
    pairs = [
        (BlockStarted, "block_started"),
        (BlockEnded, "block_ended"),
        (TurnStarted, "turn_started"),
        (TurnEnded, "turn_ended"),
        (ToolCalled, "tool_called"),
        (ToolReturned, "tool_returned"),
        (ThrashingDetected, "thrashing_detected"),
        (RollbackPerformed, "rollback_performed"),
        (WorkspaceUnchanged, "workspace_unchanged"),
        (LLMUsage, "llm_usage"),
    ]
    seen_types = set()
    for cls, expected_type in pairs:
        instance = cls()
        assert instance.event_type == expected_type
        seen_types.add(instance.event_type)
    assert len(seen_types) == 10


def test_event_schema_version_default() -> None:
    """All variants default to schema version "1.0"."""
    for cls in (BlockStarted, BlockEnded, TurnStarted, TurnEnded, ToolCalled,
                ToolReturned, ThrashingDetected, RollbackPerformed,
                WorkspaceUnchanged, LLMUsage):
        assert cls().event_schema_version == "1.0"


# adc-harness-tracing-cons-04
def test_free_text_fields_bottom_truncated() -> None:
    """ToolCalled.args_summary and ToolReturned.output_summary are truncated to 2000."""
    long = "x" * 5000
    call = ToolCalled(args_summary=long)
    assert len(call.args_summary) <= 2000 + len("[…truncated 3000 chars…]\n")
    assert call.args_summary.startswith("[…truncated")
    # Original tail preserved.
    assert call.args_summary.endswith("x" * 50)

    ret = ToolReturned(output_summary=long)
    assert ret.output_summary.startswith("[…truncated")
    assert ret.output_summary.endswith("x" * 50)


def test_short_payloads_passthrough() -> None:
    """Payloads under the limit are not modified."""
    short = "hello"
    call = ToolCalled(args_summary=short)
    assert call.args_summary == short


# adc-harness-tracing-dm-01
def test_trace_event_union_membership() -> None:
    """Every variant class is a member of the TraceEvent Union alias."""
    members = set(get_args(TraceEvent))
    for cls in (BlockStarted, BlockEnded, TurnStarted, TurnEnded, ToolCalled,
                ToolReturned, ThrashingDetected, RollbackPerformed,
                WorkspaceUnchanged, LLMUsage):
        assert cls in members


def test_event_from_dict_roundtrip_block_started() -> None:
    """Serialize → deserialize round-trip preserves field values."""
    original = BlockStarted(block_id="01", step_index=2, started_at=1234.5,
                            wallclock_iso="2026-04-25T00:00:00+00:00")
    payload = dataclasses.asdict(original)
    restored = event_from_dict(payload)
    assert isinstance(restored, BlockStarted)
    assert restored.block_id == "01"
    assert restored.step_index == 2
    assert restored.started_at == 1234.5


def test_event_from_dict_roundtrip_llm_usage() -> None:
    original = LLMUsage(block_id="x", model="claude-opus-4",
                        input_tokens=100, output_tokens=200)
    payload = dataclasses.asdict(original)
    restored = event_from_dict(payload)
    assert isinstance(restored, LLMUsage)
    assert restored.input_tokens == 100
    assert restored.output_tokens == 200


def test_event_from_dict_unknown_type_raises() -> None:
    with pytest.raises(ValueError, match="unknown event_type"):
        event_from_dict({"event_type": "not_a_real_event"})


def test_event_from_dict_missing_event_type_raises() -> None:
    with pytest.raises(ValueError, match="missing event_type"):
        event_from_dict({"block_id": "x"})


def test_event_from_dict_tolerates_extra_fields() -> None:
    """Forward-compatibility: extra keys are ignored, not errors."""
    payload = {
        "event_type": "block_started",
        "block_id": "foo",
        "future_field": "ignored",
    }
    restored = event_from_dict(payload)
    assert isinstance(restored, BlockStarted)
    assert restored.block_id == "foo"


def test_event_serializes_to_json() -> None:
    """asdict + json.dumps produces a valid JSONL line."""
    event = BlockEnded(
        block_id="step-1", outcome_kind="proof_success", duration_ms=42
    )
    line = json.dumps(dataclasses.asdict(event))
    parsed = json.loads(line)
    assert parsed["event_type"] == "block_ended"
    assert parsed["duration_ms"] == 42
