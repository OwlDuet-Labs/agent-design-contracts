"""CheckpointOutcome — 3-variant Coproduct over per-checkpoint harness results.

Implements:
- ADC-IMPLEMENTS: adc-harness-scbench-dm-02   (CheckpointOutcome)

Three frozen-slots dataclasses bound by a ``Union`` alias; every consumer
``match/case`` over ``CheckpointOutcome`` MUST cover all three variants per
``[Constraint: Coproducts Only] <adc-harness-core-constraint-03>``. Static
enforcement is via ``[Tool: MatchExhaustivenessChecker]
<adc-harness-runtime-tool-03>`` with the default variant registry extended
to include ``"CheckpointOutcome"``.
"""
from __future__ import annotations

import pathlib
from dataclasses import dataclass, field
from typing import Any, Union

from ..tracing.summary import TraceSummary
from ._scbench_shims import _ShimTokenUsage


# A token-usage shape duck-typed across SCBench's real ``TokenUsage`` and
# ``_ShimTokenUsage``. Both expose ``input``, ``output``, ``cache_read``,
# ``cache_write``, ``reasoning`` int fields. Annotated as ``Any`` because
# SCBench is an optional dependency.
TokenUsageLike = Any


def _empty_token_usage() -> TokenUsageLike:
    return _ShimTokenUsage()


# ADC-IMPLEMENTS: adc-harness-scbench-dm-02
@dataclass(frozen=True, slots=True)
class CheckpointSuccess:
    """Emitted when ``invoke_adc_compiler`` returned ``ProofSuccess``.

    All fields have defaults so an empty instance is valid in tests.
    """

    checkpoint_id: str = ""
    harness_proof_sha: str = ""
    trace_summary: TraceSummary = field(default_factory=TraceSummary)
    usage: TokenUsageLike = field(default_factory=_empty_token_usage)


# ADC-IMPLEMENTS: adc-harness-scbench-dm-02
@dataclass(frozen=True, slots=True)
class CheckpointFailure:
    """Emitted on ``TypeMismatch``, ``Escalation``, or non-budget ``CompilerPanic``.

    ``harness_outcome_kind`` is one of ``"type_mismatch"``, ``"escalation"``,
    ``"compiler_panic"``.

    Phase 9a fixes #2 + #3 added two fields:

    - ``cost_usd``: explicit accumulated spend at failure time. Populated by
      the agent from ``trace_summary.total_cost_usd`` because SCBench-side
      ``TokenUsage`` shapes carry no cost field. The usage-tracker bridge
      prefers this over duck-typed ``getattr(usage, "cost_usd", 0.0)``.
    - ``trace_summary``: full Phase 8 ``TraceSummary`` so the
      ``summary.json`` boundary artifact can populate the same metrics
      block as Success — failed checkpoints used to report empty metrics,
      silently dropping per-checkpoint token / cost data from SCBench's
      evaluation report.
    """

    checkpoint_id: str = ""
    harness_outcome_kind: str = ""
    trace_path: pathlib.Path = field(default_factory=lambda: pathlib.Path("."))
    usage: TokenUsageLike = field(default_factory=_empty_token_usage)
    cost_usd: float = 0.0
    trace_summary: TraceSummary = field(default_factory=TraceSummary)


# ADC-IMPLEMENTS: adc-harness-scbench-dm-02
@dataclass(frozen=True, slots=True)
class CheckpointBudgetCapped:
    """Emitted when ``BudgetWatcher`` fires.

    Surfaces a clean failure signal SCBench can distinguish from a typed
    harness failure. ``cap_kind`` is ``"cost"`` or ``"wall"``.

    Phase 9a fixes #2 + #3 added ``cost_usd`` and ``trace_summary`` for
    the same reasons documented on ``CheckpointFailure``.
    """

    checkpoint_id: str = ""
    cap_kind: str = ""
    partial_usage: TokenUsageLike = field(default_factory=_empty_token_usage)
    cost_usd: float = 0.0
    trace_summary: TraceSummary = field(default_factory=TraceSummary)


CheckpointOutcome = Union[CheckpointSuccess, CheckpointFailure, CheckpointBudgetCapped]
"""3-variant Sum bounded by SCBench-side per-checkpoint outcomes.

Consumers MUST exhaustively ``match/case`` over the three variants per
``[Constraint: Coproducts Only] <adc-harness-core-constraint-03>``. Wildcard
``case _:`` arms that do not raise are statically rejected by
``check_match_exhaustiveness`` with ``sum_type='CheckpointOutcome'``.
"""


CheckpointOutcomeVariants: tuple[str, ...] = (
    "CheckpointSuccess",
    "CheckpointFailure",
    "CheckpointBudgetCapped",
)
"""Stable variant-name tuple for static exhaustiveness checks."""


__all__ = [
    "CheckpointBudgetCapped",
    "CheckpointFailure",
    "CheckpointOutcome",
    "CheckpointOutcomeVariants",
    "CheckpointSuccess",
    "TokenUsageLike",
]
