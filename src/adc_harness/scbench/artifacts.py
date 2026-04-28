"""serialize_boundary_artifacts — Agent.save_artifacts implementation.

Implements:
- ADC-IMPLEMENTS: adc-harness-scbench-algo-03   (BoundaryArtifactSerialization)

Pure I/O over already-computed harness state. No LLM calls, no subprocess
invocations. Three files written to the SCBench-provided
``artifacts_path``:

1. ``trace.jsonl`` — verbatim copy of ``<workspace>/.adc/trace/run-<id>.jsonl``.
   Each line is structured JSON whose free-text fields were already
   bottom-truncated at emission time per ``[Constraint: Bottom-Truncated
   Event Payloads] <adc-harness-tracing-cons-04>``. Re-truncating would
   destroy line-level JSON validity.
2. ``contract.yaml`` — verbatim copy of ``<workspace>/.adc/<id>.contract.yaml``.
3. ``summary.json`` — flattened ``CheckpointOutcome`` plus ``TraceSummary``
   metrics; free-text fields bottom-truncated to 2000 chars per
   ``[Constraint: Bottom-Truncated Boundary I/O] <adc-harness-scbench-cons-03>``.
"""
from __future__ import annotations

import json
import pathlib
import shutil
from typing import Any

from ..sandbox import truncate_bottom
from .outcomes import (
    CheckpointBudgetCapped,
    CheckpointFailure,
    CheckpointOutcome,
    CheckpointSuccess,
)


_TRUNCATION_LIMIT: int = 2000

_FREE_TEXT_FIELDS: tuple[str, ...] = (
    "last_error_trace",
    "last_escalation_reason",
)


def _truncate_summary_text_fields(payload: dict[str, Any]) -> dict[str, Any]:
    """Bottom-truncate every free-text field in ``payload`` in place.

    Numeric fields, lists, and the nested ``metrics`` sub-dict are left
    untouched. Returns ``payload`` for fluent use.
    """
    for field in _FREE_TEXT_FIELDS:
        value = payload.get(field, "")
        if isinstance(value, str) and value:
            truncated, _ = truncate_bottom(value, _TRUNCATION_LIMIT)
            payload[field] = truncated
    return payload


def _summary_payload_for_outcome(
    checkpoint_id: str,
    last_outcome: CheckpointOutcome | None,
) -> dict[str, Any]:
    """Build the ``summary.json`` payload from the last checkpoint outcome.

    When ``last_outcome`` is ``None`` (a checkpoint that crashed before any
    state was captured), emit a minimal placeholder rather than raising —
    SCBench expects the file regardless.
    """
    base: dict[str, Any] = {
        "checkpoint_id": checkpoint_id,
        "outcome_variant": "",
        "harness_outcome_kind": "",
        "harness_proof_sha": "",
        "cap_kind": "",
        "metrics": {
            "total_cost_usd": 0.0,
            "total_input_tokens": 0,
            "total_output_tokens": 0,
            "total_cache_read_tokens": 0,
            "total_cache_write_tokens": 0,
            "block_count": 0,
            "turn_count": 0,
            "tool_call_count": 0,
            "rollback_count": 0,
            "thrashing_event_count": 0,
            "models_used": [],
        },
        "last_error_trace": "",
        "last_escalation_reason": "",
        "event_schema_version": "1.0",
    }

    if last_outcome is None:
        return base

    # Phase 9a fix #3: populate the metrics block from trace_summary for
    # ALL three variants — Failure and BudgetCapped used to leave it as
    # the placeholder zero block, dropping cost / token data from SCBench's
    # evaluation report on every failed checkpoint.
    def _metrics_from_summary(summary: Any) -> dict[str, Any]:
        return {
            "total_cost_usd": float(summary.total_cost_usd),
            "total_input_tokens": int(summary.total_input_tokens),
            "total_output_tokens": int(summary.total_output_tokens),
            "total_cache_read_tokens": int(summary.total_cache_read_tokens),
            "total_cache_write_tokens": int(summary.total_cache_write_tokens),
            "block_count": int(summary.block_count),
            "turn_count": int(summary.turn_count),
            "tool_call_count": int(summary.tool_call_count),
            "rollback_count": int(summary.rollback_count),
            "thrashing_event_count": int(summary.thrashing_event_count),
            "models_used": list(summary.models_used),
        }

    match last_outcome:
        case CheckpointSuccess(
            harness_proof_sha=sha, trace_summary=summary
        ):
            base["outcome_variant"] = "CheckpointSuccess"
            base["harness_outcome_kind"] = "proof_success"
            base["harness_proof_sha"] = sha
            base["metrics"] = _metrics_from_summary(summary)
        case CheckpointFailure(harness_outcome_kind=kind, trace_summary=summary):
            base["outcome_variant"] = "CheckpointFailure"
            base["harness_outcome_kind"] = kind
            base["metrics"] = _metrics_from_summary(summary)
        case CheckpointBudgetCapped(cap_kind=cap_kind, trace_summary=summary):
            base["outcome_variant"] = "CheckpointBudgetCapped"
            base["harness_outcome_kind"] = "budget_capped"
            base["cap_kind"] = cap_kind
            base["metrics"] = _metrics_from_summary(summary)

    return base


# ADC-IMPLEMENTS: adc-harness-scbench-algo-03
def serialize_boundary_artifacts(
    artifacts_path: pathlib.Path,
    workspace: pathlib.Path,
    checkpoint_id: str,
    last_outcome: CheckpointOutcome | None,
) -> None:
    """Write the three boundary artifacts into ``artifacts_path``.

    Idempotent: existing files at the target paths are overwritten. Missing
    source files (trace JSONL or contract YAML) result in zero-byte
    destinations, not exceptions — SCBench expects all three artifact files
    to exist regardless of whether the checkpoint produced them.
    """
    artifacts_path = pathlib.Path(artifacts_path)
    workspace = pathlib.Path(workspace)
    artifacts_path.mkdir(parents=True, exist_ok=True)

    # 1. trace.jsonl — verbatim copy.
    trace_src = workspace / ".adc" / "trace" / f"run-{checkpoint_id}.jsonl"
    trace_dst = artifacts_path / "trace.jsonl"
    if trace_src.exists():
        shutil.copyfile(trace_src, trace_dst)
    else:
        trace_dst.write_bytes(b"")

    # 2. contract.yaml — verbatim copy.
    contract_src = workspace / ".adc" / f"{checkpoint_id}.contract.yaml"
    contract_dst = artifacts_path / "contract.yaml"
    if contract_src.exists():
        shutil.copyfile(contract_src, contract_dst)
    else:
        contract_dst.write_bytes(b"")

    # 3. summary.json — flattened CheckpointOutcome + TraceSummary metrics.
    payload = _summary_payload_for_outcome(checkpoint_id, last_outcome)
    payload = _truncate_summary_text_fields(payload)
    summary_dst = artifacts_path / "summary.json"
    summary_dst.write_text(json.dumps(payload, indent=2, sort_keys=False))


__all__ = [
    "serialize_boundary_artifacts",
]
