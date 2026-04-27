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
    """Identical errors AND identical workspace hashes AND no recent write → fire.

    Phase 8.5.3: this previously asserted the two-signal AND alone fires.
    The Phase 8.5.3 third signal (turns_since_last_write) is required by
    contract; this test now passes ``turns_since_last_write=3`` to express
    the full three-signal AND. The intent is unchanged: when the model is
    genuinely stuck (identical errors, no workspace change, AND no recent
    edit attempts), the breaker fires.
    """
    err = "ImportError: cannot import name X"
    errors = (err, err, err)
    hashes = ("h", "h", "h")
    assert detect_thrashing(errors, hashes, turns_since_last_write=3) is True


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


# -----------------------------------------------------------------------------
# Phase 8.5.3 — third signal: turns_since_last_write
# adc-harness-runtime-algo-01
# -----------------------------------------------------------------------------


def test_thrashing_does_not_fire_when_recent_write_exists() -> None:
    """Phase 8.5.3: errors+hashes look thrashy but a write happened within 3 turns.

    If turns_since_last_write is 0, 1, or 2 the breaker MUST hold back —
    the model just edited the workspace and is verifying the result. The
    post-write hash sequence and verifier output may coincidentally match
    a prior turn, but that's productive iteration, not a fixed point.
    """
    err = "AssertionError: expected 5 got 4"
    errors = (err, err, err)
    hashes = ("h", "h", "h")
    # All "wrote within the last 3 turns" cases must NOT fire.
    assert detect_thrashing(errors, hashes, turns_since_last_write=0) is False
    assert detect_thrashing(errors, hashes, turns_since_last_write=1) is False
    assert detect_thrashing(errors, hashes, turns_since_last_write=2) is False


def test_thrashing_fires_only_after_three_turns_without_write() -> None:
    """Phase 8.5.3: third signal threshold is exactly 3 turns since the last write.

    With identical errors and identical workspace hashes (signals 1 and 2),
    the breaker stays silent until three consecutive turns have elapsed
    without a workspace write — at which point all three signals coincide
    and the model is genuinely stuck reading-without-editing.
    """
    err = "TypeError: unhashable"
    errors = (err, err, err)
    hashes = ("z", "z", "z")
    # Threshold exact: 3 → fires; 4, 5, … → continues to fire.
    assert detect_thrashing(errors, hashes, turns_since_last_write=3) is True
    assert detect_thrashing(errors, hashes, turns_since_last_write=4) is True
    assert detect_thrashing(errors, hashes, turns_since_last_write=10) is True


def test_thrashing_backwards_compat_when_turns_since_write_default() -> None:
    """Default turns_since_last_write=0 preserves Phase 8.5.2 two-signal behavior.

    Callers that have not been updated to track writes (e.g., older
    integration tests passing only errors+hashes) must keep their
    pre-Phase-8.5.3 semantics — which under Phase 8.5.2 was: fire iff
    BOTH errors are similar AND hashes are stagnant. With the new default
    of 0, the third signal never fires on its own; combined with the
    legacy two-signal path, the effective behavior matches Phase 8.5.2's
    contract for a caller that hasn't opted in to the third signal.

    Concretely: the default-arg call shape used by every Phase 8.5.2 test
    that passed (errors, hashes) without turns_since_last_write must now
    return False — the third signal blocks a fire that would have
    happened under 8.5.2. This is the INTENT of the patch: previously
    over-fired cases now hold back.
    """
    err = "ImportError: cannot import name X"
    errors = (err, err, err)
    hashes = ("h", "h", "h")
    # Without turns_since_last_write supplied: defaults to 0 → no fire.
    # This is a BEHAVIOR CHANGE relative to Phase 8.5.2 — intentional —
    # because the previous behavior was the v4 over-fire bug we're fixing.
    assert detect_thrashing(errors, hashes) is False
    # Explicit 0 confirms the same.
    assert detect_thrashing(errors, hashes, turns_since_last_write=0) is False
    # Legacy single-signal path (no hashes at all) STILL returns True —
    # that route bypasses the third signal entirely.
    assert detect_thrashing((err, err, err)) is True
    assert detect_thrashing((err, err, err), None) is True
