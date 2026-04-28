"""AdcHarnessAgent — SCBench Agent ABC implementation.

Implements:
- ADC-IMPLEMENTS: adc-harness-scbench-agent-01      (AdcHarnessAgent)
- ADC-IMPLEMENTS: adc-harness-scbench-cons-01       (SCBench Owns The Session)
- ADC-IMPLEMENTS: adc-harness-scbench-cons-02       (Workspace Linear Per Checkpoint)
- ADC-IMPLEMENTS: adc-harness-scbench-impl-02       (plugin registration)

The plugin is a thin translation layer: per-checkpoint ``run(task)`` calls
translate the task to an ADCContract YAML in the session-owned workspace,
invoke ``guarded_invoke`` (which spawns the harness as a subprocess under a
``BudgetWatcher``), and map the 4-variant ``ManagerComputationResult`` to
the 3-variant ``CheckpointOutcome`` Coproduct. The workspace persists
ACROSS checkpoints by design — ``reset()`` clears LLM context, NOT the
filesystem (this is the most common adapter bug-class; see
``[Constraint: Workspace Linear Per Checkpoint, Not Across]
<adc-harness-scbench-cons-02>``).
"""
from __future__ import annotations

import pathlib
import subprocess
from typing import Any

from ..budget import BudgetCap, guarded_invoke
from ..domain import Escalation, ProofSuccess, TypeMismatch
from ..manager.bridge import CompilerPanic, ManagerComputationResult
from ..tracing.replay import replay
from ..tracing.summary import TraceSummary, summarize
from ._scbench_shims import (
    Agent,
    SCBENCH_AVAILABLE,
    SCBENCH_IMPORT_ERROR,
    register_agent,
)
from .artifacts import serialize_boundary_artifacts
from .config import ScbenchAgentConfig
from .outcomes import (
    CheckpointBudgetCapped,
    CheckpointFailure,
    CheckpointOutcome,
    CheckpointSuccess,
)
from .translation import translate_checkpoint_to_contract, write_contract_yaml
from .usage import apply_outcome_to_usage_tracker, trace_summary_to_token_usage


# ADC-IMPLEMENTS: adc-harness-scbench-agent-01
class AdcHarnessAgent(Agent):  # type: ignore[misc,valid-type]
    """SCBench plugin for the ADC Typed Harness.

    Lifecycle (all SCBench ABC overrides):
    - ``_from_config`` (classmethod): validate config type, build instance.
    - ``setup(session)``: capture the session's ``working_dir``; mkdir
      ``<workspace>/.adc/trace/``; reset checkpoint counter.
    - ``run(task)``: translate → ``guarded_invoke`` → record
      ``CheckpointOutcome`` → step the SCBench ``UsageTracker``.
    - ``reset()``: clear LLM context (does NOT touch workspace).
    - ``save_artifacts(path)``: copy trace/contract/summary into ``path``.
    - ``cleanup()``: release tracer (workspace cleanup is SCBench's job).
    """

    def __init__(
        self,
        problem_name: str,
        cost_limits: Any,
        pricing: Any,
        verbose: bool,
        harness_model_id: str,
        dispatcher_model_id: str,
        max_cost_usd_per_checkpoint: float,
        max_wall_seconds_per_checkpoint: int,
    ) -> None:
        super().__init__(
            agent_name="adc_harness",
            problem_name=problem_name,
            cost_limits=cost_limits,
            pricing=pricing,
            verbose=verbose,
        )
        self._harness_model_id = harness_model_id
        self._dispatcher_model_id = dispatcher_model_id
        self._max_cost_usd_per_checkpoint = float(max_cost_usd_per_checkpoint)
        self._max_wall_seconds_per_checkpoint = int(max_wall_seconds_per_checkpoint)

        # Lifecycle state populated in setup() / mutated in run().
        self._session: Any = None
        self._workspace_path: pathlib.Path = pathlib.Path(".")
        self._trace_dir: pathlib.Path = pathlib.Path(".")
        self._adc_dir: pathlib.Path = pathlib.Path(".")
        self._checkpoint_index: int = 0
        self._last_outcome: CheckpointOutcome | None = None
        self._last_outcome_note: str = ""
        # Tracer handle is parent-process JSONL; we don't open a writer in v1
        # (the harness subprocess writes its own trace via env vars). The
        # attribute is preserved so cleanup() can no-op it without raising.
        self._tracer: Any = None

    # ---------------- SCBench ABC: factory ----------------------------------

    @classmethod
    def _from_config(  # noqa: PLR0913 - SCBench ABC dictates this signature.
        cls,
        config: Any,
        model: Any,
        credential: Any,  # noqa: ARG003 - threaded through for parity, not used in v1
        problem_name: str,
        verbose: bool,
        image: Any = None,  # noqa: ARG003 - parity-only
        thinking_preset: Any = None,  # noqa: ARG003 - parity-only
        thinking_max_tokens: Any = None,  # noqa: ARG003 - parity-only
    ) -> "AdcHarnessAgent":
        """SCBench factory hook.

        Validates ``config`` is a ``ScbenchAgentConfig`` then constructs the
        agent. ``model.pricing`` is captured for cost estimation; the
        ``credential`` argument is parity-only in v1 (the harness's worker
        reads its own ``ANTHROPIC_API_KEY`` directly from the environment per
        ``[Tool: SandboxedEnvironment] <adc-harness-core-tool-02>``).
        """
        if not isinstance(config, ScbenchAgentConfig):
            raise TypeError(
                "AdcHarnessAgent requires ScbenchAgentConfig, got "
                f"{type(config).__name__}"
            )
        pricing = getattr(model, "pricing", None)
        cost_limits = getattr(config, "cost_limits", None)
        return cls(
            problem_name=problem_name,
            cost_limits=cost_limits,
            pricing=pricing,
            verbose=verbose,
            harness_model_id=config.harness_model_id,
            dispatcher_model_id=config.dispatcher_model_id,
            max_cost_usd_per_checkpoint=config.max_cost_usd_per_checkpoint,
            max_wall_seconds_per_checkpoint=config.max_wall_seconds_per_checkpoint,
        )

    # ---------------- SCBench ABC: lifecycle --------------------------------

    def setup(self, session: Any) -> None:
        """Capture the session-owned workspace path and prepare ``.adc/``.

        Per ``[Constraint: SCBench Owns The Session]
        <adc-harness-scbench-cons-01>`` we MUST NOT create our own workspace
        directory; we read ``session.working_dir`` (the actual SCBench API,
        verified against ``slop_code/execution/session.py`` line 206).
        """
        self._session = session
        # SCBench API verified against slop_code/execution/session.py:
        # ``Session.working_dir`` is a Path property exposing
        # ``self.workspace.working_dir``. The contract block 009 used the
        # placeholder name ``workspace_path``; the real attribute is
        # ``working_dir``. See refactor-9-scbench-impl spot-02 resolution.
        working_dir = getattr(session, "working_dir", None)
        if working_dir is None:
            raise AttributeError(
                "AdcHarnessAgent.setup: session.working_dir is required "
                "(SCBench's Session ABC). Got session of type "
                f"{type(session).__name__} with no working_dir attribute."
            )
        self._workspace_path = pathlib.Path(working_dir).resolve()
        self._adc_dir = self._workspace_path / ".adc"
        self._trace_dir = self._adc_dir / "trace"
        # Phase 9a fix #5 (mid-Stage 2 discovery): the harness's Workspace
        # snapshot/rollback machinery needs a git repo at the workspace
        # root. SCBench provides a tempfile.TemporaryDirectory with no git
        # init, so we initialize one here on first setup. Subsequent
        # checkpoints reuse the existing repo (workspace persists across
        # checkpoints per <adc-harness-scbench-cons-02>).
        self._ensure_git_repo(self._workspace_path)
        # Phase 9a fix #6 (mid-Stage 2 discovery): WorkspaceManager.rollback()
        # runs `git clean -fd` which wipes ALL untracked files, including
        # our own .adc/ metadata directory. Without protecting it, the
        # contract.yaml and trace.jsonl we wrote get destroyed before
        # save_artifacts can copy them to SCBench's output dir. Solution:
        # add .adc/ to .gitignore so `git clean -fd` skips it.
        gitignore = self._workspace_path / ".gitignore"
        existing = gitignore.read_text() if gitignore.exists() else ""
        if "/.adc/" not in existing and ".adc/" not in existing:
            new_content = existing + ("\n" if existing and not existing.endswith("\n") else "") + ".adc/\n"
            gitignore.write_text(new_content)
            # Stage + commit the .gitignore so it persists across rollbacks too.
            subprocess.run(
                ["git", "add", ".gitignore"],
                cwd=str(self._workspace_path), check=True, capture_output=True,
            )
            subprocess.run(
                ["git", "commit", "-q", "-m", "adc-harness: ignore .adc/"],
                cwd=str(self._workspace_path), check=True, capture_output=True,
            )
        self._adc_dir.mkdir(parents=True, exist_ok=True)
        self._trace_dir.mkdir(parents=True, exist_ok=True)
        self._checkpoint_index = 0
        self._last_outcome = None
        self._last_outcome_note = ""

    @staticmethod
    def _ensure_git_repo(workspace: pathlib.Path) -> None:
        """Init a git repo + initial commit at ``workspace`` if absent.

        Idempotent: a workspace with an existing ``.git`` directory and at
        least one commit is left untouched. A newly-initialized repo gets a
        zero-content `.adc/_init` placeholder so ``git commit`` has
        something to land on.
        """
        if (workspace / ".git").exists():
            # Verify there is at least one commit; otherwise create one.
            head = subprocess.run(
                ["git", "rev-parse", "--verify", "HEAD"],
                cwd=str(workspace),
                capture_output=True,
                text=True,
            )
            if head.returncode == 0 and head.stdout.strip():
                return
        else:
            subprocess.run(
                ["git", "init", "-q", "-b", "main"],
                cwd=str(workspace),
                check=True,
                capture_output=True,
            )
        # Configure local identity so `git commit` works in detached / CI
        # environments without global config.
        subprocess.run(
            ["git", "config", "user.email", "adc-harness@scbench.local"],
            cwd=str(workspace), check=True, capture_output=True,
        )
        subprocess.run(
            ["git", "config", "user.name", "adc-harness"],
            cwd=str(workspace), check=True, capture_output=True,
        )
        # Empty initial commit so HEAD resolves.
        subprocess.run(
            ["git", "commit", "--allow-empty", "-q", "-m", "adc-harness initial"],
            cwd=str(workspace), check=True, capture_output=True,
        )

    def run(self, task: str) -> None:
        """Per-checkpoint: translate task → contract → guarded invoke → outcome.

        Bumps the per-instance checkpoint counter, builds the contract from
        the task spec and the current workspace state, invokes the harness
        as a subprocess under a ``BudgetCap``, and dispatches the resulting
        4-variant ``ManagerComputationResult`` to the 3-variant
        ``CheckpointOutcome`` Coproduct. Steps the SCBench
        ``UsageTracker`` afterward.
        """
        self._checkpoint_index += 1
        checkpoint_id = f"ckpt-{self._checkpoint_index:03d}"

        contract = translate_checkpoint_to_contract(
            task=task,
            workspace=self._workspace_path,
            checkpoint_index=self._checkpoint_index,
            last_outcome_note=self._last_outcome_note,
        )

        contract_path = self._adc_dir / f"{checkpoint_id}.contract.yaml"
        write_contract_yaml(contract, contract_path)

        cap = BudgetCap(
            max_cost_usd=self._max_cost_usd_per_checkpoint,
            max_wall_seconds=self._max_wall_seconds_per_checkpoint,
        )

        manager_result, budget_report = guarded_invoke(
            contract_path=contract_path,
            cap=cap,
            trace_dir=self._trace_dir,
            run_id=checkpoint_id,
            # Phase 9a fix #4: pin worker cwd to the SCBench-owned workspace.
            # Without this the worker inherits the SCBench launcher's cwd
            # (the slop-code repo) and the baseline gate floods the LLM with
            # thousands of unrelated files.
            cwd=self._workspace_path,
        )

        outcome = self._map_manager_result_to_outcome(
            manager_result=manager_result,
            budget_report=budget_report,
            checkpoint_id=checkpoint_id,
        )
        self._last_outcome = outcome
        self._last_outcome_note = self._render_last_outcome_note(outcome)

        # Step the SCBench UsageTracker. The base ``Agent`` shim populates
        # ``self.usage`` in __init__; real SCBench's Agent does the same.
        if getattr(self, "usage", None) is not None:
            apply_outcome_to_usage_tracker(self.usage, outcome)

    def reset(self) -> None:
        """Clear LLM context. Does NOT touch the workspace.

        Per ``[Constraint: Workspace Linear Per Checkpoint, Not Across]
        <adc-harness-scbench-cons-02>``, the workspace persists across
        checkpoints — that is the entire point of SCBench. Touching the
        filesystem here would silently inflate ProofSuccess rates while
        destroying the metric SCBench exists to capture.
        """
        # In v1 the harness's worker is spawned fresh per ``run()`` call by
        # ``guarded_invoke``, so there is no in-process LLM context to clear.
        # The hook is preserved for forward compatibility (e.g., when a
        # future contract adds a long-lived inference session).
        self._tracer = None

    def save_artifacts(self, path: Any) -> None:
        """Copy this checkpoint's trace + contract + summary into ``path``."""
        checkpoint_id = f"ckpt-{self._checkpoint_index:03d}"
        serialize_boundary_artifacts(
            artifacts_path=pathlib.Path(path),
            workspace=self._workspace_path,
            checkpoint_id=checkpoint_id,
            last_outcome=self._last_outcome,
        )

    def cleanup(self) -> None:
        """Release tracer state. Workspace cleanup is SCBench's job."""
        self._tracer = None

    # ---------------- internal mapping helpers ------------------------------

    def _summarize_run(self, checkpoint_id: str) -> TraceSummary:
        """Replay this checkpoint's trace and summarize."""
        trace_path = self._trace_dir / f"run-{checkpoint_id}.jsonl"
        timeline = replay(trace_path)
        return summarize(
            timeline,
            run_id=checkpoint_id,
            contract_id=f"scbench/{checkpoint_id}",
            workspace=self._workspace_path,
        )

    def _map_manager_result_to_outcome(
        self,
        manager_result: ManagerComputationResult,
        budget_report: Any,
        checkpoint_id: str,
    ) -> CheckpointOutcome:
        """4-variant manager-side dispatch → 3-variant CheckpointOutcome.

        Static exhaustiveness over ``ManagerComputationResult`` (which has
        4 variants per Phase 7.5) is enforced by ``MatchExhaustivenessChecker``
        with the ``"ManagerComputationResult"`` registry entry.

        ``CompilerPanic`` is the disambiguation point: a panic with a
        triggered ``BudgetReport`` becomes ``CheckpointBudgetCapped``;
        otherwise it becomes a ``CheckpointFailure(kind="compiler_panic")``.
        """
        match manager_result:
            case ProofSuccess(git_sha=sha):
                summary = self._summarize_run(checkpoint_id)
                tokens = trace_summary_to_token_usage(summary)
                return CheckpointSuccess(
                    checkpoint_id=checkpoint_id,
                    harness_proof_sha=sha,
                    trace_summary=summary,
                    usage=tokens,
                )
            case TypeMismatch():
                summary = self._summarize_run(checkpoint_id)
                return CheckpointFailure(
                    checkpoint_id=checkpoint_id,
                    harness_outcome_kind="type_mismatch",
                    trace_path=self._trace_dir / f"run-{checkpoint_id}.jsonl",
                    usage=trace_summary_to_token_usage(summary),
                    cost_usd=float(summary.total_cost_usd),
                    trace_summary=summary,
                )
            case Escalation():
                summary = self._summarize_run(checkpoint_id)
                return CheckpointFailure(
                    checkpoint_id=checkpoint_id,
                    harness_outcome_kind="escalation",
                    trace_path=self._trace_dir / f"run-{checkpoint_id}.jsonl",
                    usage=trace_summary_to_token_usage(summary),
                    cost_usd=float(summary.total_cost_usd),
                    trace_summary=summary,
                )
            case CompilerPanic():
                triggered = bool(getattr(budget_report, "triggered", False))
                reason = str(getattr(budget_report, "reason", "") or "")
                if triggered and reason in {"cost_exceeded", "wall_exceeded"}:
                    summary = self._summarize_run(checkpoint_id)
                    cap_kind = "cost" if reason == "cost_exceeded" else "wall"
                    return CheckpointBudgetCapped(
                        checkpoint_id=checkpoint_id,
                        cap_kind=cap_kind,
                        partial_usage=trace_summary_to_token_usage(summary),
                        cost_usd=float(summary.total_cost_usd),
                        trace_summary=summary,
                    )
                summary = self._summarize_run(checkpoint_id)
                return CheckpointFailure(
                    checkpoint_id=checkpoint_id,
                    harness_outcome_kind="compiler_panic",
                    trace_path=self._trace_dir / f"run-{checkpoint_id}.jsonl",
                    usage=trace_summary_to_token_usage(summary),
                    cost_usd=float(summary.total_cost_usd),
                    trace_summary=summary,
                )

    @staticmethod
    def _render_last_outcome_note(outcome: CheckpointOutcome) -> str:
        """Produce a one-line note summarizing the prior checkpoint's outcome.

        Threaded into the next checkpoint's baseline-gate description for
        context hygiene per <adc-harness-scbench-algo-01>. Match is exhaustive
        over the 3-variant ``CheckpointOutcome`` Coproduct.
        """
        match outcome:
            case CheckpointSuccess(checkpoint_id=cid, harness_proof_sha=sha):
                return f"Prior checkpoint {cid} succeeded at sha={sha[:12]}."
            case CheckpointFailure(checkpoint_id=cid, harness_outcome_kind=kind):
                return f"Prior checkpoint {cid} failed: {kind}."
            case CheckpointBudgetCapped(checkpoint_id=cid, cap_kind=cap_kind):
                return f"Prior checkpoint {cid} hit {cap_kind} budget cap."


# ---------------------------------------------------------------------------
# Module-level registration. When SCBench is installed, this populates
# ``slop_code.agent_runner.registry._AGENT_REGISTRY`` so that
# ``slop-code run --agent adc_harness`` dispatches here. When SCBench is
# absent, the shim's ``register_agent`` is a no-op.
# ---------------------------------------------------------------------------

# ADC-IMPLEMENTS: adc-harness-scbench-impl-02
register_agent("adc_harness", AdcHarnessAgent)


__all__ = [
    "AdcHarnessAgent",
    "SCBENCH_AVAILABLE",
    "SCBENCH_IMPORT_ERROR",
]
