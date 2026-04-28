"""Refine-mode helpers for HarnessManager.

Implements:
- ADC-IMPLEMENTS: adc-harness-manager-algo-03 (RefineMode)
- ADC-IMPLEMENTS: adc-harness-manager-agent-01 (HarnessManager — refine mode)

Phase 8.5.7: ``refine`` is the third HarnessManager mode (after ``routine``
and ``novel``). It modifies an existing contract via the refiner role
(``roles/refiner.md``).

Why a separate mode (vs reusing ``novel``):
- The refiner reads ONE existing contract and produces an updated version
  of THAT contract. No fresh greenfield drafting.
- The success criterion is "the refined contract still compiles end-to-end"
  — so the bridge is invoked exactly once on the refined output. There is
  no exploratory mutation cycle (the refiner itself owns the mutation).
- Cheap-tier model is sufficient (``complexity: routine_coding``); novel
  mode requires planner-tier.

This module owns the deterministic Python pieces of refine mode:
- ``RefineRequest`` — the payload the dispatcher hands off (parsed from
  ``handoff_to_agent`` instructions).
- ``apply_refinement_baseline`` — pure function that ensures the refined
  contract preserves the parent's ``global_rules`` (the refiner role can
  EDIT the sequence freely but MUST NOT silently strip global rules).

The conversational refiner lives in ``roles/refiner.md``; the tests here
exercise the Python helpers in isolation.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

from .contract_schema import DraftContract, INHERITED_GLOBAL_RULES


@dataclass(frozen=True, slots=True)
class RefineRequest:
    """The payload a refine-mode handoff carries.

    ``target_contract_id`` MUST be non-empty; an empty value indicates the
    dispatcher mis-routed and the manager should surface to the user rather
    than attempt a refinement.

    ``refinement_prompt`` is the verbatim user prompt describing the change
    (e.g., "extend adc-payment-001 to require email verification").
    """

    target_contract_id: str = ""
    refinement_prompt: str = ""
    rationale: str = ""

    @classmethod
    def from_instructions(cls, instructions: dict) -> "RefineRequest":
        """Build a ``RefineRequest`` from the handoff instructions dict.

        Defensive parsing: empty / missing fields produce empty defaults; the
        manager can still validate before invoking the bridge.
        """
        return cls(
            target_contract_id=str(instructions.get("target_contract_id", "")),
            refinement_prompt=str(instructions.get("prompt", "")),
            rationale=str(instructions.get("rationale", "")),
        )


def apply_refinement_baseline(
    parent: DraftContract,
    refined: DraftContract,
) -> DraftContract:
    """Force the refined contract to inherit the parent's global_rules.

    The refiner role can edit ``intent`` and ``sequence`` freely. It MUST NOT
    silently strip inherited global rules (those rules encode invariants the
    Compiler depends on; weakening them mid-refinement is a contract
    violation). This helper restores any inherited rule the refiner dropped
    while leaving the refiner's own additions intact.

    Returns a new ``DraftContract`` with the merged global_rules tuple. The
    sequence and intent are taken from ``refined`` verbatim.
    """
    # Build the parent's required-rule index (case-insensitive substring match
    # so the refiner can paraphrase as long as the keyword survives).
    parent_rules = list(parent.global_rules)
    refined_rules = list(refined.global_rules)

    # Re-add any inherited keyword that the refiner dropped, in parent order.
    inherited_lower = [k.lower() for k in INHERITED_GLOBAL_RULES]
    refined_blob = "\n".join(refined_rules).lower()
    additions: list[str] = []
    for inherited_key, lower_key in zip(INHERITED_GLOBAL_RULES, inherited_lower):
        if lower_key not in refined_blob:
            # Find the parent rule string that carries this keyword and
            # re-insert it verbatim.
            for parent_rule in parent_rules:
                if lower_key in parent_rule.lower():
                    additions.append(parent_rule)
                    break
            else:
                # Parent did not carry it either (validation error upstream);
                # add the canonical phrasing as a fallback.
                additions.append(inherited_key)

    merged = tuple(refined_rules) + tuple(additions)
    return replace(refined, global_rules=merged)


def is_refine_mode(mode: str) -> bool:
    """Predicate used by the loop to gate refine-specific behavior."""
    return mode == "refine"


__all__ = [
    "RefineRequest",
    "apply_refinement_baseline",
    "is_refine_mode",
]
