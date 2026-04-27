"""Routed intent ADTs.

Implements:
- ADC-IMPLEMENTS: adc-harness-dispatcher-dm-01 (RoutedIntent: 5-variant Coproduct)

Phase 8.5.7: expanded the Coproduct from 3 to 5 variants. ``NovelCommand`` was
collapsed-and-renamed to ``NewContract``. Two new variants split out tasks
that were previously incorrectly routed through ``NovelCommand``:

- ``RefineContract`` — modify an existing contract via the refiner role
  (cheaper-tier; was previously routed to contract_writer at planner-tier).
- ``RefactorIntoExisting`` — refactor existing modules via the refactorer
  role using a temp coordination contract (was previously routed to a
  greenfield contract draft).

The routing economics matter: ``NewContract`` is genuine architectural work
and warrants planner-tier; the other two are cheaper. Conflating them in a
single ``NovelCommand`` variant burned planner-tier dollars on tasks that
should have been routed to cheaper agents.

``NovelCommand`` is preserved as a deprecated alias of ``NewContract`` for
backward compatibility with existing imports; new code should reference
``NewContract`` directly.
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
class NewContract:
    """Architect a new contract from scratch: HarnessManager (novel mode).

    The contract_writer role drafts a brand-new ADC contract under
    ``working_directory``. Planner-tier model required.
    """

    prompt: str = ""
    working_directory: str = ""
    rationale: str = ""


# ADC-IMPLEMENTS: adc-harness-dispatcher-dm-01
@dataclass(frozen=True, slots=True)
class RefineContract:
    """Modify an existing contract: HarnessManager (refine mode).

    The refiner role reads ``target_contract_id``, applies the refinement
    requested in ``prompt``, and emits an updated contract. Cheaper-tier
    model is sufficient because the work is bounded by the existing contract
    scope.

    ``target_contract_id`` MUST be non-empty when this variant is constructed
    by the dispatcher; an empty value indicates the dispatcher could not
    resolve the target and should have routed to ``Query`` instead.
    """

    prompt: str = ""
    target_contract_id: str = ""
    rationale: str = ""


# ADC-IMPLEMENTS: adc-harness-dispatcher-dm-01
@dataclass(frozen=True, slots=True)
class RefactorIntoExisting:
    """Refactor existing modules: HarnessManager (refactor mode).

    The refactorer role creates a TEMPORARY coordination contract that
    references one or more existing component contracts via
    ``target_modules``, runs the harness, and removes the temp contract on
    success. Mixed-tier (planning for the orchestration, routine_coding for
    individual edits).

    ``target_modules`` MUST be non-empty when this variant is constructed by
    the dispatcher; an empty tuple indicates the dispatcher could not
    identify the refactor scope and should have routed to ``Query`` or
    ``NewContract``.
    """

    prompt: str = ""
    target_modules: tuple[str, ...] = ()
    rationale: str = ""


# ADC-IMPLEMENTS: adc-harness-dispatcher-dm-01
RoutedIntent = Union[
    Query,
    RoutineCommand,
    NewContract,
    RefineContract,
    RefactorIntoExisting,
]
"""Coproduct bounding every dispatcher classification."""


ROUTED_INTENT_VARIANTS: tuple[str, ...] = (
    "Query",
    "RoutineCommand",
    "NewContract",
    "RefineContract",
    "RefactorIntoExisting",
)


# Backwards-compat alias: ``NovelCommand`` was the Phase 8.5.6 name for what
# is now ``NewContract``. External callers (and a few internal tests) still
# import it. Keep the alias indefinitely as a re-export so we don't break
# downstream imports; flag as deprecated for new code. The alias is the SAME
# class, so ``isinstance(x, NovelCommand)`` still narrows to ``NewContract``
# and pattern matches like ``case NovelCommand():`` continue to work.
#
# DEPRECATED: prefer ``NewContract`` for all new code. The alias will be
# removed in a future cleanup pass once all imports are migrated.
NovelCommand = NewContract


__all__ = [
    "NewContract",
    "NovelCommand",  # deprecated alias for NewContract
    "Query",
    "RefactorIntoExisting",
    "RefineContract",
    "ROUTED_INTENT_VARIANTS",
    "RoutedIntent",
    "RoutineCommand",
]
