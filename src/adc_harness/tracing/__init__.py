"""ADC harness tracing — benchmark-grade JSONL event stream.

Implements the contract at ``contracts/harness/adc-harness-tracing-007.md``.

Public surface:
- ``Tracer``, ``NullTracer`` — synchronous append-only writer; null variant for tests
- ``replay``, ``RunTimeline`` — read JSONL traces back into a structured timeline
- ``summarize``, ``TraceSummary`` — collapse a timeline into a bench-compatible row
- ``TraceEvent`` Coproduct + 9 variants
- ``LLMUsage``, ``ModelCostRate`` — token / cost accounting

The trace is additive observability: failures degrade the tracer, never the
harness. Defaults to ``NullTracer`` everywhere so existing tests pass without
modification.
"""
from .events import (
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
from .llm_usage import (
    DEFAULT_RATE_TABLE,
    ModelCostRate,
    compute_cost_usd,
)
from .replay import RunTimeline, replay
from .summary import TraceSummary, summarize
from .tracer import NullTracer, Tracer

__all__ = [
    # Events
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
    # LLM usage
    "DEFAULT_RATE_TABLE",
    "ModelCostRate",
    "compute_cost_usd",
    # Tracer
    "Tracer",
    "NullTracer",
    # Replay
    "RunTimeline",
    "replay",
    # Summary
    "TraceSummary",
    "summarize",
]
