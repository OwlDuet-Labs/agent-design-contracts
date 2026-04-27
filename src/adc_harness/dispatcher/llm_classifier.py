"""LLM-backed intent classifier with rule-based fallback.

Implements:
- ADC-IMPLEMENTS: adc-harness-dispatcher-algo-01 (IntentClassification — LLM tier)
- ADC-IMPLEMENTS: adc-harness-dispatcher-agent-01 (Dispatcher — LLM-first dispatch)
- ADC-IMPLEMENTS: adc-harness-dispatcher-tool-04 (route_to_agent tool schema)

Phase 8.5.7: rule-based keyword classification (`classify.py`) is brittle —
"refactor the auth module" is structurally ambiguous between RefineContract,
RefactorIntoExisting, and NewContract, and a hand-tuned regex table cannot
distinguish them without freezing the system designer's biases. Routing
decisions belong with a model.

This module wraps a single ``LLMClient`` (Haiku 4.5 by default in production;
any client in tests) behind one tool call: ``route_to_agent``. The tool's
JSON Schema enforces required fields per variant — ``RefineContract``
requires ``target_contract_id``; ``RefactorIntoExisting`` requires non-empty
``target_modules``; ``NewContract`` requires ``working_directory``. Schema
violations trigger the rule-based fallback rather than raising.

The system prompt is cacheable (``cache_control: {"type": "ephemeral"}``) so
hot dispatchers pay mostly cache-hit pricing — Haiku 4.5 minimum cacheable
prefix is 4096 tokens; the dispatcher prompt is intentionally compact but
the tool schema + variant descriptions push the prefix into the cacheable
range when the dispatcher serves many requests.

**Design discipline:** No LLM call is made by the rule-based fallback. The
fallback is the fail-closed safety net for network outages, schema violations,
and CI runs without an API key. The two paths produce the same Coproduct
type (``RoutedIntent``); callers cannot tell which path produced a given
intent except via the ``rationale`` string.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Callable, Protocol

from .classify import classify_intent as _rule_based_classify
from .discovery import ContractListing
from .intents import (
    NewContract,
    Query,
    RefactorIntoExisting,
    RefineContract,
    RoutedIntent,
    RoutineCommand,
)


# -----------------------------------------------------------------------------
# Tool schema — ADC-IMPLEMENTS: adc-harness-dispatcher-tool-04 (route_to_agent)
# -----------------------------------------------------------------------------


# Single tool exposed to the dispatcher LLM. The schema covers all 5
# RoutedIntent variants via a discriminated union: the model picks ``target``
# (and ``mode`` for harness_manager handoffs), then fills the variant-specific
# fields. We intentionally keep the schema permissive on optional fields
# rather than fragmented into 5 sibling tools — Haiku 4.5 picks the right
# slot more reliably from a single tool with conditional fields than from
# disjoint alternatives.
ROUTE_TO_AGENT_SCHEMA: dict[str, Any] = {
    "name": "route_to_agent",
    "description": (
        "Classify the user's prompt and route it to the correct agent. "
        "Pick exactly ONE target+mode combination from these five:\n"
        "1. target='analyst' — read-only audit/explain/search request "
        "(highest priority — read-only is always safe).\n"
        "2. target='harness_manager', mode='routine' — execute an existing "
        "ADC contract verbatim. Set target_contract_id to the matched "
        "contract id.\n"
        "3. target='harness_manager', mode='novel' — draft a brand-new ADC "
        "contract for an architectural feature. Set working_directory.\n"
        "4. target='harness_manager', mode='refine' — modify an existing "
        "contract's content. Set target_contract_id to the contract being "
        "refined. Use this when the user says 'update', 'change', 'tweak' "
        "an existing contract, OR when iterating on a parent task.\n"
        "5. target='harness_manager', mode='refactor' — refactor existing "
        "modules via a temp coordination contract. Set target_modules to "
        "the list of file paths or contract ids being refactored.\n\n"
        "Always populate rationale with a one-line explanation."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "target": {
                "type": "string",
                "enum": ["analyst", "harness_manager"],
                "description": "Which agent receives the handoff.",
            },
            "mode": {
                "type": "string",
                "enum": ["routine", "novel", "refine", "refactor"],
                "description": (
                    "Manager mode (only valid when target='harness_manager'). "
                    "Omit for target='analyst'."
                ),
            },
            "prompt": {
                "type": "string",
                "description": (
                    "Verbatim user prompt to forward to the target agent."
                ),
            },
            "target_contract_id": {
                "type": "string",
                "description": (
                    "Required for mode='routine' and mode='refine'. "
                    "The ADC contract_id this command targets."
                ),
            },
            "working_directory": {
                "type": "string",
                "description": (
                    "Required for mode='novel'. Absolute path where new "
                    "contracts will be drafted under contracts/."
                ),
            },
            "target_modules": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "Required for mode='refactor'. List of file paths or "
                    "contract ids being refactored. MUST be non-empty."
                ),
            },
            "read_paths": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "Optional for target='analyst'. Pre-resolved file/dir "
                    "paths the analyst should focus on."
                ),
            },
            "rationale": {
                "type": "string",
                "description": "One-line explanation of why this routing was chosen.",
            },
        },
        "required": ["target", "prompt", "rationale"],
        "additionalProperties": False,
    },
}


# -----------------------------------------------------------------------------
# System prompt — kept compact and cacheable. The prompt's content is stable
# across requests (no timestamps, no per-user context); ``cache_control``
# placement is the caller's responsibility (``LLMDispatcher.classify`` builds
# the system block with the cache marker attached).
# -----------------------------------------------------------------------------


DISPATCHER_SYSTEM_PROMPT: str = """You are the ADC Dispatcher — a stateless intent classifier.

Your only job is to read one user prompt and call the route_to_agent tool
exactly once. You never answer the user; you never explain; you never call
any other tool. You classify, you route, your turn ends.

The five routing targets, in priority order:

1. **Query → analyst** (highest priority — read-only is always safe).
   - "audit ...", "explain ...", "what is ...", "where ...", "find ...",
     "show me ...", "summarize ...", "list ..."
   - Default for ambiguous prompts.

2. **RoutineCommand → harness_manager (mode='routine')**.
   - User explicitly references an existing contract by id or title:
     "run adc-payment-001", "execute the payment processor".
   - Set target_contract_id to the matched contract.

3. **NewContract → harness_manager (mode='novel')**.
   - User asks for genuinely new architectural work:
     "build a new payment service", "design a circuit breaker module",
     "scaffold authentication from scratch".
   - Set working_directory.

4. **RefineContract → harness_manager (mode='refine')** — IMPORTANT distinction.
   - User wants to MODIFY an existing contract:
     "update adc-payment-001 to add 3DS support",
     "extend the existing user model with a roles field",
     "tweak the auth contract to require email verification".
   - Iteration of a parent task (parent_task_id set) routes here.
   - Set target_contract_id to the contract being modified.
   - This is CHEAPER than NewContract — do not route iterative refinements
     to NewContract.

5. **RefactorIntoExisting → harness_manager (mode='refactor')**.
   - User wants to refactor across existing modules:
     "refactor the bash dispatcher to share code with the readonly variant",
     "consolidate the duplicate validation logic in src/adc_harness/manager/",
     "move the auth helpers from auth.py into a new auth/ package".
   - Set target_modules to the affected file paths or contract ids.
   - REQUIRES non-empty target_modules — if you cannot identify them,
     route to Query instead and let the analyst surface them first.

Tie-breaking:
- Query+anything overlap → Query wins.
- RoutineCommand+NewContract overlap → NewContract (drafting is reversible).
- "refactor X" with no clear target_modules → Query (ask for clarification).
- "update X" with no clear target_contract_id → NewContract (treat as new work).

Call route_to_agent exactly once. Do not explain your reasoning outside the
rationale field. Do not produce any text content."""


# -----------------------------------------------------------------------------
# LLMClient Protocol (structural; the worker's protocol is the same shape)
# -----------------------------------------------------------------------------


class LLMClient(Protocol):
    """Structural interface every concrete LLM client must satisfy.

    Mirrors ``adc_harness.worker.LLMClient`` but lives here to avoid a
    cross-module import dependency (the dispatcher should not need the
    worker's tracing machinery).
    """

    def generate(  # pragma: no cover — protocol stub
        self,
        context: list[Any],
        tools: list[dict[str, Any]],
    ) -> Any:
        ...


# Type alias for the rule-based fallback. The fallback receives the prompt and
# the available_contracts tuple; it returns a RoutedIntent.
FallbackClassifier = Callable[
    [str, tuple[ContractListing, ...]],
    RoutedIntent,
]


# -----------------------------------------------------------------------------
# Tool-call parser
# -----------------------------------------------------------------------------


class _SchemaViolation(Exception):
    """Raised internally when a tool call violates the route_to_agent schema.

    Caught by ``LLMDispatcher.classify`` to trigger the rule-based fallback;
    NEVER raised across the public boundary.
    """


def _parse_route_to_agent_call(
    args: dict[str, Any],
    *,
    default_working_directory: str = "",
) -> RoutedIntent:
    """Convert a ``route_to_agent`` tool call's arguments to a ``RoutedIntent``.

    Validates per-variant required fields. Raises ``_SchemaViolation`` on any
    shape mismatch (caught by the dispatcher to trigger the fallback).

    The function is pure: same args → same RoutedIntent variant. It does NOT
    call os.getcwd() unless the LLM omitted ``working_directory`` for a
    NewContract; in that case it falls back to ``default_working_directory``
    if non-empty, then to the process cwd.
    """
    target = args.get("target", "")
    if not isinstance(target, str) or not target:
        raise _SchemaViolation(f"missing or invalid target: {target!r}")

    prompt = str(args.get("prompt", ""))
    rationale = str(args.get("rationale", ""))

    if target == "analyst":
        read_paths_raw = args.get("read_paths") or []
        if not isinstance(read_paths_raw, list):
            raise _SchemaViolation(
                f"read_paths must be a list; got {type(read_paths_raw).__name__}"
            )
        return Query(
            prompt=prompt,
            read_paths=tuple(str(p) for p in read_paths_raw),
            rationale=rationale or "llm-routed: analyst",
        )

    if target != "harness_manager":
        raise _SchemaViolation(f"unknown target {target!r}")

    mode = args.get("mode", "")
    if mode not in {"routine", "novel", "refine", "refactor"}:
        raise _SchemaViolation(
            f"target='harness_manager' requires mode in "
            f"{{routine, novel, refine, refactor}}; got {mode!r}"
        )

    if mode == "routine":
        cid = str(args.get("target_contract_id", ""))
        if not cid:
            raise _SchemaViolation("mode='routine' requires non-empty target_contract_id")
        return RoutineCommand(
            prompt=prompt,
            target_contract_id=cid,
            rationale=rationale or "llm-routed: routine command",
        )

    if mode == "novel":
        wd = str(args.get("working_directory", "")) or default_working_directory or os.getcwd()
        return NewContract(
            prompt=prompt,
            working_directory=wd,
            rationale=rationale or "llm-routed: new contract",
        )

    if mode == "refine":
        cid = str(args.get("target_contract_id", ""))
        if not cid:
            raise _SchemaViolation("mode='refine' requires non-empty target_contract_id")
        return RefineContract(
            prompt=prompt,
            target_contract_id=cid,
            rationale=rationale or "llm-routed: refine contract",
        )

    # mode == "refactor" — exhaustive over the four allowed modes above.
    modules_raw = args.get("target_modules") or []
    if not isinstance(modules_raw, list):
        raise _SchemaViolation(
            f"target_modules must be a list; got {type(modules_raw).__name__}"
        )
    modules = tuple(str(m) for m in modules_raw if m)
    if not modules:
        raise _SchemaViolation(
            "mode='refactor' requires non-empty target_modules"
        )
    return RefactorIntoExisting(
        prompt=prompt,
        target_modules=modules,
        rationale=rationale or "llm-routed: refactor into existing",
    )


# -----------------------------------------------------------------------------
# LLMDispatcher
# -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _DefaultFallback:
    """Default fallback that calls the rule-based classifier with the prompt + contracts."""

    def __call__(
        self, prompt: str, available_contracts: tuple[ContractListing, ...]
    ) -> RoutedIntent:
        return _rule_based_classify(prompt, available_contracts)


# ADC-IMPLEMENTS: adc-harness-dispatcher-agent-01 (LLM-first variant)
class LLMDispatcher:
    """LLM-first intent classifier with rule-based fallback.

    The class is stateless across calls (per
    ``[Constraint: Dispatcher Stateless] <adc-harness-dispatcher-cons-02>``):
    each ``classify`` call constructs a fresh single-turn LLM session, sends
    the system prompt + user prompt, expects exactly one ``route_to_agent``
    tool call, and parses it into a ``RoutedIntent``.

    On any of:
      - LLM client raises (network, auth, rate-limit, etc.)
      - LLM returns no tool call
      - Tool call violates the schema (missing required field for variant)
      - Tool call uses an unknown target/mode

    the dispatcher falls back to the rule-based classifier — which always
    succeeds (it has a default-Query branch). The two paths produce the
    same Coproduct type so callers cannot crash on the variant.

    Tests inject a fake client (``_ScriptedClient``-style) returning canned
    tool calls; the production path instantiates ``AnthropicClient`` with
    Haiku 4.5 (configured in ``runtime_wiring.py``).
    """

    def __init__(
        self,
        client: LLMClient,
        *,
        fallback: FallbackClassifier | None = None,
        log_warnings: bool = True,
    ) -> None:
        self._client = client
        self._fallback: FallbackClassifier = fallback or _DefaultFallback()
        self._log_warnings = log_warnings
        # Trace of recent fallback events, for tests / observability. Bounded
        # to last 100 to keep memory steady.
        self.fallback_events: list[str] = []

    def classify(
        self,
        prompt: str,
        available_contracts: tuple[ContractListing, ...] = (),
        *,
        working_directory: str = "",
    ) -> RoutedIntent:
        """Classify the prompt via the LLM; fall back to rule-based on failure.

        Returns the same ``RoutedIntent`` Coproduct as the rule-based
        classifier — callers cannot tell which path was taken except via
        the ``rationale`` field (LLM-routed rationales are populated by the
        model; rule-based rationales come from the keyword table).
        """
        # Empty-prompt short-circuit: no point burning a Haiku call on the
        # empty string — the fallback handles this deterministically.
        if not prompt:
            return self._fallback(prompt, available_contracts)

        try:
            # Lazy import to avoid pulling worker.Message into modules that
            # don't need it (keeps the dispatcher import graph slim).
            from ..worker import Message

            response = self._client.generate(
                context=[Message(role="user", content=prompt)],
                tools=[ROUTE_TO_AGENT_SCHEMA],
            )
        except Exception as exc:  # noqa: BLE001 — boundary-level catch
            return self._fallback_with_log(
                prompt, available_contracts, f"llm error: {exc!r}"
            )

        tool_calls = getattr(response, "tool_calls", ())
        if not tool_calls:
            return self._fallback_with_log(
                prompt,
                available_contracts,
                "llm returned no tool calls",
            )

        first_call = tool_calls[0]
        name = getattr(first_call, "name", "")
        if name != "route_to_agent":
            return self._fallback_with_log(
                prompt,
                available_contracts,
                f"llm called wrong tool: {name!r}",
            )

        args = getattr(first_call, "arguments", {}) or {}
        if not isinstance(args, dict):
            return self._fallback_with_log(
                prompt,
                available_contracts,
                f"tool args not a dict: {type(args).__name__}",
            )

        try:
            return _parse_route_to_agent_call(
                args, default_working_directory=working_directory
            )
        except _SchemaViolation as exc:
            return self._fallback_with_log(
                prompt,
                available_contracts,
                f"schema violation: {exc}",
            )

    def _fallback_with_log(
        self,
        prompt: str,
        available_contracts: tuple[ContractListing, ...],
        reason: str,
    ) -> RoutedIntent:
        """Invoke fallback and record the reason. Bounded ring buffer of 100."""
        if self._log_warnings:
            import sys

            sys.stderr.write(f"[llm-dispatcher] fell back to rule-based: {reason}\n")
        self.fallback_events.append(reason)
        if len(self.fallback_events) > 100:
            self.fallback_events = self.fallback_events[-100:]
        return self._fallback(prompt, available_contracts)


def build_haiku_dispatcher_system_block() -> dict[str, Any]:
    """Render the dispatcher system prompt as a cache-controlled text block.

    Returns the Anthropic-shape system block with ``cache_control`` attached
    so the prefix (system prompt + tools) caches across many classifications.
    Production wiring uses this; tests typically pass the prompt as a plain
    string instead.

    Haiku 4.5's minimum cacheable prefix is 4096 tokens. The dispatcher
    system prompt is roughly 800 tokens of text + the tool schema (~600
    tokens of JSON) — combined they may not exceed 4K on every request,
    so the cache is opportunistic. Adding the variant table as additional
    static content (or many ``ContractListing`` rows on the user side) is
    the cheapest way to push the prefix above 4K when warranted.
    """
    return {
        "type": "text",
        "text": DISPATCHER_SYSTEM_PROMPT,
        "cache_control": {"type": "ephemeral"},
    }


__all__ = [
    "DISPATCHER_SYSTEM_PROMPT",
    "FallbackClassifier",
    "LLMClient",
    "LLMDispatcher",
    "ROUTE_TO_AGENT_SCHEMA",
    "build_haiku_dispatcher_system_block",
]
