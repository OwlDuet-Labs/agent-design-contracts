"""TraceEvent ADT — the 9-variant Coproduct for benchmark-grade tracing.

Implements:
- ADC-IMPLEMENTS: adc-harness-tracing-dm-01    (TraceEvent Coproduct)
- ADC-IMPLEMENTS: adc-harness-tracing-cons-04  (Bottom-Truncated Event Payloads)

Every variant is a ``@dataclass(frozen=True, slots=True)`` Sum/Product type.
Free-text fields (args_summary, output_summary) are bottom-truncated to 2000
chars per ``[Constraint: Bottom-Truncated Event Payloads]``.

This module is import-pure: no I/O, no env reads, no time side-effects at
import time. ``wallclock_iso`` is caller-populated.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Union

from .llm_usage import LLMUsage


_TRUNCATION_LIMIT: int = 2000
"""Bottom-truncation limit for free-text payloads, per Paranoid I/O."""


def _truncate_2000(text: str) -> str:
    """Bottom-truncate to 2000 chars; no-op when under budget.

    Mirrors :func:`adc_harness.sandbox.truncate_bottom` but returns only the
    truncated text (the boolean indicator is unused at the trace-event layer).
    """
    if len(text) <= _TRUNCATION_LIMIT:
        return text
    dropped = len(text) - _TRUNCATION_LIMIT
    return f"[…truncated {dropped} chars…]\n" + text[-_TRUNCATION_LIMIT:]


# ADC-IMPLEMENTS: adc-harness-tracing-dm-01
@dataclass(frozen=True, slots=True)
class BlockStarted:
    """Emitted when ``MorphismEvaluator.evaluate_morphism`` enters a new block."""

    block_id: str = ""
    step_index: int = 0
    started_at: float = 0.0
    event_type: str = "block_started"
    event_schema_version: str = "1.0"
    wallclock_iso: str = ""


# ADC-IMPLEMENTS: adc-harness-tracing-dm-01
@dataclass(frozen=True, slots=True)
class BlockEnded:
    """Emitted when ``MorphismEvaluator.evaluate_morphism`` exits a block.

    ``outcome_kind`` is a string enum mirroring the ``ComputationResult``
    variants: ``"proof_success" | "type_mismatch" | "escalation"``. The string
    form is preferred over a typed reference because the JSONL payload must be
    portable across processes and tools.
    """

    block_id: str = ""
    step_index: int = 0
    outcome_kind: str = ""
    ended_at: float = 0.0
    duration_ms: int = 0
    event_type: str = "block_ended"
    event_schema_version: str = "1.0"
    wallclock_iso: str = ""


# ADC-IMPLEMENTS: adc-harness-tracing-dm-01
@dataclass(frozen=True, slots=True)
class TurnStarted:
    """Emitted at the top of each turn iteration inside a block."""

    block_id: str = ""
    turn_index: int = 0
    started_at: float = 0.0
    event_type: str = "turn_started"
    event_schema_version: str = "1.0"
    wallclock_iso: str = ""


# ADC-IMPLEMENTS: adc-harness-tracing-dm-01
@dataclass(frozen=True, slots=True)
class TurnEnded:
    """Emitted at the bottom of each turn iteration."""

    block_id: str = ""
    turn_index: int = 0
    ended_at: float = 0.0
    duration_ms: int = 0
    event_type: str = "turn_ended"
    event_schema_version: str = "1.0"
    wallclock_iso: str = ""


# ADC-IMPLEMENTS: adc-harness-tracing-dm-01
# ADC-IMPLEMENTS: adc-harness-tracing-cons-04
@dataclass(frozen=True, slots=True)
class ToolCalled:
    """Emitted before dispatching a tool call into the sandbox.

    ``args_summary`` is bottom-truncated to 2000 chars in ``__post_init__``.
    """

    block_id: str = ""
    turn_index: int = 0
    tool_name: str = ""
    args_summary: str = ""
    event_type: str = "tool_called"
    event_schema_version: str = "1.0"
    wallclock_iso: str = ""

    def __post_init__(self) -> None:
        # Frozen dataclass; use object.__setattr__ to apply truncation.
        if len(self.args_summary) > _TRUNCATION_LIMIT:
            object.__setattr__(self, "args_summary", _truncate_2000(self.args_summary))


# ADC-IMPLEMENTS: adc-harness-tracing-dm-01
# ADC-IMPLEMENTS: adc-harness-tracing-cons-04
@dataclass(frozen=True, slots=True)
class ToolReturned:
    """Emitted after a tool call returns from the sandbox."""

    block_id: str = ""
    turn_index: int = 0
    tool_name: str = ""
    exit_code: int = 0
    output_summary: str = ""
    duration_ms: int = 0
    event_type: str = "tool_returned"
    event_schema_version: str = "1.0"
    wallclock_iso: str = ""

    def __post_init__(self) -> None:
        if len(self.output_summary) > _TRUNCATION_LIMIT:
            object.__setattr__(
                self, "output_summary", _truncate_2000(self.output_summary)
            )


# ADC-IMPLEMENTS: adc-harness-tracing-dm-01
@dataclass(frozen=True, slots=True)
class ThrashingDetected:
    """Emitted when ``detect_thrashing`` returns True for the current trace tail."""

    block_id: str = ""
    turn_index: int = 0
    similarity_score: float = 0.0
    event_type: str = "thrashing_detected"
    event_schema_version: str = "1.0"
    wallclock_iso: str = ""


# ADC-IMPLEMENTS: adc-harness-tracing-dm-01
@dataclass(frozen=True, slots=True)
class RollbackPerformed:
    """Emitted by ``HarnessRuntime`` after ``WorkspaceManager.rollback`` succeeds."""

    block_id: str = ""
    from_sha: str = ""
    to_sha: str = ""
    event_type: str = "rollback_performed"
    event_schema_version: str = "1.0"
    wallclock_iso: str = ""


# ADC-IMPLEMENTS: adc-harness-tracing-dm-01
@dataclass(frozen=True, slots=True)
class WorkspaceUnchanged:
    """Emitted when consecutive turns produce identical workspace content hashes.

    Phase 8.5.2 observability: lets a benchmark consumer see workspace
    stagnation independent of the thrashing breaker firing. The two-signal
    AND in :func:`adc_harness.circuit_breakers.detect_thrashing` requires
    BOTH similar errors AND stagnant workspace; this event fires when the
    workspace-stagnation half is true regardless of whether the breaker
    ultimately fires (e.g., when error traces vary, the breaker holds back
    but the trace still records that the worker stopped writing files).

    Phase 8.5.3 adds ``turns_since_write`` — the third signal feeding the
    detector. When the breaker holds back because ``turns_since_write < 3``
    (the model is in a verification loop, not thrashing), this field is the
    evidence. ``0`` means the model just wrote on the current turn (so the
    "unchanged" event records a fluke — the post-write hash happened to
    match a prior state). ``>=3`` means three consecutive read-only turns,
    which combined with the other two signals fires the breaker. Default
    ``0`` keeps the field optional for any external replay tool that
    constructs events without the new metadata.

    Phase 8.5.6 adds ``minhash_jaccard`` — the content-divergence signal
    that supersedes binary workspace stagnation in the new three-signal AND.
    The Jaccard between this turn's workspace MinHash and the prior turn's,
    in [0.0, 1.0]: ``1.0`` = byte-equivalent line content (Claude is producing
    the same code), ``0.0`` = totally disjoint (Claude rewrote everything),
    intermediate = productive iteration. The breaker fires when the last 2
    Jaccards both exceed ``MINHASH_JACCARD_THRESHOLD`` (0.9). Default
    ``0.0`` keeps the field optional for legacy replay tools.
    """

    block_id: str = ""
    turn_index: int = 0
    workspace_hash: str = ""
    turns_since_write: int = 0
    minhash_jaccard: float = 0.0
    event_type: str = "workspace_unchanged"
    event_schema_version: str = "1.0"
    wallclock_iso: str = ""


# Re-export LLMUsage as one of the TraceEvent variants — its definition lives
# in ``llm_usage.py`` because it is the benchmark-critical event with a
# richer constructor surface.
TraceEvent = Union[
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
]
"""The Coproduct of all trace event variants. Match exhaustively or raise."""


# JSON deserialization registry: maps event_type discriminator → constructor.
_VARIANT_BY_EVENT_TYPE = {
    "block_started": BlockStarted,
    "block_ended": BlockEnded,
    "turn_started": TurnStarted,
    "turn_ended": TurnEnded,
    "tool_called": ToolCalled,
    "tool_returned": ToolReturned,
    "thrashing_detected": ThrashingDetected,
    "rollback_performed": RollbackPerformed,
    "workspace_unchanged": WorkspaceUnchanged,
    "llm_usage": LLMUsage,
}


def event_from_dict(payload: dict) -> TraceEvent:
    """Reconstruct a TraceEvent from a JSONL-decoded dict.

    Raises ``ValueError`` if the ``event_type`` key is missing or unknown. The
    caller (``replay``) is responsible for catching ``ValueError`` and skipping
    corrupted lines per :class:`TraceReplay` semantics.
    """
    event_type = payload.get("event_type")
    if not isinstance(event_type, str):
        raise ValueError(f"event payload missing event_type: {payload!r}")
    cls = _VARIANT_BY_EVENT_TYPE.get(event_type)
    if cls is None:
        raise ValueError(f"unknown event_type: {event_type!r}")
    # Filter to fields actually present on the dataclass — extra keys are
    # ignored (forward-compat) and missing keys fall back to defaults.
    field_names = {f for f in cls.__dataclass_fields__}
    filtered = {k: v for k, v in payload.items() if k in field_names}
    return cls(**filtered)


__all__ = [
    "BlockStarted",
    "BlockEnded",
    "TurnStarted",
    "TurnEnded",
    "ToolCalled",
    "ToolReturned",
    "ThrashingDetected",
    "RollbackPerformed",
    "WorkspaceUnchanged",
    "LLMUsage",
    "TraceEvent",
    "event_from_dict",
]
