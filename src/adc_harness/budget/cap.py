"""BudgetCap and BudgetReport — config + final report dataclasses.

Implements:
- ADC-IMPLEMENTS: adc-harness-budget-dm-01   (BudgetCap)
- ADC-IMPLEMENTS: adc-harness-budget-dm-02   (BudgetReport)

Two frozen dataclasses with no Optional fields. ``BudgetCap.from_env`` reads
``ADC_HARNESS_BUDGET_USD`` and ``ADC_HARNESS_BUDGET_SECONDS`` with sensible
fallbacks; malformed values fall back to defaults rather than raising at the
config boundary (raising at the point of use is preferred over silently
overriding a sensible default with a parse error).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field


_DEFAULT_MAX_COST_USD: float = 5.0
_DEFAULT_MAX_WALL_SECONDS: int = 600
_DEFAULT_POLL_INTERVAL_S: float = 0.5
_DEFAULT_STARTUP_GRACE_S: float = 5.0


_ENV_BUDGET_USD: str = "ADC_HARNESS_BUDGET_USD"
_ENV_BUDGET_SECONDS: str = "ADC_HARNESS_BUDGET_SECONDS"


# ADC-IMPLEMENTS: adc-harness-budget-dm-01
@dataclass(frozen=True, slots=True)
class BudgetCap:
    """Hard caps on cost and wall-clock duration for a guarded run.

    All fields have defaults so ``BudgetCap()`` produces a sensible config.
    Defaults: $5 USD, 600s wall, 0.5s poll, 5s startup grace.
    """

    max_cost_usd: float = _DEFAULT_MAX_COST_USD
    max_wall_seconds: int = _DEFAULT_MAX_WALL_SECONDS
    poll_interval_s: float = _DEFAULT_POLL_INTERVAL_S
    startup_grace_s: float = _DEFAULT_STARTUP_GRACE_S

    @classmethod
    def from_env(cls) -> "BudgetCap":
        """Construct a cap from environment variables.

        Reads ``ADC_HARNESS_BUDGET_USD`` (float) and
        ``ADC_HARNESS_BUDGET_SECONDS`` (int). Missing or malformed values
        fall back to dataclass defaults — explicit validation at the config
        boundary would force callers to handle a parse error before a run
        can start, which is worse UX than running on the defaults.
        """
        max_cost_usd = _DEFAULT_MAX_COST_USD
        max_wall_seconds = _DEFAULT_MAX_WALL_SECONDS

        raw_usd = os.environ.get(_ENV_BUDGET_USD)
        if raw_usd is not None:
            try:
                parsed = float(raw_usd)
                if parsed > 0:
                    max_cost_usd = parsed
            except (TypeError, ValueError):
                # Fall back to default; do not raise.
                pass

        raw_seconds = os.environ.get(_ENV_BUDGET_SECONDS)
        if raw_seconds is not None:
            try:
                parsed_int = int(raw_seconds)
                if parsed_int > 0:
                    max_wall_seconds = parsed_int
            except (TypeError, ValueError):
                pass

        return cls(
            max_cost_usd=max_cost_usd,
            max_wall_seconds=max_wall_seconds,
            poll_interval_s=_DEFAULT_POLL_INTERVAL_S,
            startup_grace_s=_DEFAULT_STARTUP_GRACE_S,
        )


# ADC-IMPLEMENTS: adc-harness-budget-dm-02
@dataclass(frozen=True, slots=True)
class BudgetReport:
    """Final report emitted by ``BudgetWatcher.stop``.

    ``reason`` is a string enum (not a Coproduct) because none of the
    variants carry distinguishing payloads — ``final_cost_usd`` and
    ``final_wall_seconds`` are universal across all reasons.

    Allowed ``reason`` values:
    - ``"completed"`` — subprocess exited cleanly under cap.
    - ``"cost_exceeded"`` — cumulative ``LLMUsage.cost_usd`` > cap.
    - ``"wall_exceeded"`` — wall-clock seconds > cap.
    - ``"trace_unreadable"`` — could not read trace past startup grace.
    - ``"subprocess_crashed"`` — subprocess exited non-zero on its own.
    """

    triggered: bool = False
    reason: str = ""
    final_cost_usd: float = 0.0
    final_wall_seconds: float = 0.0
    cap: BudgetCap = field(default_factory=BudgetCap)


__all__ = [
    "BudgetCap",
    "BudgetReport",
]
