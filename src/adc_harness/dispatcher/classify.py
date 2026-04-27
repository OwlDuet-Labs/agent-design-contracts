"""Intent classification — pattern-first decision tree.

Implements:
- ADC-IMPLEMENTS: adc-harness-dispatcher-algo-01 (IntentClassification)

The classifier is intentionally rule-based first and LLM-augmented second:
pattern matches are confident, ambiguity defaults to ``Query`` (the
read-only-is-always-safe rule). The function is deterministic — same input
yields the same ``RoutedIntent`` variant. No LLM call lives inside the core
``classify_intent`` function; the dispatcher's role prompt is the layer that
may *confirm* the pattern result, but the core path stays pure.

Decision-tree priority (matches the contract's algorithm exactly):
    1. Query keywords         → ``Query`` (highest priority, read-only is safe)
    2. Explicit contract id   → ``RoutineCommand(target_contract_id=cid)``
    3. Routine keywords + ≥1 known contract → ``RoutineCommand(target_contract_id="")``
    4. Novel keywords         → ``NovelCommand``
    5. Default                → ``Query`` (ambiguous; analyst will ask)

Edge cases (per the contract):
    - Query+Novel overlap → Query wins (priority).
    - Routine+Novel overlap → Novel wins (drafting is reversible).
    - Empty prompt → ``Query``.
"""
from __future__ import annotations

import os
import re
from typing import Iterable

from .discovery import ContractListing
from .intents import NewContract, Query, RoutedIntent, RoutineCommand


# Compiled, case-insensitive keyword regexes (substring/phrase form).
# Each tuple is (pattern, group_label) — group_label seeds the rationale string.
_QUERY_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\baudit\b", re.IGNORECASE), "audit"),
    (re.compile(r"\breview\b", re.IGNORECASE), "review"),
    (re.compile(r"\bexplain\b", re.IGNORECASE), "explain"),
    (re.compile(r"\bdescribe\b", re.IGNORECASE), "describe"),
    (re.compile(r"\bwhat\s+(is|does|are)\b", re.IGNORECASE), "what"),
    (re.compile(r"\bwhere\s+(is|does|are)\b", re.IGNORECASE), "where"),
    (re.compile(r"\bwhy\b", re.IGNORECASE), "why"),
    (re.compile(r"\bhow\s+(does|do)\b", re.IGNORECASE), "how"),
    (re.compile(r"\bfind\b", re.IGNORECASE), "find"),
    (re.compile(r"\bsearch\b", re.IGNORECASE), "search"),
    (re.compile(r"\blook\s+(at|for)\b", re.IGNORECASE), "look"),
    (re.compile(r"\bshow\s+me\b", re.IGNORECASE), "show me"),
    (re.compile(r"\bsummari[sz]e\b", re.IGNORECASE), "summarize"),
    (re.compile(r"\blist\s+(the|all)\b", re.IGNORECASE), "list"),
    (re.compile(r"\binspect\b", re.IGNORECASE), "inspect"),
)

_ROUTINE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\brun\b", re.IGNORECASE), "run"),
    (re.compile(r"\bexecute\b", re.IGNORECASE), "execute"),
    (re.compile(r"\bcompile\s+(the|this)\b", re.IGNORECASE), "compile"),
    (re.compile(r"\bapply\s+(the|this)\b", re.IGNORECASE), "apply"),
    (re.compile(r"\bre-?run\b", re.IGNORECASE), "rerun"),
    (re.compile(r"\bredo\b", re.IGNORECASE), "redo"),
    (re.compile(r"\bdo\s+the\b", re.IGNORECASE), "do the"),
    (re.compile(r"\b(use|invoke)\s+the\s+(existing|already)\b", re.IGNORECASE), "use existing"),
)

_NOVEL_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bbuild\b", re.IGNORECASE), "build"),
    (re.compile(r"\badd\s+(a|an|the)\s+new\b", re.IGNORECASE), "add new"),
    (re.compile(r"\bcreate\s+(a|an|the)\s+new\b", re.IGNORECASE), "create new"),
    (re.compile(r"\bdesign\b", re.IGNORECASE), "design"),
    (re.compile(r"\barchitect\b", re.IGNORECASE), "architect"),
    (re.compile(r"\bdraft\b", re.IGNORECASE), "draft"),
    (re.compile(r"\bscaffold\b", re.IGNORECASE), "scaffold"),
    (re.compile(r"\bimplement\s+(a|an)\s+new\b", re.IGNORECASE), "implement new"),
    (re.compile(r"\bfeature\b", re.IGNORECASE), "feature"),
    (re.compile(r"\bfrom\s+scratch\b", re.IGNORECASE), "from scratch"),
    (re.compile(r"\bi\s+want\s+(to|a)\s+new\b", re.IGNORECASE), "i want new"),
)


def _first_match(prompt: str, table: Iterable[tuple[re.Pattern[str], str]]) -> str:
    """Return the label of the first pattern in ``table`` that matches ``prompt``.

    Empty string means no match.
    """
    for pattern, label in table:
        if pattern.search(prompt):
            return label
    return ""


def _matches_query(prompt: str) -> str:
    return _first_match(prompt, _QUERY_PATTERNS)


def _matches_routine(prompt: str) -> str:
    return _first_match(prompt, _ROUTINE_PATTERNS)


def _matches_novel(prompt: str) -> str:
    return _first_match(prompt, _NOVEL_PATTERNS)


# A simple absolute-or-relative path token extractor.
# Detects substrings that look like file paths the analyst should focus on.
_PATH_RE = re.compile(
    r"(?<!\S)("
    r"/[A-Za-z0-9_\-./]+"     # absolute path
    r"|[A-Za-z0-9_\-]+(?:/[A-Za-z0-9_\-.]+)+"  # relative path with at least one /
    r"|[A-Za-z0-9_\-]+\.[A-Za-z0-9]+"  # bare file with extension (e.g. README.md)
    r")(?!\S)"
)


def _extract_paths(prompt: str) -> tuple[str, ...]:
    """Return file/dir tokens extracted from the prompt (best-effort).

    The Analyst still verifies and resolves paths; this is just a hint
    forwarded in the ``read_paths`` field.
    """
    matches = _PATH_RE.findall(prompt)
    seen: list[str] = []
    for match in matches:
        if match not in seen:
            seen.append(match)
    return tuple(seen)


def _resolve_explicit_contract(
    prompt: str, available: tuple[ContractListing, ...]
) -> ContractListing | None:
    """Return the first ContractListing whose id or title appears in ``prompt``.

    Matching is case-insensitive on the title; the contract id matches verbatim
    (ids are kebab-case-stable). Empty available list → ``None``.
    """
    if not available:
        return None
    lower_prompt = prompt.lower()
    for listing in available:
        if listing.contract_id and listing.contract_id in prompt:
            return listing
        if listing.title and listing.title.lower() in lower_prompt:
            return listing
    return None


# ADC-IMPLEMENTS: adc-harness-dispatcher-algo-01
def classify_intent(
    prompt: str,
    available_contracts: tuple[ContractListing, ...] = (),
    *,
    working_directory: str = "",
) -> RoutedIntent:
    """Classify a user prompt into a ``RoutedIntent`` Coproduct variant.

    Pure function. Deterministic. No I/O. ``working_directory`` defaults to
    ``os.getcwd()`` when an empty string is passed and a NovelCommand is
    produced — so callers running from inside a project root get the right
    default.
    """
    if not prompt:
        return Query(prompt="", read_paths=(), rationale="empty prompt; analyst will request clarification")

    # Pre-compute every signal once.
    query_label = _matches_query(prompt)
    routine_label = _matches_routine(prompt)
    novel_label = _matches_novel(prompt)
    explicit_contract = _resolve_explicit_contract(prompt, available_contracts)

    # 1. Query class — highest priority. Read-only is always safe.
    #    Query+Novel overlap is resolved here in Query's favor.
    if query_label:
        return Query(
            prompt=prompt,
            read_paths=_extract_paths(prompt),
            rationale=f"matched query keyword: {query_label}",
        )

    # 2. Explicit contract id/title in prompt — strongest routine signal.
    if explicit_contract is not None:
        return RoutineCommand(
            prompt=prompt,
            target_contract_id=explicit_contract.contract_id,
            rationale=f"matched existing contract {explicit_contract.contract_id}",
        )

    # 3. Routine+Novel overlap → Novel wins (drafting is reversible).
    # NOTE: ``NewContract`` is the renamed variant; ``NovelCommand`` is a
    # deprecated alias that still resolves to this same class. The rule-based
    # classifier intentionally does NOT distinguish RefineContract or
    # RefactorIntoExisting — those require model judgment over the prompt
    # context (e.g., "refactor X" could mean update an existing module or
    # extract a new abstraction). The LLMDispatcher (Phase 8.5.7) handles
    # the full 5-way classification; this rule-based classifier is the
    # fail-closed fallback.
    if novel_label:
        wd = working_directory or os.getcwd()
        return NewContract(
            prompt=prompt,
            working_directory=wd,
            rationale=f"matched novel keyword: {novel_label}",
        )

    # 4. Routine keyword without explicit contract id → manager list-and-disambiguate.
    if routine_label and len(available_contracts) > 0:
        return RoutineCommand(
            prompt=prompt,
            target_contract_id="",
            rationale=f"matched routine keyword without explicit contract id: {routine_label}",
        )

    # 5. Default: ambiguous → Query.
    return Query(
        prompt=prompt,
        read_paths=_extract_paths(prompt),
        rationale="ambiguous; defaulted to read-only analyst",
    )


__all__ = ["classify_intent"]
