"""Dispatcher agent — stateless intent classifier.

Implements:
- ADC-IMPLEMENTS: adc-harness-dispatcher-agent-01 (Dispatcher)
- ADC-IMPLEMENTS: adc-harness-dispatcher-cons-02  (Dispatcher Stateless)

The Dispatcher is the triage gateway every user prompt enters. Stateless,
single-tool (``handoff_to_agent``), cheapest model tier. The Python helper
exposed here drives the deterministic core of that agent: classify the
prompt, build a structured handoff payload, invoke the registered adapter's
handoff. The role-prompt (``roles/dispatcher.md``, written elsewhere) is
the layer that wraps the LLM session around this helper.
"""
from __future__ import annotations

from dataclasses import dataclass

from .classify import classify_intent
from .discovery import ContractListing
from .handoff import build_instructions_for, handoff_to_agent
from .intents import RoutedIntent


@dataclass(frozen=True, slots=True)
class DispatchRecord:
    """Structured trace record emitted by ``dispatch``.

    Adapters can persist these for audit log; tests assert on them.
    """

    intent_variant: str = ""
    target: str = ""
    rationale: str = ""
    instructions: tuple[tuple[str, str], ...] = ()


# ADC-IMPLEMENTS: adc-harness-dispatcher-agent-01
def dispatch(
    user_prompt: str,
    available_contracts: tuple[ContractListing, ...] = (),
    *,
    working_directory: str = "",
) -> DispatchRecord:
    """Classify ``user_prompt`` and synchronously hand off to the target agent.

    Stateless: every call constructs a fresh classification. The function
    returns a ``DispatchRecord`` for trace purposes, but the actual control
    transfer happens inside ``handoff_to_agent`` (which calls the registered
    adapter). The dispatcher's session is over the moment ``handoff_to_agent``
    returns — the record is informational only.
    """
    intent: RoutedIntent = classify_intent(
        user_prompt,
        available_contracts,
        working_directory=working_directory,
    )
    target, instructions = build_instructions_for(intent)
    handoff_to_agent(target, instructions)
    # Build a stable, hashable trace summary for the record.
    flat = tuple(sorted((str(k), str(v)) for k, v in instructions.items()))
    return DispatchRecord(
        intent_variant=type(intent).__name__,
        target=target,
        rationale=getattr(intent, "rationale", ""),
        instructions=flat,
    )


__all__ = ["DispatchRecord", "dispatch"]
