"""Tests for src/adc_harness/manager/triage.py.

Validates Parity for:
- adc-harness-manager-algo-02 (EscalationTriage)
"""
from __future__ import annotations

from src.adc_harness.domain import Escalation
from src.adc_harness.manager.triage import triage_escalation


def _esc(reasoning: str) -> Escalation:
    return Escalation(
        step_id="01_step",
        reason="explicit_yield:misc",
        accumulated_trace=reasoning,
    )


def test_deprecated_dependency_triggers_mutation() -> None:
    result = triage_escalation(_esc("foobar was removed in version 2.0"))
    assert result.category == "deprecated_dependency"
    assert result.next_action == "mutate_contract"
    assert result.consumes_budget is True


def test_missing_requirement_triggers_precondition() -> None:
    result = triage_escalation(_esc("undefined function `frobnicate` cannot find it"))
    assert result.category == "missing_requirement"
    assert result.next_action == "mutate_contract"
    assert result.consumes_budget is True


def test_ambiguous_constraint_surfaces_to_human() -> None:
    result = triage_escalation(_esc("the spec is ambiguous about the expected return type"))
    assert result.category == "ambiguous_constraint"
    assert result.next_action == "surface_to_human"
    assert result.consumes_budget is False


def test_under_specified_phrase_matches_ambiguous() -> None:
    result = triage_escalation(_esc("this step is under-specified"))
    assert result.category == "ambiguous_constraint"
    assert result.next_action == "surface_to_human"


def test_architectural_conflict_surfaces_to_human() -> None:
    result = triage_escalation(_esc("the design requires asyncio which violates global_rules"))
    assert result.category == "architectural_conflict"
    assert result.next_action == "surface_to_human"
    assert result.consumes_budget is False


def test_unknown_category_surfaces_with_tag() -> None:
    result = triage_escalation(_esc("just some random worker output without keywords"))
    assert result.category == "unknown"
    assert result.next_action == "surface_to_human"
    assert result.consumes_budget is False


def test_first_match_wins_deprecated_over_ambiguous() -> None:
    """When multiple regexes match, the first table row wins."""
    # 'removed in version' (deprecated) AND 'ambiguous' (ambiguous_constraint).
    result = triage_escalation(_esc("the API was removed in version 3.0; the docs are ambiguous"))
    assert result.category == "deprecated_dependency"


def test_first_match_wins_missing_over_ambiguous() -> None:
    result = triage_escalation(
        _esc("undefined symbol foo; the spec is ambiguous about replacements")
    )
    assert result.category == "missing_requirement"


def test_case_insensitive_matching() -> None:
    result = triage_escalation(_esc("DEPRECATED in version 1.0"))
    assert result.category == "deprecated_dependency"
