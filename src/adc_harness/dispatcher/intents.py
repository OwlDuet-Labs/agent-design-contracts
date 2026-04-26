"""Routed intent ADTs.

Implements:
- ADC-IMPLEMENTS: adc-harness-dispatcher-dm-01 (RoutedIntent / Query / RoutineCommand / NovelCommand)
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Union


# ADC-IMPLEMENTS: adc-harness-dispatcher-dm-01
@dataclass(frozen=True, slots=True)
class Query:
    """Read-only intent: route to the Analyst."""

    prompt: str = ""
    read_paths: tuple[str, ...] = ()
    rationale: str = ""


# ADC-IMPLEMENTS: adc-harness-dispatcher-dm-01
@dataclass(frozen=True, slots=True)
class RoutineCommand:
    """Execute an existing ADC contract: route to HarnessManager (routine mode)."""

    prompt: str = ""
    target_contract_id: str = ""
    rationale: str = ""


# ADC-IMPLEMENTS: adc-harness-dispatcher-dm-01
@dataclass(frozen=True, slots=True)
class NovelCommand:
    """Architect a new feature / draft a new contract: HarnessManager (novel mode)."""

    prompt: str = ""
    working_directory: str = ""
    rationale: str = ""


# ADC-IMPLEMENTS: adc-harness-dispatcher-dm-01
RoutedIntent = Union[Query, RoutineCommand, NovelCommand]
"""Coproduct bounding every dispatcher classification."""


ROUTED_INTENT_VARIANTS: tuple[str, ...] = ("Query", "RoutineCommand", "NovelCommand")


__all__ = [
    "NovelCommand",
    "Query",
    "ROUTED_INTENT_VARIANTS",
    "RoutedIntent",
    "RoutineCommand",
]
