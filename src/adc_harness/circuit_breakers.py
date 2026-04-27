"""Circuit breakers and backpressure for the harness worker.

Implements:
- ADC-IMPLEMENTS: adc-harness-runtime-algo-01  (detect_thrashing)
- ADC-IMPLEMENTS: adc-harness-runtime-tool-01  (yield_to_architect schema)
"""
from __future__ import annotations

from typing import Any


THRASHING_THRESHOLD: float = 0.85
"""Minimum pairwise similarity ratio for the last three traces to count as thrashing.

Per ``[Algorithm: detect_thrashing] <adc-harness-runtime-algo-01>`` — empirically
real progress changes at least ~15% of trace text; below that delta the worker
is making cosmetic edits without resolving the underlying type mismatch.
"""


def _levenshtein(a: str, b: str) -> int:
    """Pure-Python Levenshtein distance.

    Iterative two-row DP to keep memory linear in ``min(len(a), len(b))``.
    """
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    if len(a) < len(b):
        a, b = b, a
    previous = list(range(len(b) + 1))
    current = [0] * (len(b) + 1)
    for i, ca in enumerate(a, start=1):
        current[0] = i
        for j, cb in enumerate(b, start=1):
            cost = 0 if ca == cb else 1
            current[j] = min(
                previous[j] + 1,        # deletion
                current[j - 1] + 1,     # insertion
                previous[j - 1] + cost, # substitution
            )
        previous, current = current, previous
    return previous[len(b)]


def _ratio(a: str, b: str) -> float:
    """Similarity ratio in [0, 1]: ``1 - levenshtein(a, b) / max(len(a), len(b))``.

    Two empty strings are treated as identical (ratio = 1.0). This matches the
    edge-case note in the contract: "3 empty errors in a row implies the
    success_command silently succeeded and was misclassified — caller MUST audit."
    """
    if not a and not b:
        return 1.0
    longest = max(len(a), len(b))
    if longest == 0:
        return 1.0
    return 1.0 - (_levenshtein(a, b) / longest)


# ADC-IMPLEMENTS: adc-harness-runtime-algo-01
def detect_thrashing(
    recent_errors: tuple[str, ...],
    recent_workspace_hashes: tuple[str, ...] | None = None,
    turns_since_last_write: int = 0,
) -> bool:
    """Return ``True`` iff the last three turns show error similarity, workspace stagnation, AND no recent writes.

    Phase 8.5.3 three-signal AND (extends Phase 8.5.2):

    1. **Error similarity** (existing): pairwise Levenshtein-derived similarity
       of the last 3 error traces is > 0.85.
    2. **Workspace stagnation** (existing): the last 3 workspace content hashes
       are all equal — i.e., the worker's tool calls produced no NET file
       change across those turns.
    3. **No recent writes** (new): the worker has not written to the workspace
       for at least 3 consecutive turns (``turns_since_last_write >= 3``).

    All three signals must fire to declare thrashing. Rationale for adding
    signal 3: signals 1+2 alone over-fire on **productive verification loops**.
    Concrete example from the Phase 8.5 v4 sweep (block ``03_edge_cases``):

    - Turn 0: ``cat app.py && ls tests/`` — pure read, exit 0, no write.
    - Turn 1: ``cat -n app.py``               — pure read, exit 0, no write.
    - Turn 2: ``cat app.py | head -5 && wc -l app.py`` — pure read, exit 0.

    All three turns are the model **inspecting the workspace before deciding
    what to edit** — the verifier produced empty/identical outputs because
    Claude hadn't gotten to the edit yet. Signals 1+2 fire (errors identical,
    workspace identical) and the breaker escalates a perfectly healthy
    "still planning" loop. The full task fails on a false positive.

    Adding signal 3 distinguishes these:

    - Inspection-then-edit: 3 reads → ``turns_since_last_write == 3`` only if
      no edit happens. As soon as the model writes, the counter resets.
    - 1 write + 2 verification (``pytest``) runs: ``turns_since_last_write == 2``
      → breaker holds back. Verification doesn't count as stagnation.
    - 3 read/inspect turns in a row with no write attempts AND identical
      errors AND no workspace change: that IS thrashing on
      "I-don't-know-what-to-do" — escalation is correct.

    Fewer than three error samples → ``False`` (insufficient evidence).

    **Backwards compatibility:** when ``recent_workspace_hashes`` is ``None``
    (the legacy single-signal call shape used by every pre-Phase-8.5.2 test),
    the algorithm falls back to error-similarity-only — so existing tests and
    callers that haven't been updated to pass workspace hashes keep their
    semantics. ``turns_since_last_write`` defaults to ``0``, which means
    "no information about writes" — preserving Phase-8.5.2 two-signal
    behavior for any caller that passes workspace_hashes but not the new
    arg. New production call-sites (``MorphismEvaluator``) MUST pass all
    three arguments.

    **Why default 0 (not -1 or None) for the new arg.** ``0`` means "the
    last write was on the current turn" in the worker's bookkeeping — the
    most permissive value, which preserves the prior two-signal behavior
    (the third signal can never fire on default 0). Any caller that
    intentionally wants the three-signal path must supply a value ≥3.

    Three empty strings → ratio 1.0 across the board → still ``True`` only if
    workspace stagnation is also detected AND turns_since_write is ≥3 (or in
    legacy mode where signals 2 and 3 are not checked).
    """
    if len(recent_errors) < 3:
        return False
    last3_errors = recent_errors[-3:]
    sim_ab = _ratio(last3_errors[0], last3_errors[1])
    sim_bc = _ratio(last3_errors[1], last3_errors[2])
    error_signal = sim_ab > THRASHING_THRESHOLD and sim_bc > THRASHING_THRESHOLD
    if not error_signal:
        return False
    # Backwards-compat path: legacy callers pass no workspace hashes — return
    # on error signal alone, preserving the original single-signal contract.
    if recent_workspace_hashes is None:
        return True
    # Two-signal layer: workspace stagnation requires the last 3 hashes all
    # equal. Fewer than 3 hashes means we don't have evidence of stagnation
    # yet — degrade to "no thrashing" rather than fire on partial signal.
    if len(recent_workspace_hashes) < 3:
        return False
    last3_hashes = recent_workspace_hashes[-3:]
    # Empty-string hashes (compute_workspace_hash failed) are treated as
    # "unknown" — they neither contribute to stagnation nor block detection.
    # If ALL 3 are empty we cannot determine stagnation; return False
    # conservatively (don't escalate on missing observability).
    non_empty = [h for h in last3_hashes if h]
    if not non_empty:
        return False
    workspace_stagnant = len(set(last3_hashes)) == 1
    if not workspace_stagnant:
        return False
    # Phase 8.5.3 third signal: no writes in the last 3 turns. A write within
    # the last 3 turns is evidence of productive verification (the model wrote
    # something then is checking it) — even if the post-write hash matches and
    # error text matches, that's not thrashing. Default 0 → permissive
    # (preserves Phase-8.5.2 two-signal behavior for callers not yet updated).
    if turns_since_last_write < 3:
        return False
    return True


# ADC-IMPLEMENTS: adc-harness-runtime-tool-01
YIELD_TO_ARCHITECT_SCHEMA: dict[str, Any] = {
    "name": "yield_to_architect",
    "description": (
        "Halt the current step and surface a structured explanation to the "
        "HarnessManager. Use when the task is under-specified, contradicts a "
        "constraint, or requires human judgment."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "reason": {
                "type": "string",
                "enum": [
                    "under_specified",
                    "constraint_conflict",
                    "out_of_scope",
                    "needs_human_review",
                ],
            },
            "detail": {
                "type": "string",
                "description": (
                    "Free-form explanation of why progress is not possible. Will "
                    "be included in the accumulated_trace bubbled up."
                ),
            },
            "suggested_remediation": {
                "type": "string",
                "description": (
                    "Optional concrete suggestion for the Architect (e.g., "
                    "'tighten the success_command to specify expected stdout')."
                ),
            },
        },
        "required": ["reason", "detail"],
    },
}


def validate_yield_to_architect_input(payload: dict[str, Any]) -> tuple[bool, str]:
    """Validate a candidate ``yield_to_architect`` invocation.

    Returns ``(valid, error_message)``. Pure-function validator usable in tests
    without needing a JSON Schema dependency.
    """
    if not isinstance(payload, dict):
        return False, "payload must be a JSON object"
    schema = YIELD_TO_ARCHITECT_SCHEMA["input_schema"]
    for required_field in schema["required"]:
        if required_field not in payload:
            return False, f"missing required field: {required_field}"
    enum = schema["properties"]["reason"]["enum"]
    if payload.get("reason") not in enum:
        return False, f"reason must be one of {enum}"
    for key in ("reason", "detail", "suggested_remediation"):
        if key in payload and not isinstance(payload[key], str):
            return False, f"{key} must be a string"
    return True, ""


__all__ = [
    "THRASHING_THRESHOLD",
    "YIELD_TO_ARCHITECT_SCHEMA",
    "detect_thrashing",
    "validate_yield_to_architect_input",
]
