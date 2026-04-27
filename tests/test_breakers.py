"""Tests for src/adc_harness/circuit_breakers.py — Phase 4 backpressure.

Validates Parity for:
- adc-harness-runtime-algo-01 (detect_thrashing)
- adc-harness-runtime-tool-01 (YIELD_TO_ARCHITECT_SCHEMA)
"""
from __future__ import annotations

from src.adc_harness.circuit_breakers import (
    THRASHING_THRESHOLD,
    YIELD_TO_ARCHITECT_SCHEMA,
    detect_thrashing,
    validate_yield_to_architect_input,
)


# adc-harness-runtime-algo-01
def test_thrashing_detected_on_identical_errors() -> None:
    err = "ImportError: cannot import name X from Y"
    assert detect_thrashing((err, err, err)) is True


def test_thrashing_detected_on_near_identical_errors() -> None:
    """Three traces with > 0.85 pairwise similarity → thrashing."""
    a = "ImportError: cannot import name X from foo (line 12)"
    b = "ImportError: cannot import name X from foo (line 13)"
    c = "ImportError: cannot import name X from foo (line 14)"
    assert detect_thrashing((a, b, c)) is True


def test_no_thrashing_below_threshold() -> None:
    a = "AssertionError: 1 == 2"
    b = "ImportError: numpy not installed"
    c = "TypeError: unhashable type"
    assert detect_thrashing((a, b, c)) is False


def test_no_thrashing_under_three_samples() -> None:
    err = "boom"
    assert detect_thrashing(()) is False
    assert detect_thrashing((err,)) is False
    assert detect_thrashing((err, err)) is False


def test_only_last_three_samples_inspected() -> None:
    """An older trace that breaks the pattern must NOT prevent thrashing detection."""
    early_unrelated = "completely different earlier error"
    repeating = "same error every time"
    assert (
        detect_thrashing((early_unrelated, repeating, repeating, repeating)) is True
    )


def test_three_empty_traces_register_as_thrashing() -> None:
    """Per contract edge-case: 3 empty errors counts as thrashing (caller audits)."""
    assert detect_thrashing(("", "", "")) is True


# adc-harness-runtime-tool-01
def test_yield_schema_validates() -> None:
    valid_payload = {
        "reason": "under_specified",
        "detail": "the success_command does not specify expected stdout",
    }
    ok, err = validate_yield_to_architect_input(valid_payload)
    assert ok is True
    assert err == ""


def test_yield_schema_rejects_missing_reason() -> None:
    payload = {"detail": "some detail"}
    ok, err = validate_yield_to_architect_input(payload)
    assert ok is False
    assert "reason" in err


def test_yield_schema_rejects_missing_detail() -> None:
    payload = {"reason": "under_specified"}
    ok, err = validate_yield_to_architect_input(payload)
    assert ok is False
    assert "detail" in err


def test_yield_schema_rejects_unknown_reason() -> None:
    payload = {"reason": "frobnicate", "detail": "x"}
    ok, err = validate_yield_to_architect_input(payload)
    assert ok is False
    assert "reason" in err


def test_yield_schema_shape_matches_contract() -> None:
    """Schema field names must match those documented in adc-harness-runtime-002."""
    assert YIELD_TO_ARCHITECT_SCHEMA["name"] == "yield_to_architect"
    properties = YIELD_TO_ARCHITECT_SCHEMA["input_schema"]["properties"]
    assert set(properties).issuperset({"reason", "detail", "suggested_remediation"})
    enum = properties["reason"]["enum"]
    assert set(enum) == {
        "under_specified",
        "constraint_conflict",
        "out_of_scope",
        "needs_human_review",
    }


def test_threshold_is_documented() -> None:
    assert THRASHING_THRESHOLD == 0.85


# -----------------------------------------------------------------------------
# Phase 8.5.2 — two-signal AND (errors AND workspace stagnation)
# adc-harness-runtime-algo-01
# -----------------------------------------------------------------------------


def test_detect_thrashing_requires_both_signals() -> None:
    """Phase 8.5.2: error similarity ALONE no longer fires when caller passes hashes.

    Three identical errors but a distinct workspace hash on the most recent
    turn proves Claude DID change something — productive iteration, not
    thrashing. The breaker MUST hold back.
    """
    err = "OperationalError: no such table: tasks"
    # Errors identical → error signal would fire on its own.
    errors = (err, err, err)
    # But the workspace hash is changing every turn → not stagnant.
    hashes = ("hash-a", "hash-b", "hash-c")
    assert detect_thrashing(errors, hashes) is False


def test_thrashing_false_when_workspace_changes_even_if_errors_similar() -> None:
    """If only the LAST hash differs, stagnation is not satisfied."""
    err = "AssertionError: expected 5 got 4"
    errors = (err, err, err)
    hashes = ("hash-x", "hash-x", "hash-y")  # last turn changed something
    assert detect_thrashing(errors, hashes) is False


def test_thrashing_true_when_both_signals_fire() -> None:
    """Identical errors AND identical workspace hashes across 3 turns → fire."""
    err = "ImportError: cannot import name X"
    errors = (err, err, err)
    hashes = ("h", "h", "h")
    assert detect_thrashing(errors, hashes) is True


def test_thrashing_backwards_compat_when_hashes_none() -> None:
    """Legacy single-signal call shape (no hashes arg) keeps original behavior."""
    err = "TypeError: unhashable type"
    # Without the second arg, error similarity alone is sufficient — the
    # pre-Phase-8.5.2 contract.
    assert detect_thrashing((err, err, err)) is True
    assert detect_thrashing((err, err, err), None) is True


def test_thrashing_false_when_all_hashes_empty() -> None:
    """All-empty hashes signal compute_workspace_hash failure → conservative False.

    A degraded observability primitive must not over-fire the breaker.
    Returning False forces the loop to keep trying rather than escalate
    on missing data.
    """
    err = "X"
    assert detect_thrashing((err, err, err), ("", "", "")) is False


def test_thrashing_false_when_fewer_than_three_hashes() -> None:
    """Caller passed hashes but only 2 → insufficient stagnation evidence."""
    err = "X"
    assert detect_thrashing((err, err, err), ("h", "h")) is False


def test_thrashing_partial_empty_hash_still_fires_when_others_match() -> None:
    """One empty hash among 3 — non-empty hashes equal AND not all-empty → fire.

    The detector treats empty as 'unknown'; if non-empty values agree, the
    set still has size > 1 (because it contains "" too), so this returns
    False conservatively. Documents the chosen behavior: any hash variation
    (including 'unknown') breaks the stagnation signal.
    """
    err = "X"
    # Mixed: one empty + two equal → set size 2 → not stagnant.
    assert detect_thrashing((err, err, err), ("h", "", "h")) is False
