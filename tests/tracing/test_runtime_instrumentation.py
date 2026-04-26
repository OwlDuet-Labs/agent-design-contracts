"""Tests for HarnessRuntime + Tracer wiring (Phase 8 instrumentation).

Validates Parity for:
- adc-harness-tracing-algo-02 (RuntimeInstrumentation — RollbackPerformed)
"""
from __future__ import annotations

import pathlib
import subprocess

from src.adc_harness.domain import (
    ADCContract,
    Escalation,
    ProofSuccess,
    SequenceStep,
    TypeMismatch,
)
from src.adc_harness.runtime import HarnessRuntime
from src.adc_harness.sandbox import SandboxedEnvironment
from src.adc_harness.state import WorkspaceManager
from src.adc_harness.tracing import (
    NullTracer,
    RollbackPerformed,
    Tracer,
    replay,
)
from src.adc_harness.verifier import CumulativeVerifier


class _ScriptedWorker:
    def __init__(self, results: list) -> None:
        self._results = list(results)
        self.calls: list = []
        self.step_index: int = 0

    def evaluate_morphism(self, block, contract):  # noqa: ANN001
        self.calls.append(block)
        return self._results.pop(0)


def _init_repo(path: pathlib.Path) -> WorkspaceManager:
    path.mkdir(parents=True, exist_ok=True)
    cwd = str(path)
    subprocess.run(["git", "init", "-b", "main"], cwd=cwd, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@e.com"], cwd=cwd, check=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=cwd, check=True)
    subprocess.run(["git", "config", "commit.gpgsign", "false"], cwd=cwd, check=True)
    (path / "seed.txt").write_text("seed\n")
    subprocess.run(["git", "add", "seed.txt"], cwd=cwd, check=True)
    subprocess.run(["git", "commit", "-m", "seed"], cwd=cwd, check=True, capture_output=True)
    return WorkspaceManager(repo_root=cwd, sandbox=SandboxedEnvironment())


def _make_runtime(tmp_path, worker, *, tracer=None):
    workspace = _init_repo(tmp_path)
    sandbox = SandboxedEnvironment()
    verifier = CumulativeVerifier(repo_root=workspace.repo_root, sandbox=sandbox)
    return HarnessRuntime(worker=worker, workspace=workspace, verifier=verifier,
                          tracer=tracer), workspace


def _step(step_id: str) -> SequenceStep:
    return SequenceStep(step_id=step_id, success_command="true")


# adc-harness-tracing-algo-02
def test_default_runtime_tracer_is_null(tmp_path: pathlib.Path) -> None:
    """Construction without a tracer uses NullTracer (no files)."""
    runtime, _ws = _make_runtime(tmp_path, _ScriptedWorker([
        ProofSuccess(git_sha="a" * 40, step_id="01"),
    ]))
    assert isinstance(runtime.tracer, NullTracer)


def test_runtime_emits_rollback_on_type_mismatch(tmp_path: pathlib.Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    trace_dir = tmp_path / "trace"
    tracer = Tracer(trace_dir, run_id="rt1")
    worker = _ScriptedWorker([
        TypeMismatch(step_id="01", trace="boom",
                     failed_command="false", turn_count=12),
    ])
    runtime, _ws = _make_runtime(repo, worker, tracer=tracer)
    contract = ADCContract(sequence=(_step("01"),))
    runtime.run(contract)
    tracer.close()
    timeline = replay(trace_dir / "run-rt1.jsonl")
    rollbacks = [e for e in timeline.events if isinstance(e, RollbackPerformed)]
    assert len(rollbacks) == 1
    assert rollbacks[0].block_id == "01"
    # The to_sha is a real 40-char SHA from the snapshot.
    assert len(rollbacks[0].to_sha) == 40


def test_runtime_emits_rollback_on_escalation(tmp_path: pathlib.Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    trace_dir = tmp_path / "trace"
    tracer = Tracer(trace_dir, run_id="rt2")
    worker = _ScriptedWorker([
        Escalation(step_id="01", reason="explicit_yield:x",
                   accumulated_trace="needs help"),
    ])
    runtime, _ws = _make_runtime(repo, worker, tracer=tracer)
    contract = ADCContract(sequence=(_step("01"),))
    runtime.run(contract)
    tracer.close()
    timeline = replay(trace_dir / "run-rt2.jsonl")
    rollbacks = [e for e in timeline.events if isinstance(e, RollbackPerformed)]
    assert len(rollbacks) == 1
    assert rollbacks[0].block_id == "01"


def test_runtime_does_not_emit_rollback_on_proof_success(
    tmp_path: pathlib.Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    trace_dir = tmp_path / "trace"
    tracer = Tracer(trace_dir, run_id="rt3")
    worker = _ScriptedWorker([
        ProofSuccess(git_sha="a" * 40, step_id="01"),
    ])
    runtime, _ws = _make_runtime(repo, worker, tracer=tracer)
    contract = ADCContract(sequence=(_step("01"),))
    runtime.run(contract)
    tracer.close()
    timeline = replay(trace_dir / "run-rt3.jsonl")
    rollbacks = [e for e in timeline.events if isinstance(e, RollbackPerformed)]
    assert len(rollbacks) == 0


def test_runtime_updates_worker_step_index(tmp_path: pathlib.Path) -> None:
    """Runtime sets worker.step_index to the loop index before each call."""
    repo = tmp_path / "repo"
    repo.mkdir()
    indices_seen: list[int] = []

    class _ProbeWorker(_ScriptedWorker):
        def evaluate_morphism(self, block, contract):  # noqa: ANN001
            indices_seen.append(self.step_index)
            return super().evaluate_morphism(block, contract)

    worker = _ProbeWorker([
        ProofSuccess(git_sha="a" * 40, step_id="01"),
        ProofSuccess(git_sha="b" * 40, step_id="02"),
    ])
    runtime, _ws = _make_runtime(repo, worker)
    contract = ADCContract(sequence=(_step("01"), _step("02")))
    runtime.run(contract)
    assert indices_seen == [0, 1]


def test_runtime_run_completes_with_null_tracer(tmp_path: pathlib.Path) -> None:
    """Default tracer path produces a normal report and no files."""
    repo = tmp_path / "repo"
    repo.mkdir()
    worker = _ScriptedWorker([ProofSuccess(git_sha="a" * 40, step_id="01")])
    runtime, _ws = _make_runtime(repo, worker)  # no tracer
    contract = ADCContract(sequence=(_step("01"),))
    report = runtime.run(contract)
    assert report.status == "complete"
    assert not (repo / ".adc").exists()
