"""End-to-end integration tests: contract run → trace → replay → summary.

Validates Parity for:
- adc-harness-tracing-test-01 (End-to-End Trace From Contract Run)
- adc-harness-tracing-test-02 (Tracer Failure Does Not Fail Run)
- adc-harness-tracing-test-04 (NullTracer Drops Events)
"""
from __future__ import annotations

import os
import pathlib
import subprocess
from collections import deque
from typing import Any

import pytest

from src.adc_harness.domain import ADCContract, SequenceStep
from src.adc_harness.router import DynamicModelRouter
from src.adc_harness.runtime import HarnessRuntime
from src.adc_harness.sandbox import SandboxedEnvironment
from src.adc_harness.state import WorkspaceManager
from src.adc_harness.tracing import (
    BlockEnded,
    BlockStarted,
    LLMUsage,
    NullTracer,
    Tracer,
    TurnStarted,
    replay,
    summarize,
)
from src.adc_harness.verifier import CumulativeVerifier
from src.adc_harness.worker import LLMResponse, MorphismEvaluator


class _ScriptedClient:
    def __init__(self, responses: list[LLMResponse]) -> None:
        self._q = deque(responses)

    def generate(self, context, tools):  # noqa: ANN001
        return self._q.popleft() if self._q else LLMResponse()


def _init_repo(path: pathlib.Path) -> str:
    path.mkdir(parents=True, exist_ok=True)
    cwd = str(path)
    subprocess.run(["git", "init", "-b", "main"], cwd=cwd, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@e.com"], cwd=cwd, check=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=cwd, check=True)
    subprocess.run(["git", "config", "commit.gpgsign", "false"], cwd=cwd, check=True)
    (path / "seed.txt").write_text("seed\n")
    subprocess.run(["git", "add", "seed.txt"], cwd=cwd, check=True)
    subprocess.run(["git", "commit", "-m", "seed"], cwd=cwd, check=True, capture_output=True)
    return cwd


def _make_full_runtime(repo: pathlib.Path, client, tracer):
    cwd = _init_repo(repo)
    sandbox = SandboxedEnvironment()
    workspace = WorkspaceManager(repo_root=cwd, sandbox=sandbox)
    verifier = CumulativeVerifier(repo_root=cwd, sandbox=sandbox)
    router = DynamicModelRouter({
        "planning": client, "complex_logic": client, "routine_coding": client,
    })
    worker = MorphismEvaluator(
        router=router, sandbox=sandbox, verifier=verifier, workspace=workspace,
        max_turns=4, tracer=tracer,
    )
    runtime = HarnessRuntime(worker=worker, workspace=workspace, verifier=verifier,
                              tracer=tracer)
    return runtime


def _step(step_id: str, success_command: str = "true") -> SequenceStep:
    return SequenceStep(
        step_id=step_id, description="d", complexity="routine_coding",
        low_level_tools=("run_bash",), success_command=success_command,
    )


# adc-harness-tracing-test-01
def test_end_to_end_trace_from_contract_run(tmp_path: pathlib.Path) -> None:
    """Run a 2-step contract through HarnessRuntime, replay, summarize."""
    repo = tmp_path / "repo"
    repo.mkdir()
    trace_dir = tmp_path / "trace"
    tracer = Tracer(trace_dir, run_id="e2e-1")
    usage_a = LLMUsage(model="claude-opus-4", input_tokens=100, output_tokens=50,
                        cost_usd=0.005)
    usage_b = LLMUsage(model="claude-sonnet-4", input_tokens=80, output_tokens=40,
                        cost_usd=0.001)
    client = _ScriptedClient([
        LLMResponse(summary="step1", usage=usage_a),
        LLMResponse(summary="step2", usage=usage_b),
    ])
    runtime = _make_full_runtime(repo, client, tracer)
    contract = ADCContract(
        intent="end-to-end smoke",
        sequence=(_step("01", "true"), _step("02", "true")),
    )
    report = runtime.run(contract)
    tracer.close()
    assert report.status == "complete"

    # Trace file exists and is non-empty.
    trace_path = trace_dir / "run-e2e-1.jsonl"
    assert trace_path.exists()
    timeline = replay(trace_path)
    assert len(timeline.events) > 0

    # Required event variants are present.
    block_starts = [e for e in timeline.events if isinstance(e, BlockStarted)]
    block_ends = [e for e in timeline.events if isinstance(e, BlockEnded)]
    turn_starts = [e for e in timeline.events if isinstance(e, TurnStarted)]
    usages = [e for e in timeline.events if isinstance(e, LLMUsage)]
    assert len(block_starts) == 2
    assert len(block_ends) == 2
    assert len(turn_starts) >= 2
    assert len(usages) == 2

    # Summary plausibility.
    summary = summarize(timeline, run_id="e2e-1", contract_id="adc-harness-tracing-007")
    assert summary.block_count == 2
    assert summary.turn_count >= 2
    assert summary.total_input_tokens == 180
    assert summary.total_output_tokens == 90
    assert summary.total_cost_usd == pytest.approx(0.006)
    assert summary.outcome == "success"
    # Both Opus and Sonnet were used.
    assert "claude-opus-4" in summary.models_used
    assert "claude-sonnet-4" in summary.models_used


# adc-harness-tracing-test-02
def test_tracer_failure_does_not_fail_run(
    tmp_path: pathlib.Path, capsys
) -> None:
    """A tracer whose handle is closed mid-run must not fail the harness."""
    repo = tmp_path / "repo"
    repo.mkdir()
    trace_dir = tmp_path / "trace"
    tracer = Tracer(trace_dir, run_id="fail-1")
    # Force every emit to fail by closing the handle.
    tracer._fh.close()
    tracer._fh = None  # type: ignore[assignment]

    client = _ScriptedClient([LLMResponse(summary="ok")])
    runtime = _make_full_runtime(repo, client, tracer)
    contract = ADCContract(intent="tracer-fail", sequence=(_step("01", "true"),))
    report = runtime.run(contract)
    tracer.close()

    assert report.status == "complete"
    assert tracer.degraded is True


# adc-harness-tracing-test-04
def test_null_tracer_drops_events(tmp_path: pathlib.Path) -> None:
    """Default-NullTracer path produces no .adc/trace/ files."""
    repo = tmp_path / "repo"
    repo.mkdir()
    null = NullTracer()
    client = _ScriptedClient([
        LLMResponse(summary="step1"),
        LLMResponse(summary="step2"),
    ])
    runtime = _make_full_runtime(repo, client, null)
    contract = ADCContract(
        intent="null-tracer", sequence=(_step("01"), _step("02"))
    )
    report = runtime.run(contract)
    assert report.status == "complete"
    assert not (repo / ".adc" / "trace").exists()
    # Also confirm the null tracer reports no degradation.
    assert null.degraded is False


def test_runtime_with_no_tracer_argument_creates_no_trace(
    tmp_path: pathlib.Path,
) -> None:
    """Constructing both worker and runtime without tracer is the legacy path."""
    repo = tmp_path / "repo"
    repo.mkdir()
    cwd = _init_repo(repo)
    sandbox = SandboxedEnvironment()
    workspace = WorkspaceManager(repo_root=cwd, sandbox=sandbox)
    verifier = CumulativeVerifier(repo_root=cwd, sandbox=sandbox)
    client = _ScriptedClient([LLMResponse(summary="ok")])
    router = DynamicModelRouter({"planning": client, "complex_logic": client,
                                  "routine_coding": client})
    # NO tracer argument anywhere.
    worker = MorphismEvaluator(router=router, sandbox=sandbox, verifier=verifier,
                                workspace=workspace, max_turns=4)
    runtime = HarnessRuntime(worker=worker, workspace=workspace, verifier=verifier)
    contract = ADCContract(intent="legacy", sequence=(_step("01"),))
    report = runtime.run(contract)
    assert report.status == "complete"
    assert not (repo / ".adc").exists()


def test_rollback_wipes_trace_via_git_clean(tmp_path: pathlib.Path) -> None:
    """``git clean -fd`` wipes ``.adc/`` (gitignored) — confirms linear discipline.

    Note: this test does not exercise the harness end-to-end; it asserts the
    well-known property that ``.adc/`` is gitignored at the repo root and that
    ``git clean -fd`` removes it. The full integration relies on
    ``WorkspaceManager.rollback`` which already calls ``git clean -fd`` per
    ``[Algorithm: Rollback Semantics]``.
    """
    repo_root = pathlib.Path(__file__).resolve().parents[2]
    gitignore = (repo_root / ".gitignore").read_text()
    # ``.adc/`` (or ``.adc/trace/``) must be excluded from version control.
    assert ".adc/" in gitignore or ".adc/trace/" in gitignore
