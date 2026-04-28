"""TraceSummary → SCBench UsageTracker mapping.

Implements:
- ADC-IMPLEMENTS: adc-harness-scbench-algo-02   (TraceSummaryToUsageTracker)

Two pure functions:

- ``trace_summary_to_token_usage(summary)`` — collapses a Phase 8
  ``TraceSummary`` to a SCBench-shaped ``TokenUsage`` (the ``reasoning``
  field is constant ``0`` in v1; see contract <adc-harness-scbench-algo-02>
  for the upgrade path when extended-thinking support lands).

- ``apply_outcome_to_usage_tracker(tracker, outcome)`` — exhaustive
  ``match`` over ``CheckpointOutcome``; calls ``tracker.step(cost, tokens)``
  with the right cost / tokens per variant. The match is statically enforced
  exhaustive over the 3-variant Coproduct by ``[Tool:
  MatchExhaustivenessChecker] <adc-harness-runtime-tool-03>``.
"""
from __future__ import annotations

from typing import Any

from ..tracing.summary import TraceSummary
from ._scbench_shims import make_token_usage
from .outcomes import (
    CheckpointBudgetCapped,
    CheckpointFailure,
    CheckpointOutcome,
    CheckpointSuccess,
)


# ADC-IMPLEMENTS: adc-harness-scbench-algo-02
def trace_summary_to_token_usage(summary: TraceSummary) -> Any:
    """Collapse a ``TraceSummary`` to a SCBench-compatible ``TokenUsage``.

    ``reasoning=0`` is a v1 constant — the harness's default model router
    does not enable extended thinking. When a future contract adds
    thinking-mode support, this mapping pulls from a new
    ``total_reasoning_tokens`` field on ``TraceSummary`` (additive change).
    """
    return make_token_usage(
        input=int(summary.total_input_tokens),
        output=int(summary.total_output_tokens),
        cache_read=int(summary.total_cache_read_tokens),
        cache_write=int(summary.total_cache_write_tokens),
        reasoning=0,
    )


def _safe_token_int(usage: Any, field: str) -> int:
    """Read an int field off a duck-typed ``TokenUsage``-like object."""
    return int(getattr(usage, field, 0) or 0)


def _partial_cost_from_usage(usage: Any) -> float:
    """Best-effort cost estimate when only partial-usage tokens are available.

    The SCBench-side ``TokenUsage`` does not carry a cost field; the harness's
    own ``LLMUsage`` events do. When a checkpoint failed mid-flight, the
    summary's ``total_cost_usd`` is the source of truth (already aggregated
    from the partial trace). This helper exists so ``CheckpointFailure`` and
    ``CheckpointBudgetCapped`` paths — which carry only a ``TokenUsage`` —
    can still report a non-zero cost when their ``trace_summary`` was lost.
    Returns 0.0 unless the duck-typed object exposes a ``.cost_usd``.
    """
    return float(getattr(usage, "cost_usd", 0.0) or 0.0)


# ADC-IMPLEMENTS: adc-harness-scbench-algo-02
def apply_outcome_to_usage_tracker(
    tracker: Any,
    outcome: CheckpointOutcome,
) -> None:
    """Step the SCBench ``UsageTracker`` from a ``CheckpointOutcome``.

    Cost and turn count are pulled from the variant-specific source:
    - ``CheckpointSuccess`` → ``trace_summary.total_cost_usd``,
      ``trace_summary.turn_count``.
    - ``CheckpointFailure`` → partial cost (best-effort) and 1 step
      (failures still count as work).
    - ``CheckpointBudgetCapped`` → partial cost from the budget watcher's
      final accounting, 1 step.

    The match is exhaustive over the 3-variant ``CheckpointOutcome`` Sum.
    Adding a new variant requires adding a case here, or
    MatchExhaustivenessChecker fails the build.
    """
    cost: float = 0.0
    tokens: Any = make_token_usage()
    extra_steps: int = 0

    match outcome:
        case CheckpointSuccess(trace_summary=summary, usage=success_tokens):
            cost = float(summary.total_cost_usd)
            tokens = success_tokens
            # SCBench's tracker.step increments by 1 internally; if the
            # harness used multiple LLM turns we add the remainder afterwards.
            extra_steps = max(0, int(summary.turn_count) - 1)
        case CheckpointFailure(
            usage=failure_tokens, cost_usd=failure_cost
        ):
            # Phase 9a fix #2: prefer the agent-populated cost_usd field
            # (sourced from trace_summary.total_cost_usd at construction);
            # fall back to duck-typed extraction only if it's zero.
            cost = float(failure_cost) or _partial_cost_from_usage(failure_tokens)
            tokens = failure_tokens
            extra_steps = 0
        case CheckpointBudgetCapped(
            partial_usage=partial, cost_usd=capped_cost
        ):
            cost = float(capped_cost) or _partial_cost_from_usage(partial)
            tokens = partial
            extra_steps = 0

    tracker.step(cost=cost, tokens=tokens)
    for _ in range(extra_steps):
        tracker.steps += 1


__all__ = [
    "apply_outcome_to_usage_tracker",
    "trace_summary_to_token_usage",
]
