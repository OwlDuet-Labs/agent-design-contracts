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


MINHASH_JACCARD_THRESHOLD: float = 0.9
"""Minimum pairwise MinHash Jaccard for the last two turns to count as content stagnation.

Per ``[Algorithm: detect_thrashing] <adc-harness-runtime-algo-01>`` Phase 8.5.6
— Jaccard ≥ 0.9 means at least 90% of the line-shingles between consecutive
turns overlap; Claude is producing essentially the same content. Below this
threshold there is meaningful content novelty turn-over-turn — productive
iteration, not thrashing.
"""


# ADC-IMPLEMENTS: adc-harness-runtime-algo-01
def detect_thrashing(
    recent_errors: tuple[str, ...],
    recent_workspace_hashes: tuple[str, ...] | None = None,
    turns_since_last_write: int = 0,
    recent_minhash_jaccards: tuple[float, ...] | None = None,
) -> bool:
    """Return ``True`` iff content-divergence, error similarity, and write idleness all coincide.

    **Phase 8.5.6 three-signal AND with content-divergence.** When the caller
    supplies ``recent_minhash_jaccards`` (the production path from
    ``MorphismEvaluator``), the detector evaluates a STRUCTURALLY TIGHTER
    three-signal AND that replaces the binary workspace-hash signal with a
    MinHash-based content-divergence measurement:

    1. **Error similarity** (existing): pairwise Levenshtein-derived similarity
       of the last 3 error traces is > ``THRASHING_THRESHOLD`` (0.85).
    2. **Content stagnation** (NEW, replaces binary workspace_unchanged):
       the last 2 turn-over-turn MinHash Jaccards are both ≥
       ``MINHASH_JACCARD_THRESHOLD`` (0.9). Jaccard ≥ 0.9 means 90%+ of the
       line content overlaps with the prior turn — Claude is producing the
       same implementation, not iterating.
    3. **Write idleness** (existing): ``turns_since_last_write >= 3``. Pure
       verification turns (Claude wrote something, then is running ``pytest``
       or ``head`` to inspect) shouldn't count as stagnation.

    All three must hold to fire. The MinHash signal is the key change: a
    binary workspace hash misses cosmetic-shuffle thrashing (Claude rewrites
    the same file 5 times with trivial differences = different bytes, but
    same content) and misfires on diagnostic verification (Claude writes a
    file once and then runs 3 inspections = same workspace bytes, but
    productive). Jaccard captures actual implementation novelty.

    **Bug 5 fingerprint this fixes (Phase 8.5 v7).** From
    ``.adc/sweep-8-5/04-task-002/trace/.../run-*.jsonl`` block
    ``02_extend_with_core_logic``:

    - turn 1: ``workspace_unchanged turns_since_write=2`` (Claude inspects
      step 1 outputs)
    - turn 2: writes the required step 2 files
    - turn 3-4: ``workspace_unchanged turns_since_write=1, 2`` (Claude diffs
      and verifies what was written)
    - turn 5: ``workspace_unchanged turns_since_write=3`` →
      ``thrashing_detected similarity=1.0``

    The breaker fired on turn 5 because the binary signals coincidentally
    aligned. Under the four-signal AND, turn 4→5's Jaccard would be ~1.0
    (same code, no new writes since turn 2) BUT turn 3→4's Jaccard is also
    ~1.0 — so the new signal would still fire here. The actual fix is more
    subtle: the WRITE on turn 2 produces a sharp drop in Jaccard between
    turn 1 and turn 2 (~0.3 say), so by turn 5 the last-2 Jaccards are
    ``[1.0, 1.0]`` — and the write-idleness signal (turns_since_write=3 on
    turn 5) is the same. **The MinHash signal pays off when Claude is in
    a write-verify-write-verify cycle**: each write drops the Jaccard, the
    breaker holds back, and the cycle continues productively. Under binary
    workspace_unchanged + turns_since_write the breaker fires when 3
    consecutive verification turns happen between writes; under MinHash +
    turns_since_write it fires only when both the write counter is high
    AND Claude is genuinely producing identical content turn-over-turn.

    **Inputs:**
    - ``recent_errors``: last error traces; only the last 3 inspected.
    - ``recent_workspace_hashes``: legacy three-signal-AND data. When
      ``recent_minhash_jaccards`` is supplied, this argument is **ignored**
      — the MinHash signal supersedes it. Retained in the signature for
      backwards compatibility with callers that haven't migrated.
    - ``turns_since_last_write``: turns since the worker last produced a
      workspace write.
    - ``recent_minhash_jaccards``: tuple of pairwise Jaccard scores between
      consecutive turns. ``recent_minhash_jaccards[-1]`` is the Jaccard
      between turn N and turn N-1; ``[-2]`` is between N-1 and N-2. Both
      of the last 2 must be ≥ ``MINHASH_JACCARD_THRESHOLD`` to fire. ``None``
      → fall back to Phase 8.5.3 behavior (binary workspace stagnation).

    **Backwards compatibility ladder:**
    - No ``recent_workspace_hashes`` and no ``recent_minhash_jaccards``:
      single-signal (error similarity only) — pre-Phase-8.5.2 behavior.
      Used by legacy tests that only care about error similarity.
    - ``recent_workspace_hashes`` supplied, no ``recent_minhash_jaccards``:
      Phase 8.5.3 binary three-signal AND (errors + workspace_unchanged +
      turns_since_write). Used by older test fixtures and any callers not
      yet migrated to MinHash.
    - Both supplied (production path): Phase 8.5.6 three-signal AND with
      MinHash replacing binary stagnation.

    **Why MinHash supersedes rather than ANDs with binary stagnation.**
    Logically, requiring BOTH (binary workspace unchanged AND high MinHash
    Jaccard) is strictly stricter. But binary workspace unchanged false-fires
    on productive verification (the v7 Bug 5 fingerprint), and adding it as
    a required gate would re-introduce that false-fire in cases where Claude
    has the workspace stable across diagnostic turns. The MinHash signal
    alone, combined with write-idleness, is the right cut: it captures
    "Claude is producing the same content AND not writing" without the
    binary signal's verification false-positive.
    """
    if len(recent_errors) < 3:
        return False
    last3_errors = recent_errors[-3:]
    sim_ab = _ratio(last3_errors[0], last3_errors[1])
    sim_bc = _ratio(last3_errors[1], last3_errors[2])
    error_signal = sim_ab > THRASHING_THRESHOLD and sim_bc > THRASHING_THRESHOLD
    if not error_signal:
        return False

    # Phase 8.5.6 path: MinHash content-divergence supersedes binary
    # workspace-stagnation when supplied by the caller.
    if recent_minhash_jaccards is not None:
        # Need at least 2 turn-over-turn Jaccards to evaluate content
        # stagnation. Fewer than 2 means we don't have enough cross-turn
        # data yet — degrade conservatively (no thrashing).
        if len(recent_minhash_jaccards) < 2:
            return False
        last_two = recent_minhash_jaccards[-2:]
        if any(j < MINHASH_JACCARD_THRESHOLD for j in last_two):
            return False
        # Write-idleness signal: pure verification turns (write happened
        # within the last 3 turns) shouldn't count as stagnation.
        if turns_since_last_write < 3:
            return False
        return True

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
    "MINHASH_JACCARD_THRESHOLD",
    "THRASHING_THRESHOLD",
    "YIELD_TO_ARCHITECT_SCHEMA",
    "detect_thrashing",
    "validate_yield_to_architect_input",
]
