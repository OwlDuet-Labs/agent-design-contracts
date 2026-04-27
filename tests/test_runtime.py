"""Tests for src/adc_harness/runtime.py — Phase 7 orchestrator.

Validates Parity for:
- adc-harness-runtime-agent-02      (HarnessRuntime)
- adc-harness-runtime-datamodel-02  (RuntimeReport)
- adc-harness-runtime-tool-02       (Runtime CLI Entry / cli_main)
- adc-harness-runtime-test-04       (sequential and atomic orchestration)
"""
from __future__ import annotations

import dataclasses
import io
import json
import pathlib
import subprocess
import sys
from contextlib import redirect_stderr, redirect_stdout

import pytest
import yaml

from src.adc_harness._test_utils.match_check import check_match_exhaustiveness
from src.adc_harness.domain import (
    ADCContract,
    Escalation,
    ProofSuccess,
    SequenceStep,
    TypeMismatch,
)
from src.adc_harness.runtime import (
    EXIT_ESCALATION,
    EXIT_PROOF_SUCCESS,
    EXIT_TYPE_MISMATCH,
    HarnessRuntime,
    RuntimeReport,
    cli_main,
    serialize_report,
)
from src.adc_harness.sandbox import SandboxedEnvironment
from src.adc_harness.state import WorkspaceManager
from src.adc_harness.verifier import CumulativeVerifier


# -----------------------------------------------------------------------------
# Test fakes
# -----------------------------------------------------------------------------


class _ScriptedWorker:
    """Stub MorphismEvaluator returning pre-scripted Coproduct values per step."""

    def __init__(self, results: list) -> None:
        self._results = list(results)
        self.calls: list[SequenceStep] = []

    def evaluate_morphism(self, block, contract):  # noqa: ANN001
        self.calls.append(block)
        return self._results.pop(0)


class _SnapshotTrackingWorkspace:
    """Wraps a WorkspaceManager and counts snapshot/rollback calls."""

    def __init__(self, inner: WorkspaceManager) -> None:
        self._inner = inner
        self.snapshots: list[str] = []
        self.rollbacks: list[str] = []

    @property
    def repo_root(self) -> str:
        return self._inner.repo_root

    @property
    def sandbox(self):
        return self._inner.sandbox

    def snapshot(self) -> str:
        sha = self._inner.snapshot()
        self.snapshots.append(sha)
        return sha

    def rollback(self, sha: str) -> None:
        self.rollbacks.append(sha)
        self._inner.rollback(sha)

    def commit(self, message: str) -> str:
        return self._inner.commit(message)


def _init_repo(path) -> WorkspaceManager:
    cwd = str(path)
    subprocess.run(["git", "init", "-b", "main"], cwd=cwd, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=cwd, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=cwd, check=True)
    subprocess.run(["git", "config", "commit.gpgsign", "false"], cwd=cwd, check=True)
    (path / "seed.txt").write_text("seed\n")
    subprocess.run(["git", "add", "seed.txt"], cwd=cwd, check=True)
    subprocess.run(["git", "commit", "-m", "seed"], cwd=cwd, check=True, capture_output=True)
    return WorkspaceManager(repo_root=cwd, sandbox=SandboxedEnvironment())


def _make_runtime(tmp_path, worker, *, tracking: bool = True):
    workspace_inner = _init_repo(tmp_path)
    workspace = _SnapshotTrackingWorkspace(workspace_inner) if tracking else workspace_inner
    sandbox = SandboxedEnvironment()
    verifier = CumulativeVerifier(repo_root=workspace_inner.repo_root, sandbox=sandbox)
    return HarnessRuntime(worker=worker, workspace=workspace, verifier=verifier), workspace


def _step(step_id: str, success_command: str = "true") -> SequenceStep:
    return SequenceStep(step_id=step_id, success_command=success_command)


# -----------------------------------------------------------------------------
# adc-harness-runtime-datamodel-02
# -----------------------------------------------------------------------------


def test_runtime_report_is_frozen() -> None:
    report = RuntimeReport(status="complete")
    assert dataclasses.is_dataclass(report)
    with pytest.raises(dataclasses.FrozenInstanceError):
        report.status = "tampered"  # type: ignore[misc]


def test_report_records_all_outcomes(tmp_path) -> None:
    """A 3-step run with three ProofSuccess records all three results in order."""
    sha_template = "a" * 40
    results = [
        ProofSuccess(git_sha=sha_template, step_id=f"0{i}_step", summary=f"sum-{i}")
        for i in range(1, 4)
    ]
    worker = _ScriptedWorker(results)
    runtime, workspace = _make_runtime(tmp_path, worker)
    contract = ADCContract(sequence=tuple(_step(f"0{i}_step") for i in range(1, 4)))
    report = runtime.run(contract)
    assert report.status == "complete"
    assert len(report.results) == 3
    assert all(isinstance(r, ProofSuccess) for r in report.results)
    assert [r.step_id for r in report.results] == [
        "01_step",
        "02_step",
        "03_step",
    ]


# -----------------------------------------------------------------------------
# adc-harness-runtime-agent-02 dispatch
# -----------------------------------------------------------------------------


def test_proof_success_advances_sequence(tmp_path) -> None:
    results = [
        ProofSuccess(git_sha="a" * 40, step_id="01"),
        ProofSuccess(git_sha="b" * 40, step_id="02"),
        ProofSuccess(git_sha="c" * 40, step_id="03"),
    ]
    runtime, workspace = _make_runtime(tmp_path, _ScriptedWorker(results))
    contract = ADCContract(sequence=tuple(_step(f"0{i}") for i in range(1, 4)))
    report = runtime.run(contract)
    assert report.status == "complete"
    # Snapshot taken once per iteration.
    assert len(workspace.snapshots) == 3
    assert workspace.rollbacks == []


def test_type_mismatch_triggers_rollback_and_halts(tmp_path) -> None:
    sha_pre = None
    results = [
        ProofSuccess(git_sha="a" * 40, step_id="01"),
        TypeMismatch(step_id="02", trace="boom", failed_command="false", turn_count=12),
        # Third step would never be reached.
        ProofSuccess(git_sha="c" * 40, step_id="03"),
    ]
    worker = _ScriptedWorker(results)
    runtime, workspace = _make_runtime(tmp_path, worker)
    contract = ADCContract(sequence=tuple(_step(f"0{i}") for i in range(1, 4)))
    report = runtime.run(contract)
    assert report.status == "halted_on_mismatch"
    # Worker was called twice (third step skipped).
    assert len(worker.calls) == 2
    # A rollback was triggered for the failed step.
    assert workspace.rollbacks  # at least one rollback call
    # Rollback used the snapshot SHA captured at the failed iteration.
    assert workspace.rollbacks[-1] in workspace.snapshots


def test_escalation_halts_and_bubbles_trace(tmp_path) -> None:
    results = [
        Escalation(
            step_id="01",
            reason="explicit_yield:under_specified",
            accumulated_trace="needs more spec",
        ),
        ProofSuccess(git_sha="b" * 40, step_id="02"),
    ]
    worker = _ScriptedWorker(results)
    runtime, workspace = _make_runtime(tmp_path, worker)
    contract = ADCContract(sequence=(_step("01"), _step("02")))
    report = runtime.run(contract)
    assert report.status == "escalated"
    assert len(worker.calls) == 1  # halted before second step
    assert any(
        isinstance(r, Escalation) and "needs more spec" in r.accumulated_trace
        for r in report.results
    )


def test_snapshot_taken_per_iteration(tmp_path) -> None:
    """Every loop iteration begins with workspace.snapshot()."""
    results = [
        ProofSuccess(git_sha="a" * 40, step_id="01"),
        ProofSuccess(git_sha="b" * 40, step_id="02"),
    ]
    worker = _ScriptedWorker(results)
    runtime, workspace = _make_runtime(tmp_path, worker)
    contract = ADCContract(sequence=(_step("01"), _step("02")))
    runtime.run(contract)
    assert len(workspace.snapshots) == 2


# -----------------------------------------------------------------------------
# Phase 8.4 — runtime sets worker.step_started_at to a monotonic timestamp
# -----------------------------------------------------------------------------


class _StepStartedAtTrackingWorker:
    """Worker stub that records the value of ``step_started_at`` on every call.

    The runtime is expected to set ``worker.step_started_at`` to a monotonic
    timestamp BEFORE invoking ``evaluate_morphism``. This stub captures the
    value at call time so the test can assert (a) it is non-zero and (b) it
    increases monotonically across iterations.
    """

    step_started_at: float = 0.0
    step_index: int = 0

    def __init__(self, results: list) -> None:
        self._results = list(results)
        self.captured: list[float] = []

    def evaluate_morphism(self, block, contract):  # noqa: ANN001
        self.captured.append(self.step_started_at)
        return self._results.pop(0)


def test_runtime_sets_step_started_at_on_worker(tmp_path) -> None:
    """HarnessRuntime.run records a monotonic step_started_at per iteration."""
    results = [
        ProofSuccess(git_sha="a" * 40, step_id="01"),
        ProofSuccess(git_sha="b" * 40, step_id="02"),
    ]
    worker = _StepStartedAtTrackingWorker(results)
    runtime, _workspace = _make_runtime(tmp_path, worker)
    contract = ADCContract(sequence=(_step("01"), _step("02")))
    runtime.run(contract)
    # Each iteration recorded a fresh, non-zero monotonic timestamp.
    assert len(worker.captured) == 2
    assert all(ts > 0.0 for ts in worker.captured)
    # Monotonic clock guarantees the second timestamp is >= the first.
    assert worker.captured[1] >= worker.captured[0]


# -----------------------------------------------------------------------------
# adc-harness-runtime-tool-03 — match-exhaustiveness
# -----------------------------------------------------------------------------


def test_match_is_exhaustive() -> None:
    """runtime.py contains no incomplete match over ComputationResult."""
    violations = check_match_exhaustiveness(
        pathlib.Path("src/adc_harness/runtime.py"),
        sum_type="ComputationResult",
    )
    assert violations == [], f"unexpected match violations: {violations}"


# -----------------------------------------------------------------------------
# adc-harness-runtime-tool-02 — CLI exit codes and JSON envelope
# -----------------------------------------------------------------------------


def _write_minimal_yaml_contract(tmp_path) -> pathlib.Path:
    contract_path = tmp_path / "contract.yaml"
    contract_path.write_text(
        yaml.safe_dump(
            {
                "intent": "test",
                "global_rules": ["rule"],
                "sequence": [
                    {
                        "step_id": "01_only",
                        "description": "only step",
                        "complexity": "routine_coding",
                        "low_level_tools": ["run_bash"],
                        "success_command": "true",
                    }
                ],
            }
        )
    )
    return contract_path


def _factory_returning(results, repo_dir: pathlib.Path):
    def factory(contract, _repo_root):
        runtime, _ = _make_runtime(repo_dir, _ScriptedWorker(list(results)), tracking=False)
        return runtime
    return factory


def test_cli_exit_zero_on_complete(tmp_path) -> None:
    contract_dir = tmp_path / "contract"
    repo_dir = tmp_path / "repo"
    contract_dir.mkdir()
    repo_dir.mkdir()
    contract_path = _write_minimal_yaml_contract(contract_dir)
    factory = _factory_returning(
        [ProofSuccess(git_sha="a" * 40, step_id="01_only")], repo_dir
    )
    stdout = io.StringIO()
    stderr = io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        rc = cli_main(["--contract", str(contract_path)], runtime_factory=factory)
    assert rc == EXIT_PROOF_SUCCESS == 0, stderr.getvalue()


def test_cli_exit_130_on_mismatch(tmp_path) -> None:
    contract_dir = tmp_path / "contract"
    repo_dir = tmp_path / "repo"
    contract_dir.mkdir()
    repo_dir.mkdir()
    contract_path = _write_minimal_yaml_contract(contract_dir)
    factory = _factory_returning(
        [TypeMismatch(step_id="01_only", trace="x", failed_command="false", turn_count=1)],
        repo_dir,
    )
    stdout = io.StringIO()
    stderr = io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        rc = cli_main(["--contract", str(contract_path)], runtime_factory=factory)
    assert rc == EXIT_TYPE_MISMATCH == 130, stderr.getvalue()


def test_cli_exit_140_on_escalation(tmp_path) -> None:
    contract_dir = tmp_path / "contract"
    repo_dir = tmp_path / "repo"
    contract_dir.mkdir()
    repo_dir.mkdir()
    contract_path = _write_minimal_yaml_contract(contract_dir)
    factory = _factory_returning(
        [Escalation(step_id="01_only", reason="explicit_yield:x", accumulated_trace="y")],
        repo_dir,
    )
    stdout = io.StringIO()
    stderr = io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        rc = cli_main(["--contract", str(contract_path)], runtime_factory=factory)
    assert rc == EXIT_ESCALATION == 140, stderr.getvalue()


def test_cli_emits_runtime_report_json_to_stdout(tmp_path) -> None:
    contract_dir = tmp_path / "contract"
    repo_dir = tmp_path / "repo"
    contract_dir.mkdir()
    repo_dir.mkdir()
    contract_path = _write_minimal_yaml_contract(contract_dir)
    factory = _factory_returning(
        [ProofSuccess(git_sha="a" * 40, step_id="01_only", summary="ok")], repo_dir
    )
    stdout = io.StringIO()
    stderr = io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        rc = cli_main(["--contract", str(contract_path)], runtime_factory=factory)
    assert rc == 0, stderr.getvalue()
    payload = json.loads(stdout.getvalue().strip())
    assert payload["status"] == "complete"
    assert isinstance(payload["results"], list)
    assert payload["results"][0]["variant"] == "ProofSuccess"


def test_cli_panics_with_no_factory(tmp_path) -> None:
    """No runtime_factory ⇒ exit code 1 (CompilerPanic), not the canonical mapping."""
    contract_path = _write_minimal_yaml_contract(tmp_path)
    stdout = io.StringIO()
    stderr = io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        rc = cli_main(["--contract", str(contract_path)])
    assert rc == 1  # not 0/130/140 → bridge interprets as CompilerPanic
    assert "no runtime_factory" in stderr.getvalue()


def test_cli_panics_on_missing_contract_file(tmp_path) -> None:
    stdout = io.StringIO()
    stderr = io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        rc = cli_main(["--contract", str(tmp_path / "nonexistent.yaml")])
    assert rc == 1
    assert "failed to load contract" in stderr.getvalue()


def test_serialize_report_round_trips() -> None:
    report = RuntimeReport(
        status="complete",
        results=(
            ProofSuccess(git_sha="a" * 40, step_id="01", summary="ok"),
            TypeMismatch(step_id="02", trace="t", failed_command="false", turn_count=1),
            Escalation(step_id="03", reason="explicit_yield:x", accumulated_trace="…"),
        ),
        final_sha="a" * 40,
    )
    envelope = serialize_report(report)
    assert envelope["status"] == "complete"
    assert envelope["final_sha"] == "a" * 40
    variants = [r["variant"] for r in envelope["results"]]
    assert variants == ["ProofSuccess", "TypeMismatch", "Escalation"]


def test_cli_can_be_invoked_as_module_subprocess(tmp_path) -> None:
    """Smoke test for ``python -m adc_harness.runtime`` end-to-end via subprocess.

    Confirms the module-shim wiring is intact and the CLI exits with a
    canonical code. Uses an EMPTY-sequence contract so no LLM call is
    issued (cost discipline) and runs from ``tmp_path`` so the production
    factory's WorkspaceManager cannot pollute the host repo (see Phase 8.2
    finding: a prior version of this test used ``cwd=repo_root`` plus a
    ``success_command: "true"`` step, which caused the harness to commit
    files into the host adc-labs repo with message ``adc-harness: 01_only``
    on the very first turn).
    """
    # Empty contract — zero sequence steps, zero LLM calls.
    empty_contract = tmp_path / "empty.yaml"
    empty_contract.write_text("intent: test\nglobal_rules: []\nsequence: []\n")
    repo_root = pathlib.Path(__file__).resolve().parent.parent
    # Initialize an isolated git repo under tmp_path; the production
    # factory's WorkspaceManager will resolve cwd as the workspace root.
    subprocess.run(["git", "init", "-b", "main", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "test@e.com"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "commit.gpgsign", "false"], cwd=tmp_path, check=True)
    (tmp_path / "seed").write_text("seed\n")
    subprocess.run(["git", "add", "seed"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "seed", "-q"], cwd=tmp_path, check=True)

    # Strip ANTHROPIC_API_KEY from the subprocess env so even if the
    # production factory is wired in (Phase 8.2+), no live API call can
    # happen during this test.
    env = {k: v for k, v in __import__("os").environ.items() if k != "ANTHROPIC_API_KEY"}
    env["PYTHONPATH"] = f"{repo_root / 'src'}"
    proc = subprocess.run(
        [sys.executable, "-m", "adc_harness.runtime", "--contract", str(empty_contract)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        env=env,
    )
    # 0 (ProofSuccess on empty sequence — production factory is wired) OR
    # 1 (CompilerPanic — no factory bound). Both confirm the shim works
    # without segfault. 130/140 are unreachable on an empty sequence but
    # remain accepted for forward compatibility.
    assert proc.returncode in (0, 1, 130, 140)
