"""AdcHarnessAgent lifecycle + Coproduct mapping tests.

Covers TestScenarios:
- [adc-harness-scbench-test-01] Agent Lifecycle Smoke
- [adc-harness-scbench-test-02] CheckpointSuccess Coproduct Mapping
- [adc-harness-scbench-test-03] Budget Cap Triggers CheckpointBudgetCapped
- [adc-harness-scbench-test-04] Workspace Persists Across Checkpoints

All tests use a monkeypatched ``guarded_invoke`` so no LLM is invoked.
"""
from __future__ import annotations

import pathlib
from dataclasses import dataclass

import pytest

from src.adc_harness.budget.cap import BudgetReport
from src.adc_harness.domain import Escalation, ProofSuccess, TypeMismatch
from src.adc_harness.manager.bridge import CompilerPanic
from src.adc_harness.scbench import (
    AdcHarnessAgent,
    CheckpointBudgetCapped,
    CheckpointFailure,
    CheckpointSuccess,
    ScbenchAgentConfig,
)
from src.adc_harness.scbench._scbench_shims import _ShimUsageTracker

from .conftest import FakeModel, FakeSession


@dataclass
class _FakeGuarded:
    """Records the (contract_path, cap, trace_dir, run_id) tuple per call.

    Returns a configurable (manager_result, budget_report) pair. Also writes
    a minimal JSONL trace at the expected path so the agent's
    `_summarize_run` finds something to replay.
    """

    manager_result: object
    budget_report: BudgetReport
    trace_lines: list[str]

    def __call__(
        self,
        contract_path: pathlib.Path,
        cap,
        trace_dir: pathlib.Path,
        *,
        run_id: str = "",
        python_executable=None,
        cwd=None,
    ):
        # Materialize the trace JSONL the agent expects.
        trace_dir.mkdir(parents=True, exist_ok=True)
        (trace_dir / f"run-{run_id}.jsonl").write_text("\n".join(self.trace_lines) + "\n")
        return self.manager_result, self.budget_report


def _build_agent() -> AdcHarnessAgent:
    """Construct an agent without going through the SCBench factory."""
    return AdcHarnessAgent(
        problem_name="smoke",
        cost_limits=None,
        pricing=None,
        verbose=False,
        harness_model_id="claude-sonnet-4-6",
        dispatcher_model_id="claude-haiku-4-5",
        max_cost_usd_per_checkpoint=5.0,
        max_wall_seconds_per_checkpoint=600,
    )


def _trace_lines_with_usage(turns: int = 2, cost_per_turn: float = 0.025) -> list[str]:
    """Emit a minimal JSONL stream the harness's replay+summarize will accept.

    Event types are snake_case per ``src/adc_harness/tracing/events.py``'s
    ``_VARIANT_BY_EVENT_TYPE`` registry.
    """
    import json

    lines: list[str] = []
    lines.append(json.dumps({
        "event_type": "block_started",
        "event_schema_version": "1.0",
        "block_id": "b1",
        "step_index": 0,
        "started_at": 0.0,
    }))
    for i in range(turns):
        lines.append(json.dumps({
            "event_type": "turn_started",
            "event_schema_version": "1.0",
            "block_id": "b1",
            "turn_index": i,
            "started_at": 0.1 * (i + 1),
        }))
        lines.append(json.dumps({
            "event_type": "llm_usage",
            "event_schema_version": "1.0",
            "block_id": "b1",
            "turn_index": i,
            "model": "claude-sonnet-4-6",
            "input_tokens": 100,
            "output_tokens": 50,
            "cost_usd": cost_per_turn,
        }))
        lines.append(json.dumps({
            "event_type": "turn_ended",
            "event_schema_version": "1.0",
            "block_id": "b1",
            "turn_index": i,
            "ended_at": 0.2 * (i + 1),
        }))
    lines.append(json.dumps({
        "event_type": "block_ended",
        "event_schema_version": "1.0",
        "block_id": "b1",
        "step_index": 0,
        "outcome_kind": "proof_success",
        "ended_at": 1.0,
        "duration_ms": 1000,
    }))
    return lines


# ---------------------------------------------------------------------------
# Lifecycle smoke
# ---------------------------------------------------------------------------


def test_setup_resolves_session_working_dir(fake_session: FakeSession) -> None:
    agent = _build_agent()
    agent.setup(fake_session)
    assert agent._workspace_path == fake_session.working_dir.resolve()
    assert agent._trace_dir.exists()


def test_setup_initializes_git_repo_when_workspace_lacks_one(
    tmp_path: pathlib.Path,
) -> None:
    """Phase 9a fix #5: setup() ensures the workspace is a git repo with HEAD.

    SCBench provides bare temp dirs; the harness's Workspace
    snapshot/rollback needs ``git rev-parse HEAD``. Without this fix the
    worker subprocess crashes immediately with ``not a git repository``.
    """
    from .conftest import FakeSession

    workspace = tmp_path / "bare"
    workspace.mkdir()
    # No git init done.
    session = FakeSession(working_dir=workspace)
    agent = _build_agent()
    agent.setup(session)
    assert (workspace / ".git").exists()
    # Verify HEAD resolves to a commit.
    import subprocess as _sp
    result = _sp.run(
        ["git", "rev-parse", "--verify", "HEAD"],
        cwd=str(workspace), capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0
    assert result.stdout.strip()  # non-empty SHA


def test_setup_does_not_reinitialize_existing_git_repo(
    workspace_with_seed_repo: pathlib.Path,
) -> None:
    """If the workspace is already a git repo, setup does NOT git-init again.

    Phase 9a fix #6 may add a .gitignore commit on top — this is intentional
    to protect .adc/ from `git clean -fd`. The original HEAD must remain
    reachable in history; we don't re-init.
    """
    from .conftest import FakeSession

    import subprocess as _sp
    head_before = _sp.run(
        ["git", "rev-parse", "HEAD"],
        cwd=str(workspace_with_seed_repo), capture_output=True, text=True, check=True,
    ).stdout.strip()

    session = FakeSession(working_dir=workspace_with_seed_repo)
    agent = _build_agent()
    agent.setup(session)

    # The original commit must still be in history (no re-init).
    log = _sp.run(
        ["git", "log", "--format=%H"],
        cwd=str(workspace_with_seed_repo), capture_output=True, text=True, check=True,
    ).stdout.strip().splitlines()
    assert head_before in log, "setup() should preserve the existing commit in history"


def test_setup_adds_adc_to_gitignore(tmp_path: pathlib.Path) -> None:
    """Phase 9a fix #6: setup adds .adc/ to .gitignore so `git clean -fd` skips it.

    Without this, the harness's WorkspaceManager.rollback() runs git clean -fd
    which destroys our trace.jsonl + contract.yaml metadata BEFORE
    save_artifacts can copy them out.
    """
    from .conftest import FakeSession

    workspace = tmp_path / "ws"
    workspace.mkdir()
    session = FakeSession(working_dir=workspace)
    agent = _build_agent()
    agent.setup(session)

    gitignore = workspace / ".gitignore"
    assert gitignore.exists()
    body = gitignore.read_text()
    assert ".adc/" in body


def test_setup_idempotent_for_gitignore_when_adc_already_listed(
    tmp_path: pathlib.Path,
) -> None:
    """Re-running setup() doesn't append .adc/ twice if it's already present."""
    from .conftest import FakeSession
    import subprocess as _sp

    workspace = tmp_path / "ws"
    workspace.mkdir()
    _sp.run(["git", "init", "-q", "-b", "main"], cwd=str(workspace), check=True)
    _sp.run(["git", "config", "user.email", "x@x"], cwd=str(workspace), check=True)
    _sp.run(["git", "config", "user.name", "x"], cwd=str(workspace), check=True)
    (workspace / ".gitignore").write_text(".adc/\n")
    _sp.run(["git", "add", ".gitignore"], cwd=str(workspace), check=True)
    _sp.run(["git", "commit", "-q", "-m", "init"], cwd=str(workspace), check=True)

    session = FakeSession(working_dir=workspace)
    agent = _build_agent()
    agent.setup(session)

    body = (workspace / ".gitignore").read_text()
    # ".adc/" appears exactly once
    assert body.count(".adc/") == 1


def test_setup_raises_when_session_lacks_working_dir() -> None:
    agent = _build_agent()
    with pytest.raises(AttributeError):
        agent.setup(object())  # bare object has no working_dir


def test_lifecycle_smoke_two_checkpoints(
    fake_session: FakeSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Walk the full SCBench lifecycle with two checkpoints."""
    fake = _FakeGuarded(
        manager_result=ProofSuccess(git_sha="abc12345", step_id="01_implement_checkpoint", summary="ok"),
        budget_report=BudgetReport(triggered=False, reason="completed", final_cost_usd=0.05),
        trace_lines=_trace_lines_with_usage(),
    )
    monkeypatch.setattr("src.adc_harness.scbench.agent.guarded_invoke", fake)

    agent = _build_agent()
    agent.usage = _ShimUsageTracker()
    agent.setup(fake_session)

    agent.run("Add a function add(a, b).")
    artifacts1 = fake_session.working_dir / "artifacts1"
    agent.save_artifacts(artifacts1)
    agent.reset()

    agent.run("Add a function sub(a, b).")
    artifacts2 = fake_session.working_dir / "artifacts2"
    agent.save_artifacts(artifacts2)
    agent.cleanup()

    assert agent._checkpoint_index == 2
    assert agent._tracer is None
    assert (artifacts1 / "trace.jsonl").exists()
    assert (artifacts1 / "contract.yaml").exists()
    assert (artifacts1 / "summary.json").exists()
    assert (artifacts2 / "summary.json").exists()


# ---------------------------------------------------------------------------
# CheckpointSuccess mapping
# ---------------------------------------------------------------------------


def test_proof_success_records_checkpoint_success(
    fake_session: FakeSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _FakeGuarded(
        manager_result=ProofSuccess(git_sha="abc"),
        budget_report=BudgetReport(triggered=False, reason="completed", final_cost_usd=0.05),
        trace_lines=_trace_lines_with_usage(turns=1, cost_per_turn=0.05),
    )
    monkeypatch.setattr("src.adc_harness.scbench.agent.guarded_invoke", fake)
    agent = _build_agent()
    agent.usage = _ShimUsageTracker()
    agent.setup(fake_session)
    agent.run("Implement X.")

    assert isinstance(agent._last_outcome, CheckpointSuccess)
    assert agent._last_outcome.harness_proof_sha == "abc"
    assert agent._last_outcome.usage.input == 100  # one LLMUsage event
    assert agent._last_outcome.usage.output == 50
    assert agent.usage.cost == pytest.approx(0.05)


# ---------------------------------------------------------------------------
# CheckpointFailure mappings
# ---------------------------------------------------------------------------


def test_type_mismatch_records_checkpoint_failure(
    fake_session: FakeSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _FakeGuarded(
        manager_result=TypeMismatch(step_id="01_implement_checkpoint", trace="cmd failed"),
        budget_report=BudgetReport(triggered=False, reason="completed"),
        trace_lines=_trace_lines_with_usage(turns=1, cost_per_turn=0.02),
    )
    monkeypatch.setattr("src.adc_harness.scbench.agent.guarded_invoke", fake)
    agent = _build_agent()
    agent.usage = _ShimUsageTracker()
    agent.setup(fake_session)
    agent.run("Implement X.")

    assert isinstance(agent._last_outcome, CheckpointFailure)
    assert agent._last_outcome.harness_outcome_kind == "type_mismatch"


def test_escalation_records_checkpoint_failure(
    fake_session: FakeSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _FakeGuarded(
        manager_result=Escalation(step_id="01_implement_checkpoint", reason="thrashing"),
        budget_report=BudgetReport(triggered=False, reason="completed"),
        trace_lines=_trace_lines_with_usage(turns=2, cost_per_turn=0.01),
    )
    monkeypatch.setattr("src.adc_harness.scbench.agent.guarded_invoke", fake)
    agent = _build_agent()
    agent.usage = _ShimUsageTracker()
    agent.setup(fake_session)
    agent.run("Implement X.")
    assert isinstance(agent._last_outcome, CheckpointFailure)
    assert agent._last_outcome.harness_outcome_kind == "escalation"


# ---------------------------------------------------------------------------
# Budget cap variants
# ---------------------------------------------------------------------------


def test_budget_breach_records_checkpoint_budget_capped(
    fake_session: FakeSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cost-exceeded BudgetReport + CompilerPanic → CheckpointBudgetCapped(cost)."""
    fake = _FakeGuarded(
        manager_result=CompilerPanic(exit_code=-3, stderr_tail="budget_exceeded"),
        budget_report=BudgetReport(
            triggered=True, reason="cost_exceeded", final_cost_usd=5.50,
        ),
        trace_lines=_trace_lines_with_usage(turns=3, cost_per_turn=2.0),
    )
    monkeypatch.setattr("src.adc_harness.scbench.agent.guarded_invoke", fake)
    agent = _build_agent()
    agent.usage = _ShimUsageTracker()
    agent.setup(fake_session)
    agent.run("Implement X.")
    assert isinstance(agent._last_outcome, CheckpointBudgetCapped)
    assert agent._last_outcome.cap_kind == "cost"
    assert agent._last_outcome.partial_usage.input > 0


def test_wall_breach_records_checkpoint_budget_capped_wall(
    fake_session: FakeSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _FakeGuarded(
        manager_result=CompilerPanic(exit_code=-4, stderr_tail="wall exceeded"),
        budget_report=BudgetReport(
            triggered=True, reason="wall_exceeded", final_wall_seconds=605.0,
        ),
        trace_lines=_trace_lines_with_usage(turns=1, cost_per_turn=0.01),
    )
    monkeypatch.setattr("src.adc_harness.scbench.agent.guarded_invoke", fake)
    agent = _build_agent()
    agent.usage = _ShimUsageTracker()
    agent.setup(fake_session)
    agent.run("Implement X.")
    assert isinstance(agent._last_outcome, CheckpointBudgetCapped)
    assert agent._last_outcome.cap_kind == "wall"


def test_compiler_panic_distinguished_from_budget_breach(
    fake_session: FakeSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CompilerPanic without a triggered BudgetReport → CheckpointFailure(panic)."""
    fake = _FakeGuarded(
        manager_result=CompilerPanic(exit_code=137, stderr_tail="OOM"),
        budget_report=BudgetReport(triggered=False, reason="subprocess_crashed"),
        trace_lines=_trace_lines_with_usage(turns=1),
    )
    monkeypatch.setattr("src.adc_harness.scbench.agent.guarded_invoke", fake)
    agent = _build_agent()
    agent.usage = _ShimUsageTracker()
    agent.setup(fake_session)
    agent.run("Implement X.")
    assert isinstance(agent._last_outcome, CheckpointFailure)
    assert agent._last_outcome.harness_outcome_kind == "compiler_panic"


# ---------------------------------------------------------------------------
# Workspace persistence
# ---------------------------------------------------------------------------


def test_workspace_persists_across_checkpoints(
    fake_session: FakeSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The most load-bearing test: reset() does NOT touch the workspace."""
    # Simulate the harness writing a file during checkpoint 1.
    workspace = fake_session.working_dir
    fake = _FakeGuarded(
        manager_result=ProofSuccess(git_sha="abc"),
        budget_report=BudgetReport(triggered=False, reason="completed"),
        trace_lines=_trace_lines_with_usage(turns=1),
    )

    def fake_with_side_effect(contract_path, cap, trace_dir, *, run_id="", python_executable=None, cwd=None):
        # Write a file representing the harness's work on this checkpoint.
        (workspace / "calc.py").write_text("def add(a, b): return a + b\n")
        return fake(contract_path, cap, trace_dir, run_id=run_id, python_executable=python_executable, cwd=cwd)

    monkeypatch.setattr("src.adc_harness.scbench.agent.guarded_invoke", fake_with_side_effect)
    agent = _build_agent()
    agent.usage = _ShimUsageTracker()
    agent.setup(fake_session)

    agent.run("Add add().")
    assert (workspace / "calc.py").exists()
    agent.reset()
    # Critical: workspace file MUST persist after reset.
    assert (workspace / "calc.py").exists()
    assert (workspace / "calc.py").read_text() == "def add(a, b): return a + b\n"

    agent.run("Add sub().")
    # Still exists after a second checkpoint.
    assert (workspace / "calc.py").exists()


def test_reset_clears_tracer_but_not_filesystem(
    fake_session: FakeSession,
) -> None:
    agent = _build_agent()
    agent.setup(fake_session)
    agent._tracer = "anything"
    # Drop a file in the workspace.
    (fake_session.working_dir / "marker.txt").write_text("present")
    agent.reset()
    assert agent._tracer is None
    assert (fake_session.working_dir / "marker.txt").exists()


def test_reset_does_not_call_workspace_rollback(
    fake_session: FakeSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """reset() must NOT invoke any workspace-rollback path."""
    rollback_calls: list[str] = []

    # Spy on any subprocess.run invocation that looks like a git reset.
    import subprocess as _sp

    real_run = _sp.run

    def spy(*args, **kwargs):
        argv = args[0] if args else kwargs.get("args", [])
        if isinstance(argv, (list, tuple)) and any("reset" in str(a) for a in argv):
            rollback_calls.append(str(argv))
        return real_run(*args, **kwargs)

    monkeypatch.setattr("subprocess.run", spy)

    agent = _build_agent()
    agent.setup(fake_session)
    agent.reset()
    assert rollback_calls == []


# ---------------------------------------------------------------------------
# from_config factory
# ---------------------------------------------------------------------------


def test_from_config_validates_config_type() -> None:
    """_from_config rejects non-ScbenchAgentConfig inputs."""
    with pytest.raises(TypeError):
        AdcHarnessAgent._from_config(
            config=object(),
            model=FakeModel(),
            credential=None,
            problem_name="x",
            verbose=False,
        )


def test_from_config_constructs_agent_with_field_pass_through() -> None:
    config = ScbenchAgentConfig(
        max_cost_usd_per_checkpoint=2.5,
        max_wall_seconds_per_checkpoint=120,
    )
    agent = AdcHarnessAgent._from_config(
        config=config,
        model=FakeModel(),
        credential=None,
        problem_name="prob",
        verbose=False,
    )
    assert isinstance(agent, AdcHarnessAgent)
    assert agent._max_cost_usd_per_checkpoint == 2.5
    assert agent._max_wall_seconds_per_checkpoint == 120
    assert agent._harness_model_id == "claude-sonnet-4-6"
