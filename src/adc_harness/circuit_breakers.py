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
def detect_thrashing(recent_errors: tuple[str, ...]) -> bool:
    """Return ``True`` iff the last three error traces are pairwise > 0.85 similar.

    Fewer than three samples → ``False`` (insufficient evidence).
    Three empty strings → ratio 1.0 across the board → ``True`` (per contract,
    the caller is responsible for auditing this case).
    """
    if len(recent_errors) < 3:
        return False
    last3 = recent_errors[-3:]
    sim_ab = _ratio(last3[0], last3[1])
    sim_bc = _ratio(last3[1], last3[2])
    return sim_ab > THRASHING_THRESHOLD and sim_bc > THRASHING_THRESHOLD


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
