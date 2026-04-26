"""Escalation triage rules.

Implements:
- ADC-IMPLEMENTS: adc-harness-manager-algo-02 (EscalationTriage)

Pure function over the bridge's ``Escalation`` return: classifies the worker
reasoning into one of five categorical next-actions. Detection is purely
string/regex pattern based; no LLM call lives inside this algorithm.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from ..domain import Escalation


EscalationCategory = Literal[
    "deprecated_dependency",
    "missing_requirement",
    "ambiguous_constraint",
    "architectural_conflict",
    "unknown",
]

NextAction = Literal["mutate_contract", "surface_to_human"]


@dataclass(frozen=True, slots=True)
class TriageResult:
    """Outcome of ``triage_escalation``."""

    category: str = ""
    next_action: str = ""
    consumes_budget: bool = False
    rationale: str = ""


# Regex table per the contract's `[Algorithm: EscalationTriage]` table.
# Order matters — first match wins.
_TRIAGE_TABLE: tuple[tuple[str, re.Pattern[str], str, bool], ...] = (
    (
        "deprecated_dependency",
        re.compile(r"deprecated|removed in version|no longer (supported|exported)", re.IGNORECASE),
        "mutate_contract",
        True,
    ),
    (
        "missing_requirement",
        re.compile(r"undefined (symbol|function|variable)|cannot find|not declared", re.IGNORECASE),
        "mutate_contract",
        True,
    ),
    (
        "ambiguous_constraint",
        re.compile(
            r"unclear|ambiguous|under[- ]specified|cannot determine (expected|intended)",
            re.IGNORECASE,
        ),
        "surface_to_human",
        False,
    ),
    (
        "architectural_conflict",
        re.compile(
            r"violates|contradicts global_rules|requires (event hook|asyncio|background)",
            re.IGNORECASE,
        ),
        "surface_to_human",
        False,
    ),
)


# ADC-IMPLEMENTS: adc-harness-manager-algo-02
def triage_escalation(escalation: Escalation) -> TriageResult:
    """Classify ``escalation.accumulated_trace`` (worker_reasoning surrogate).

    The bridge envelope's ``worker_reasoning`` field maps onto our internal
    ``accumulated_trace`` because the harness Compiler renders the worker's
    detail there. We search both the trace and the reason for robustness.
    """
    haystack = " ".join(filter(None, [escalation.reason, escalation.accumulated_trace]))
    for category, pattern, action, consumes in _TRIAGE_TABLE:
        if pattern.search(haystack):
            return TriageResult(
                category=category,
                next_action=action,
                consumes_budget=consumes,
                rationale=f"matched {category} pattern in worker_reasoning",
            )
    return TriageResult(
        category="unknown",
        next_action="surface_to_human",
        consumes_budget=False,
        rationale="no triage category matched; surfacing raw worker_reasoning",
    )


__all__ = [
    "EscalationCategory",
    "NextAction",
    "TriageResult",
    "triage_escalation",
]
