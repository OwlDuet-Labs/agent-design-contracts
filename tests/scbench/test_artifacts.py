"""Tests for serialize_boundary_artifacts.

Covers Parity tests under [Algorithm: BoundaryArtifactSerialization]
<adc-harness-scbench-algo-03> and [Constraint: Bottom-Truncated Boundary I/O]
<adc-harness-scbench-cons-03>.
"""
from __future__ import annotations

import json
import pathlib

from src.adc_harness.scbench.artifacts import serialize_boundary_artifacts
from src.adc_harness.scbench.outcomes import (
    CheckpointBudgetCapped,
    CheckpointFailure,
    CheckpointSuccess,
)
from src.adc_harness.tracing.summary import TraceSummary


def _seed_workspace_with_trace(
    workspace: pathlib.Path, checkpoint_id: str, trace_text: str
) -> None:
    trace_dir = workspace / ".adc" / "trace"
    trace_dir.mkdir(parents=True, exist_ok=True)
    (trace_dir / f"run-{checkpoint_id}.jsonl").write_text(trace_text)


def _seed_workspace_with_contract(
    workspace: pathlib.Path, checkpoint_id: str, contract_text: str
) -> None:
    adc_dir = workspace / ".adc"
    adc_dir.mkdir(parents=True, exist_ok=True)
    (adc_dir / f"{checkpoint_id}.contract.yaml").write_text(contract_text)


def test_emits_three_files(tmp_path: pathlib.Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    artifacts = tmp_path / "art"

    _seed_workspace_with_trace(workspace, "ckpt-001", "{}\n")
    _seed_workspace_with_contract(workspace, "ckpt-001", "intent: x\n")

    serialize_boundary_artifacts(
        artifacts_path=artifacts,
        workspace=workspace,
        checkpoint_id="ckpt-001",
        last_outcome=CheckpointSuccess(),
    )
    assert (artifacts / "trace.jsonl").exists()
    assert (artifacts / "contract.yaml").exists()
    assert (artifacts / "summary.json").exists()


def test_trace_jsonl_copied_verbatim(tmp_path: pathlib.Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    artifacts = tmp_path / "art"
    body = '{"event_type":"BlockStarted","block_id":"b1"}\n{"event_type":"BlockEnded","block_id":"b1"}\n'
    _seed_workspace_with_trace(workspace, "ckpt-001", body)
    _seed_workspace_with_contract(workspace, "ckpt-001", "intent: x\n")

    serialize_boundary_artifacts(
        artifacts_path=artifacts,
        workspace=workspace,
        checkpoint_id="ckpt-001",
        last_outcome=CheckpointSuccess(),
    )
    assert (artifacts / "trace.jsonl").read_text() == body


def test_contract_yaml_copied_verbatim(tmp_path: pathlib.Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    artifacts = tmp_path / "art"
    yaml_body = "intent: hello\nglobal_rules:\n- a\n- b\nsequence: []\n"
    _seed_workspace_with_trace(workspace, "ckpt-001", "")
    _seed_workspace_with_contract(workspace, "ckpt-001", yaml_body)

    serialize_boundary_artifacts(
        artifacts_path=artifacts,
        workspace=workspace,
        checkpoint_id="ckpt-001",
        last_outcome=CheckpointSuccess(),
    )
    assert (artifacts / "contract.yaml").read_text() == yaml_body


def test_summary_json_well_formed(tmp_path: pathlib.Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    artifacts = tmp_path / "art"
    _seed_workspace_with_trace(workspace, "ckpt-001", "")
    _seed_workspace_with_contract(workspace, "ckpt-001", "intent: x\n")

    summary = TraceSummary(
        run_id="r1",
        contract_id="c1",
        outcome="success",
        total_cost_usd=0.42,
        total_input_tokens=1000,
        block_count=2,
        turn_count=5,
        models_used=("claude-sonnet-4-6",),
    )
    outcome = CheckpointSuccess(
        checkpoint_id="ckpt-001",
        harness_proof_sha="abc",
        trace_summary=summary,
    )
    serialize_boundary_artifacts(
        artifacts_path=artifacts,
        workspace=workspace,
        checkpoint_id="ckpt-001",
        last_outcome=outcome,
    )
    payload = json.loads((artifacts / "summary.json").read_text())
    assert payload["checkpoint_id"] == "ckpt-001"
    assert payload["outcome_variant"] == "CheckpointSuccess"
    assert payload["harness_outcome_kind"] == "proof_success"
    assert payload["harness_proof_sha"] == "abc"
    assert payload["metrics"]["total_cost_usd"] == 0.42
    assert payload["metrics"]["block_count"] == 2
    assert payload["metrics"]["turn_count"] == 5
    assert payload["metrics"]["models_used"] == ["claude-sonnet-4-6"]


def test_summary_json_failure_variant_records_outcome_kind(tmp_path: pathlib.Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    artifacts = tmp_path / "art"
    _seed_workspace_with_trace(workspace, "ckpt-002", "")
    _seed_workspace_with_contract(workspace, "ckpt-002", "intent: x\n")
    serialize_boundary_artifacts(
        artifacts_path=artifacts,
        workspace=workspace,
        checkpoint_id="ckpt-002",
        last_outcome=CheckpointFailure(harness_outcome_kind="type_mismatch"),
    )
    payload = json.loads((artifacts / "summary.json").read_text())
    assert payload["outcome_variant"] == "CheckpointFailure"
    assert payload["harness_outcome_kind"] == "type_mismatch"


def test_summary_json_budget_capped_variant_records_cap_kind(tmp_path: pathlib.Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    artifacts = tmp_path / "art"
    _seed_workspace_with_trace(workspace, "ckpt-003", "")
    _seed_workspace_with_contract(workspace, "ckpt-003", "intent: x\n")
    serialize_boundary_artifacts(
        artifacts_path=artifacts,
        workspace=workspace,
        checkpoint_id="ckpt-003",
        last_outcome=CheckpointBudgetCapped(cap_kind="wall"),
    )
    payload = json.loads((artifacts / "summary.json").read_text())
    assert payload["outcome_variant"] == "CheckpointBudgetCapped"
    assert payload["cap_kind"] == "wall"


def test_missing_trace_file_produces_empty_destination(tmp_path: pathlib.Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    artifacts = tmp_path / "art"
    # No trace + no contract source.
    serialize_boundary_artifacts(
        artifacts_path=artifacts,
        workspace=workspace,
        checkpoint_id="ckpt-001",
        last_outcome=CheckpointSuccess(),
    )
    assert (artifacts / "trace.jsonl").read_bytes() == b""
    assert (artifacts / "contract.yaml").read_bytes() == b""
    # summary.json always populated.
    assert (artifacts / "summary.json").exists()


def test_summary_json_free_text_fields_truncated(tmp_path: pathlib.Path) -> None:
    """The free-text truncation discipline binds at the SCBench boundary.

    Verified indirectly by writing a payload with a long ``last_error_trace``
    via a CheckpointFailure path, then re-reading and asserting truncation.
    Since CheckpointFailure currently doesn't surface error text into the
    summary, we test the helper directly.
    """
    from src.adc_harness.scbench.artifacts import _truncate_summary_text_fields

    huge = "x" * 5000
    payload = {
        "last_error_trace": huge,
        "last_escalation_reason": huge,
        "metrics": {"total_cost_usd": 0.5, "models_used": ["a", "b"]},
    }
    out = _truncate_summary_text_fields(dict(payload))
    assert len(out["last_error_trace"]) <= 2100
    assert len(out["last_escalation_reason"]) <= 2100
    assert "truncated" in out["last_error_trace"]


def test_numeric_fields_not_truncated(tmp_path: pathlib.Path) -> None:
    """Truncation only touches free-text fields; numerics + lists pass through."""
    from src.adc_harness.scbench.artifacts import _truncate_summary_text_fields

    payload = {
        "metrics": {"total_cost_usd": 12345.6789, "block_count": 99, "models_used": ["m1", "m2", "m3"]},
        "last_error_trace": "",
    }
    out = _truncate_summary_text_fields(dict(payload))
    assert out["metrics"]["total_cost_usd"] == 12345.6789
    assert out["metrics"]["block_count"] == 99
    assert out["metrics"]["models_used"] == ["m1", "m2", "m3"]


# ---------------------------------------------------------------------------
# Phase 9a fix #3 — metrics block populated for ALL three variants
# ---------------------------------------------------------------------------


def _summary_with_metrics() -> TraceSummary:
    return TraceSummary(
        run_id="r1",
        contract_id="c1",
        outcome="failed",
        total_cost_usd=0.18,
        total_input_tokens=2500,
        total_output_tokens=400,
        total_cache_read_tokens=900,
        total_cache_write_tokens=120,
        block_count=3,
        turn_count=4,
        tool_call_count=7,
        rollback_count=1,
        thrashing_event_count=1,
        models_used=("claude-sonnet-4-6",),
    )


import pytest


@pytest.mark.parametrize(
    "outcome_factory,expected_variant",
    [
        (
            lambda s: CheckpointSuccess(
                checkpoint_id="ckpt-1",
                harness_proof_sha="abc",
                trace_summary=s,
            ),
            "CheckpointSuccess",
        ),
        (
            lambda s: CheckpointFailure(
                checkpoint_id="ckpt-1",
                harness_outcome_kind="escalation",
                trace_summary=s,
                cost_usd=0.18,
            ),
            "CheckpointFailure",
        ),
        (
            lambda s: CheckpointBudgetCapped(
                checkpoint_id="ckpt-1",
                cap_kind="cost",
                trace_summary=s,
                cost_usd=0.18,
            ),
            "CheckpointBudgetCapped",
        ),
    ],
    ids=["success", "failure", "budget_capped"],
)
def test_summary_payload_includes_metrics_for_all_outcomes(
    tmp_path: pathlib.Path,
    outcome_factory,
    expected_variant: str,
) -> None:
    """Phase 9a fix #3: every outcome variant populates the metrics block.

    Pre-fix, only ``CheckpointSuccess`` populated metrics; failure and
    budget-capped variants left the placeholder zero block, dropping
    per-checkpoint cost / token data from SCBench's evaluation report.
    """
    workspace = tmp_path / "ws"
    workspace.mkdir()
    artifacts = tmp_path / "art"
    _seed_workspace_with_trace(workspace, "ckpt-1", "")
    _seed_workspace_with_contract(workspace, "ckpt-1", "intent: x\n")

    summary = _summary_with_metrics()
    outcome = outcome_factory(summary)
    serialize_boundary_artifacts(
        artifacts_path=artifacts,
        workspace=workspace,
        checkpoint_id="ckpt-1",
        last_outcome=outcome,
    )
    payload = json.loads((artifacts / "summary.json").read_text())
    assert payload["outcome_variant"] == expected_variant
    metrics = payload["metrics"]
    # All variants now carry the full metrics block sourced from trace_summary.
    assert metrics["total_cost_usd"] == 0.18
    assert metrics["total_input_tokens"] == 2500
    assert metrics["total_output_tokens"] == 400
    assert metrics["block_count"] == 3
    assert metrics["turn_count"] == 4
    assert metrics["models_used"] == ["claude-sonnet-4-6"]


def test_summary_json_is_idempotent_overwrites(tmp_path: pathlib.Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    artifacts = tmp_path / "art"
    _seed_workspace_with_trace(workspace, "ckpt-001", "first\n")
    _seed_workspace_with_contract(workspace, "ckpt-001", "first\n")
    serialize_boundary_artifacts(
        artifacts_path=artifacts,
        workspace=workspace,
        checkpoint_id="ckpt-001",
        last_outcome=CheckpointSuccess(),
    )
    # Re-seed and re-serialize.
    _seed_workspace_with_trace(workspace, "ckpt-001", "second\n")
    _seed_workspace_with_contract(workspace, "ckpt-001", "second\n")
    serialize_boundary_artifacts(
        artifacts_path=artifacts,
        workspace=workspace,
        checkpoint_id="ckpt-001",
        last_outcome=CheckpointSuccess(),
    )
    assert (artifacts / "trace.jsonl").read_text() == "second\n"
    assert (artifacts / "contract.yaml").read_text() == "second\n"
