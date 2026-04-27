"""handoff_to_agent — synchronous control-transfer primitive.

Implements:
- ADC-IMPLEMENTS: adc-harness-dispatcher-tool-01 (handoff_to_agent)

The dispatcher's *sole* tool. Validates the target string, validates the
instructions payload, then delegates to the active runtime adapter's
``handoff`` method (the adapter is the implementation; this module is the
runtime-agnostic dispatcher).

The function returns ``None`` because control is transferred, not borrowed:
once ``handoff_to_agent`` is invoked the calling agent's turn is over.
The adapter runs the target profile to completion, but the *dispatcher's*
session does not resume after the target returns.
"""
from __future__ import annotations

import json
from typing import Any, Callable

from .intents import RoutedIntent


_VALID_TARGETS: frozenset[str] = frozenset({"analyst", "harness_manager"})
# Phase 8.5.7: HarnessManager now supports four modes:
# - "routine"  → execute existing contract verbatim (cheap-tier)
# - "novel"    → draft a brand-new contract via contract_writer (planner-tier)
# - "refine"   → modify existing contract via refiner (cheap-tier)
# - "refactor" → temp-contract-driven refactor via refactorer (mixed-tier)
_VALID_MANAGER_MODES: frozenset[str] = frozenset(
    {"routine", "novel", "refine", "refactor"}
)


class HandoffTargetError(ValueError):
    """Raised when ``target`` is not in the valid set."""


class HandoffInstructionsError(ValueError):
    """Raised when ``instructions`` is not a JSON-serializable dict, or
    is missing required keys for the chosen target.
    """


# Module-level adapter sink: runtime adapters register their handoff dispatcher
# here. The default dispatcher raises — adapters must opt in explicitly.
_ADAPTER_HANDOFF: Callable[[str, dict[str, Any]], None] | None = None


def register_adapter_handoff(handler: Callable[[str, dict[str, Any]], None] | None) -> None:
    """Install the adapter-side handoff dispatcher.

    Pass ``None`` to clear the registration (used in tests). Registration is
    process-global; only one adapter is active per dispatcher process, which
    matches the synchronous-DAG discipline.
    """
    global _ADAPTER_HANDOFF
    _ADAPTER_HANDOFF = handler


def _validate_target(target: str) -> None:
    if not isinstance(target, str):
        raise HandoffTargetError(
            f"handoff_to_agent: target must be a string; got {type(target).__name__}"
        )
    if target not in _VALID_TARGETS:
        raise HandoffTargetError(
            f"handoff_to_agent: unknown target {target!r}; "
            f"expected one of {sorted(_VALID_TARGETS)}"
        )


def _validate_instructions(target: str, instructions: Any) -> None:
    if not isinstance(instructions, dict):
        raise HandoffInstructionsError(
            "handoff_to_agent: instructions must be a JSON-serializable dict; "
            f"got {type(instructions).__name__}"
        )
    # JSON-serializability: free-text instructions are forbidden.
    try:
        json.dumps(instructions)
    except (TypeError, ValueError) as exc:
        raise HandoffInstructionsError(
            f"handoff_to_agent: instructions are not JSON-serializable: {exc}"
        ) from exc

    if target == "harness_manager":
        mode = instructions.get("mode", "")
        if mode not in _VALID_MANAGER_MODES:
            raise HandoffInstructionsError(
                "handoff_to_agent: target='harness_manager' requires "
                f"instructions['mode'] in {sorted(_VALID_MANAGER_MODES)}; got {mode!r}"
            )


# ADC-IMPLEMENTS: adc-harness-dispatcher-tool-01
def handoff_to_agent(target: str, instructions: dict[str, Any]) -> None:
    """Synchronously transfer control from the dispatcher to the named target.

    Validates both arguments, then delegates to the registered adapter handler.
    Returns ``None`` — control is transferred, not borrowed. From the
    dispatcher's perspective the call is the last action of its turn.
    """
    _validate_target(target)
    _validate_instructions(target, instructions)
    if _ADAPTER_HANDOFF is None:
        # No adapter registered — this is a programming error (the dispatcher
        # cannot do its job without one). We surface it loudly per the
        # fail-not-fallback discipline.
        raise RuntimeError(
            "handoff_to_agent: no runtime adapter is registered. "
            "Call register_adapter_handoff(handler) at adapter init time."
        )
    _ADAPTER_HANDOFF(target, instructions)
    return None


def build_instructions_for(intent: RoutedIntent) -> tuple[str, dict[str, Any]]:
    """Map a ``RoutedIntent`` variant to ``(target, instructions)``.

    The dispatcher's terminal action: classify, then build, then handoff.
    Exhaustive ``match`` — every variant emits a payload. Missing variants
    are caught by ``[Tool: MatchExhaustivenessChecker] <adc-harness-runtime-tool-03>``.
    """
    from .intents import (  # local import to avoid cycle
        NewContract,
        Query,
        RefactorIntoExisting,
        RefineContract,
        RoutineCommand,
    )

    match intent:
        case Query(prompt=p, read_paths=paths, rationale=r):
            return "analyst", {"prompt": p, "read_paths": list(paths), "rationale": r}
        case RoutineCommand(prompt=p, target_contract_id=cid, rationale=r):
            return "harness_manager", {
                "mode": "routine",
                "prompt": p,
                "target_contract_id": cid,
                "rationale": r,
            }
        case NewContract(prompt=p, working_directory=wd, rationale=r):
            return "harness_manager", {
                "mode": "novel",
                "prompt": p,
                "working_directory": wd,
                "rationale": r,
            }
        case RefineContract(prompt=p, target_contract_id=cid, rationale=r):
            return "harness_manager", {
                "mode": "refine",
                "prompt": p,
                "target_contract_id": cid,
                "rationale": r,
            }
        case RefactorIntoExisting(prompt=p, target_modules=mods, rationale=r):
            return "harness_manager", {
                "mode": "refactor",
                "prompt": p,
                "target_modules": list(mods),
                "rationale": r,
            }
        case _:
            raise TypeError(
                f"build_instructions_for: unhandled RoutedIntent variant {type(intent).__name__}"
            )


__all__ = [
    "HandoffInstructionsError",
    "HandoffTargetError",
    "build_instructions_for",
    "handoff_to_agent",
    "register_adapter_handoff",
]
