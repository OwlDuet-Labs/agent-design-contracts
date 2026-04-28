---
contract_id: "adc-harness-scbench-009"
title: "ADC Harness — SCBench Agent Plugin"
author: "ADC Framework"
status: "proposed"
version: 1.0
created_date: "2026-04-27"
last_updated: "2026-04-27"
---

### [Rationale: SCBench as the Iteration Measurement Substrate] <adc-harness-scbench-rat-01>
The harness from contracts 001–008 needs an external benchmark substrate to measure
"code erosion under iterative specification refinement" against published baselines.
Phase 8.5 wired `adc-harness` into `iterate-bench` (`/Volumes/X10/owl/adc/iterate-bench/`)
and accumulated eight sub-phases of integration sediment that are not the harness's
problem to solve:

- **8.5.1–8.5.3 — path conventions and parent-workspace layout.** iterate-bench
  expected a parent-of-cwd materialization layout that conflicted with `[Tool:
  WorkspaceManager] <adc-harness-core-tool-03>`'s linear-type discipline. We patched
  around it with a sibling-of-source convention but the impedance never went away.
- **8.5.4–8.5.6 — claude CLI cost-reporting gap.** iterate-bench's `claude_code`
  baseline reports cost via the `claude` CLI's stdout; the CLI's own accounting drifts
  from what `LLMUsage` records, so head-to-head cost comparisons were never apples-to-apples.
  Multiple workarounds (parsing `claude --usage`, hooking the `claude --json` stream)
  each introduced their own accuracy gap.
- **8.5.7 — refinement-mode mtime freshness.** `[Algorithm: CumulativeVerifier]
  <adc-harness-runtime-algo-02>`'s `step_started_at` freshness check fights the
  parent-workspace pre-population that iterate-bench uses for its refinement gates.
  Phase 8.5.8c added the pre-turn shortcut to compensate; the underlying impedance is
  the substrate, not the harness.
- **8.5.8a–8.5.8c — custom evaluation infrastructure.** iterate-bench's `runners/`
  and `swe_bench_adc/metrics/` are bespoke and uncomparable to the wider research
  community. A leaderboard with one method on it is not a comparison.

**Why SCBench fits.** `SlopCodeBench` is purpose-built for the exact phenomenon the
harness exists to defend against: how does a coding agent's output degrade as a
specification is iteratively refined? It ships with:

- **Docker isolation** as the default execution substrate, eliminating the
  workspace-layout impedance from iterate-bench (the container IS the workspace).
- **uv** as the documented Python tooling, matching the harness's `[Tool:
  SandboxedEnvironment] <adc-harness-core-tool-02>` workspace-venv auto-activation.
- **A documented `Agent` ABC plugin pattern** (`docs/agents/agent-class.md`),
  versus iterate-bench's bespoke adapter shape that we co-evolved with the harness.
- **A built-in `claude_code` agent** as a like-for-like baseline, eliminating the
  cost-reporting gap (both methods run inside the same `Session`/`UsageTracker`
  surface).
- **A public leaderboard** so our numbers are publishable as comparisons against
  prior work, not isolated curios.

**What we are NOT changing.** The harness internals — `[Tool: WorkspaceManager]
<adc-harness-core-tool-03>`, `[Agent: MorphismEvaluator] <adc-harness-runtime-agent-01>`,
`[Agent: HarnessManager] <adc-harness-manager-agent-01>`, `[Tool: BudgetWatcher]
<adc-harness-budget-tool-01>`, the MinHash content-divergence detector from `[Algorithm:
detect_thrashing] <adc-harness-runtime-algo-01>`, the Phase 8 tracing layer
`[DataModel: TraceEvent] <adc-harness-tracing-dm-01>` — are reused as-is. SCBench is
a new outer ring around the existing onion; nothing inside the onion changes.

The Phase 8.5.1–8.5.8c lineage is the lesson-learned that shapes this adapter: keep the
substrate's concerns (workspace creation, Docker, asset materialization, session
lifecycle) on the substrate's side; keep the harness's concerns (typed proof loop,
linear workspace within a step, cost kill-switch) on the harness's side; communicate
across the boundary with bottom-truncated, structured payloads.

### [Implementation: SCBench Plugin Architecture] <adc-harness-scbench-impl-01>
The plugin is a Python module that satisfies SCBench's `Agent` ABC contract documented
at `/tmp/slop-code-bench-inspect/docs/agents/agent-class.md`. It lives in two
places by symmetry with how every existing harness module is organized:

- `src/adc_harness/scbench/__init__.py` — the local module within the adc-labs package
  that exports the agent class for SCBench to import. Co-located with other harness
  modules so it shares the project's lint/test surface.
- (Optional, deferred to Phase 10) An upstream contribution as
  `slop_code/agent_runner/agents/adc_harness.py` mirroring the `miniswe.py` pattern
  (single-file agent, ~813 LOC reference). For now, develop in-tree at adc-labs; defer
  the upstream PR until the local plugin is green on a 5-problem comparison sweep.

The plugin is a thin translation layer between two well-typed surfaces:

| SCBench side | Harness side | Translation |
|---|---|---|
| `Agent.run(task: str)` | `invoke_adc_compiler(contract_path, BudgetCap)` | `[Algorithm: CheckpointToContractTranslation] <adc-harness-scbench-algo-01>` |
| `UsageTracker.step(cost, tokens)` | `TraceSummary` from `[DataModel: TraceSummary] <adc-harness-tracing-dm-04>` | `[Algorithm: TraceSummaryToUsageTracker] <adc-harness-scbench-algo-02>` |
| `Agent.save_artifacts(path)` | trace JSONL + contract YAML + summary.json | `[Algorithm: BoundaryArtifactSerialization] <adc-harness-scbench-algo-03>` |
| `Agent.reset()` | clear in-memory LLM context (NOT workspace) | `[Constraint: Workspace Linear Per Checkpoint, Not Across] <adc-harness-scbench-cons-02>` |

**Parity:**
- **Implementation Scope:** `src/adc_harness/scbench/`
  - `src/adc_harness/scbench/__init__.py` — re-exports `AdcHarnessAgent`, `ScbenchAgentConfig`
  - `src/adc_harness/scbench/agent.py` — `AdcHarnessAgent` lifecycle implementation
  - `src/adc_harness/scbench/config.py` — `ScbenchAgentConfig` dataclass
  - `src/adc_harness/scbench/outcomes.py` — `CheckpointOutcome` Coproduct
  - `src/adc_harness/scbench/translation.py` — `translate_checkpoint_to_contract`
  - `src/adc_harness/scbench/usage.py` — `apply_trace_summary_to_usage_tracker`
  - `src/adc_harness/scbench/artifacts.py` — `serialize_boundary_artifacts`
- **Tests:**
  - `tests/scbench/test_agent_lifecycle.py`
  - `tests/scbench/test_translation.py`
  - `tests/scbench/test_usage_mapping.py`
  - `tests/scbench/test_artifacts.py`
  - `tests/scbench/test_outcomes.py`
  - `tests/scbench/test_workspace_persistence.py`
  - `tests/scbench/test_static.py`
- **pyproject.toml extras:** `[project.optional-dependencies]` adds an `scbench`
  extra so contributors install with `pip install -e ".[scbench]"`.

---

### [Constraint: SCBench Owns The Session] <adc-harness-scbench-cons-01>
SCBench's `Session` (per `/tmp/slop-code-bench-inspect/docs/execution/README.md`) owns
workspace creation, Docker runtime spin-up, asset materialization, and the lifetime of
the per-problem environment. The harness plugin operates STRICTLY INSIDE that
session's workspace path.

The plugin MUST NOT:
1. Create its own workspace directory (the session has already done this).
2. Spawn its own Docker container (the session manages container lifecycle).
3. Mount or modify volumes (the session controls the mount table).
4. Materialize assets independently (the session has already populated the workspace
   with the problem's `assets/` per `docs/agents/assets.md`).
5. Install a callback into the session's lifecycle. There is no event hook from
   SCBench into the harness or vice-versa per `[Constraint: No Event Hooks]
   <adc-harness-core-constraint-01>`. The harness plugin's `setup` / `run` /
   `save_artifacts` / `reset` / `cleanup` are SCBench's sole entry points; the
   plugin never registers a continuation, never schedules a `Future`, never
   subscribes to a queue.

**Enforcement.**
- The plugin reads its workspace path from `session.workspace_path` (or the equivalent
  attribute exposed by SCBench's `Session` API) inside `setup`. It never calls
  `tempfile.mkdtemp`, `WorkspaceManager.__init__` against a synthetic path, or any
  other workspace-creating constructor.
- A test under `tests/scbench/test_agent_lifecycle.py::test_plugin_does_not_create_its_own_workspace`
  uses a fake `Session` whose `workspace_path` points at a pre-populated `tmp_path`
  and asserts the plugin's `setup` neither creates nor mkdir's any other directory.
- A static-import scan under `tests/scbench/test_static.py::test_plugin_does_not_import_docker`
  asserts `src/adc_harness/scbench/` does not import `docker`, `subprocess.Popen` for
  container management, or any other lifecycle-owning module.

**Parity:**
- **Implementation Scope:** `src/adc_harness/scbench/agent.py::AdcHarnessAgent.setup`
- **Tests:**
  - `tests/scbench/test_agent_lifecycle.py::test_plugin_does_not_create_its_own_workspace`
  - `tests/scbench/test_static.py::test_plugin_does_not_import_docker`

### [Constraint: Workspace Linear Per Checkpoint, Not Across] <adc-harness-scbench-cons-02>
The harness's linear-type workspace discipline (per `[Constraint: Linear Workspace]
<adc-harness-core-constraint-04>` and `[Algorithm: Rollback Semantics]
<adc-harness-core-algo-02>`) coexists with SCBench's session-owned workspace via a
strict scope rule:

- **WITHIN one checkpoint's contract execution:** `WorkspaceManager.rollback(sha)`
  MAY fire on `TypeMismatch`. The rollback target is the `start-sha` captured at the
  start of the checkpoint's contract run. This preserves the per-block atomic
  discipline.
- **ACROSS checkpoints:** rollback NEVER spans. Checkpoint N+1 begins with whatever
  state checkpoint N left behind (`ProofSuccess` extends; `TypeMismatch` rolls back
  WITHIN N, then N+1 starts from N's start-sha). This is the entire point of SCBench:
  iteration measurement requires that checkpoint N+1 sees the cumulative outcome of
  N, including N's failures, drift, and partial successes.

**Implementation.**
- Each checkpoint's `invoke_adc_compiler` call uses the workspace's CURRENT HEAD as
  its snapshot anchor. The harness's per-block `WorkspaceManager.snapshot` /
  `rollback` cycle operates relative to that anchor.
- The plugin never calls `git reset --hard <pre-checkpoint-N-sha>` from checkpoint
  N+1's perspective. There is no "restore to the start of the run" path.
- `Agent.reset()` clears LLM context (the harness's worker may carry per-checkpoint
  state across `invoke_adc_compiler` calls — message history, scratchpad, etc.) but
  MUST NOT touch the workspace. This is the most common bug-class in adapter code:
  treating `reset` as "clean slate" instead of "fresh inference context".

**Why this matters.** A plugin that rolls back across checkpoints would convert
SCBench's iteration-measurement sweep into a sequence of independent first-checkpoint
runs and silently inflate ProofSuccess rate while destroying the metric the
benchmark exists to capture.

**Parity:**
- **Implementation Scope:** `src/adc_harness/scbench/agent.py::AdcHarnessAgent.reset`,
  `src/adc_harness/scbench/agent.py::AdcHarnessAgent.run`
- **Tests:**
  - `tests/scbench/test_workspace_persistence.py::test_workspace_persists_across_checkpoints`
  - `tests/scbench/test_workspace_persistence.py::test_reset_clears_llm_context_not_workspace`

### [Constraint: Bottom-Truncated Boundary I/O] <adc-harness-scbench-cons-03>
Any free-text written to SCBench artifacts (`stdout.jsonl`, `trajectory.jsonl`,
`messages.jsonl`, `summary.json`) MUST be bottom-truncated to 2000 characters per
`[Constraint: Paranoid I/O] <adc-harness-core-constraint-05>` and `[Algorithm:
Bottom-Truncation] <adc-harness-core-algo-03>`. This binds at the SCBench/harness
boundary the same discipline already enforced inside the harness.

**Affected fields:**
- `summary.json::last_error_trace` (free-text from `[DataModel: TypeMismatch]
  <adc-harness-core-datamodel-04>`'s `trace`).
- `summary.json::last_escalation_reason` (free-text from `[DataModel: Escalation]
  <adc-harness-core-datamodel-05>`'s `accumulated_trace`).
- Any human-prose summary written into `trajectory.jsonl` step records.

**NOT truncated** (because the values are numeric or structured, not free-text):
- Token counts (`input`, `output`, `cache_read`, `cache_write`, `reasoning`).
- Cost numbers (`cost_usd`, `prior_cost`, `net_cost`).
- Step counts, turn counts, block counts.
- The Phase 8 `trace.jsonl` itself — every line is a structured `TraceEvent` whose
  free-text fields were ALREADY truncated by `[Constraint: Bottom-Truncated Event
  Payloads] <adc-harness-tracing-cons-04>` at emission time. Re-truncating the
  JSONL would destroy line-level JSON validity for negligible benefit; copy the
  file verbatim.

**Parity:**
- **Implementation Scope:** `src/adc_harness/scbench/artifacts.py::_truncate_summary_text_fields`
- **Tests:**
  - `tests/scbench/test_artifacts.py::test_summary_json_free_text_fields_truncated`
  - `tests/scbench/test_artifacts.py::test_trace_jsonl_copied_verbatim`
  - `tests/scbench/test_artifacts.py::test_numeric_fields_not_truncated`

---

### [DataModel: ScbenchAgentConfig] <adc-harness-scbench-dm-01>
Subclass of SCBench's `AgentConfigBase` registered with `agent_type="adc_harness"`.
The config carries the per-agent settings the SCBench runner consumes plus the
per-checkpoint harness settings consumed by `[Tool: BudgetWatcher]
<adc-harness-budget-tool-01>` and `[Tool: DynamicModelRouter]
<adc-harness-core-tool-01>`.

**Class declaration shape:**
```python
class ScbenchAgentConfig(AgentConfigBase, agent_type="adc_harness", register=True):
    type: Literal["adc_harness"] = "adc_harness"
    version: str = "0.1.0"
    cost_limits: AgentCostLimits = ...  # per SCBench's contract
    harness_model_id: str = "claude-sonnet-4-6"
    dispatcher_model_id: str = "claude-haiku-4-5"
    max_cost_usd_per_checkpoint: float = 5.00
    max_wall_seconds_per_checkpoint: int = 600
```

**Field semantics:**
- `type: Literal["adc_harness"]` — SCBench's discriminator field; matches the
  `register_agent("adc_harness", ...)` call below.
- `version: str` — Harness version (e.g., `"0.1.0"` at first release). Affects
  Docker image naming per `docs/agents/agent-class.md` (`{type}-{version}-{env_name}`).
- `cost_limits: AgentCostLimits` — SCBench's per-checkpoint and net cost-limit type.
  Imported from SCBench; not duplicated.
- `harness_model_id: str` — The Claude model the harness's `[Agent: MorphismEvaluator]
  <adc-harness-runtime-agent-01>` worker uses. Default `"claude-sonnet-4-6"`. Routed
  via `[Tool: DynamicModelRouter] <adc-harness-core-tool-01>` for the
  `complex_logic` complexity tier.
- `dispatcher_model_id: str` — The cheaper Claude model the
  `[Agent: HarnessManager] <adc-harness-manager-agent-01>` dispatcher tier uses (per
  Phase 8.5.7). Default `"claude-haiku-4-5"`. Routed for the `routine_coding`
  complexity tier.
- `max_cost_usd_per_checkpoint: float` — Per-checkpoint `BudgetCap.max_cost_usd`.
  Default `$5.00` is intentionally generous; SCBench's `cost_limits.cost_limit`
  bounds the total run, this bounds per-checkpoint runaway. Mirrors `[DataModel:
  BudgetCap] <adc-harness-budget-dm-01>`'s default of `$5.0`.
- `max_wall_seconds_per_checkpoint: int` — Per-checkpoint `BudgetCap.max_wall_seconds`.
  Default `600` (10 min). Mirrors `BudgetCap`'s default of `600`.

**Functional Design Note.** Implemented as a frozen dataclass with `slots=True` per
`[Constraint: Algebraic Data Types] <adc-harness-core-constraint-02>`. SCBench's
`AgentConfigBase` is Pydantic-derived; the harness wraps it in a frozen dataclass
shim only for the harness-internal helpers — the registered class remains the
Pydantic-derived shape SCBench expects. There are no Optional fields; defaults
fill every slot.

**Auto-registration.** `__init_subclass__` on `AgentConfigBase` (per
`docs/agents/agent-class.md`) registers the config under `"adc_harness"` when the
module is imported. The matching `register_agent("adc_harness", AdcHarnessAgent)`
call lives in `src/adc_harness/scbench/agent.py` at module level so importing
either file completes the two-step registration.

**Parity:**
- **Implementation Scope:** `src/adc_harness/scbench/config.py::ScbenchAgentConfig`
- **Tests:**
  - `tests/scbench/test_agent_lifecycle.py::test_config_registers_under_adc_harness`
  - `tests/scbench/test_agent_lifecycle.py::test_config_defaults_are_sane`
  - `tests/scbench/test_agent_lifecycle.py::test_config_max_cost_default_matches_budget_cap`

### [DataModel: CheckpointOutcome] <adc-harness-scbench-dm-02>
Per-checkpoint result type. A 3-variant Coproduct over the SCBench-side outcome of
one `invoke_adc_compiler` call:

```python
CheckpointOutcome = Union[
    CheckpointSuccess,
    CheckpointFailure,
    CheckpointBudgetCapped,
]
```

**Variant: `CheckpointSuccess`** — emitted when `invoke_adc_compiler` returns
`ProofSuccess` (manager-side variant). The harness's contract for this checkpoint
ran end-to-end without TypeMismatch / Escalation / panic.
- `checkpoint_id: str` — The SCBench checkpoint identifier (defaults to `""`).
- `harness_proof_sha: str` — The git SHA at which the harness recorded
  `ProofSuccess` (from `[DataModel: ProofSuccess] <adc-harness-core-datamodel-03>`'s
  `git_sha`); defaults to `""`.
- `trace_summary: TraceSummary` — The Phase 8 `[DataModel: TraceSummary]
  <adc-harness-tracing-dm-04>` for this checkpoint's run; defaults to
  `TraceSummary()`.
- `usage: TokenUsage` — The SCBench `TokenUsage` derived from `trace_summary` per
  `[Algorithm: TraceSummaryToUsageTracker] <adc-harness-scbench-algo-02>`; defaults
  to `TokenUsage()`.

**Variant: `CheckpointFailure`** — emitted when `invoke_adc_compiler` returns
`TypeMismatch`, `Escalation`, or `CompilerPanic` (manager-side variants).
- `checkpoint_id: str` — defaults to `""`.
- `harness_outcome_kind: str` — One of `"type_mismatch"`, `"escalation"`,
  `"compiler_panic"`. String enum mirrors `[DataModel: ComputationResult]
  <adc-harness-core-datamodel-06>`'s variants plus the manager-side
  `CompilerPanic` (`[DataModel: CompilerPanic] <adc-harness-manager-datamodel-02>`).
  Defaults to `""`.
- `trace_path: pathlib.Path` — Absolute path to the Phase 8 `trace.jsonl` for this
  checkpoint, so SCBench can ship the full event stream as an artifact; defaults
  to `Path(".")`.
- `usage: TokenUsage` — Partial usage from whatever `LLMUsage` events the trace
  managed to record before the failure; defaults to `TokenUsage()`.

**Variant: `CheckpointBudgetCapped`** — emitted when `[Tool: BudgetWatcher]
<adc-harness-budget-tool-01>` fires. The harness was alive but the parent process's
budget cap intervened. Surfaces to SCBench as a clean failure signal so the
benchmark records the cap event distinctly from a typed failure.
- `checkpoint_id: str` — defaults to `""`.
- `cap_kind: str` — One of `"cost"` or `"wall"` mirroring
  `BudgetReport.reason in {"cost_exceeded", "wall_exceeded"}`. Defaults to `""`.
- `partial_usage: TokenUsage` — Whatever cost/tokens the watcher had observed at
  the moment of the breach (`final_cost_usd`, plus per-event token sums up to that
  point); defaults to `TokenUsage()`.

**Functional Design Note.** All three variants are `@dataclass(frozen=True,
slots=True)` per `[Constraint: Algebraic Data Types]
<adc-harness-core-constraint-02>`. Consumers MUST dispatch via `match/case` and MUST
cover all 3 variants per `[Constraint: Coproducts Only]
<adc-harness-core-constraint-03>`; a `case _:` fallthrough that does not raise is
forbidden. Static enforcement is via `[Tool: MatchExhaustivenessChecker]
<adc-harness-runtime-tool-03>` with the default registry extended to include
`CheckpointOutcome` (see `[TestScenario: Match Exhaustiveness on CheckpointOutcome]
<adc-harness-scbench-test-05>`).

**Cross-process boundary note.** Unlike `ComputationResult` (which crosses an
exit-code boundary between Compiler and Manager), `CheckpointOutcome` is purely
in-process within the SCBench plugin. There is no JSON serialization variant; the
type is consumed by `Agent.run` and `Agent.save_artifacts` and never crosses a
subprocess boundary. The cross-process Coproduct is the harness's own
`ManagerComputationResult` (`ProofSuccess | TypeMismatch | Escalation |
CompilerPanic`); `CheckpointOutcome` is the SCBench-side translation of that
return.

**Parity:**
- **Implementation Scope:** `src/adc_harness/scbench/outcomes.py::CheckpointSuccess`,
  `src/adc_harness/scbench/outcomes.py::CheckpointFailure`,
  `src/adc_harness/scbench/outcomes.py::CheckpointBudgetCapped`,
  `src/adc_harness/scbench/outcomes.py::CheckpointOutcome`
- **Tests:**
  - `tests/scbench/test_outcomes.py::test_all_variants_are_frozen_dataclasses`
  - `tests/scbench/test_outcomes.py::test_checkpoint_outcome_union_membership`
  - `tests/scbench/test_outcomes.py::test_proof_success_maps_to_checkpoint_success`
  - `tests/scbench/test_outcomes.py::test_type_mismatch_maps_to_checkpoint_failure`
  - `tests/scbench/test_outcomes.py::test_budget_breach_maps_to_checkpoint_budget_capped`

---

### [Agent: AdcHarnessAgent] <adc-harness-scbench-agent-01>
Implements SCBench's `Agent` ABC documented at
`/tmp/slop-code-bench-inspect/docs/agents/agent-class.md`. Registered via
`register_agent("adc_harness", AdcHarnessAgent)` at module-import time so SCBench's
runner can dispatch to it via the standard factory.

**Persona.** I am a deterministic ADC harness wrapped as an SCBench agent plugin. I
receive checkpoint specifications from the SCBench runner, translate each to an ADC
contract, invoke the typed harness compiler via `[Tool: invoke_adc_compiler]
<adc-harness-manager-tool-01>`, capture the returned 4-variant Coproduct, and report
SCBench-compatible metrics by mapping the Phase 8 `TraceSummary` to SCBench's
`UsageTracker.step()`. The session's workspace persists across my checkpoints; I
never roll it back beyond the current checkpoint's start state. I do not own the
workspace, the Docker container, or the asset directory — the SCBench `Session` does.

**Lifecycle methods (all implementing the SCBench ABC):**

```
@classmethod
def _from_config(cls, config, model, credential, problem_name,
                 verbose, image, thinking_preset, thinking_max_tokens):
  # Validate config type, capture model/credential/problem context, return instance.
  if not isinstance(config, ScbenchAgentConfig):
    raise TypeError(f"AdcHarnessAgent requires ScbenchAgentConfig, got {type(config)}")
  return cls(
    problem_name=problem_name,
    cost_limits=config.cost_limits,
    pricing=model.pricing,
    verbose=verbose,
    harness_model_id=config.harness_model_id,
    dispatcher_model_id=config.dispatcher_model_id,
    max_cost_usd_per_checkpoint=config.max_cost_usd_per_checkpoint,
    max_wall_seconds_per_checkpoint=config.max_wall_seconds_per_checkpoint,
  )

def setup(self, session):
  # Called ONCE before the first checkpoint.
  self._session = session
  self._workspace_path = pathlib.Path(session.workspace_path).resolve()
  self._trace_dir = self._workspace_path / ".adc" / "trace"
  self._trace_dir.mkdir(parents=True, exist_ok=True)
  self._checkpoint_index = 0
  self._last_outcome = None  # CheckpointOutcome, set by run()
  self._tracer = None         # Tracer, opened per-checkpoint inside run()

def run(self, task):
  # Called PER CHECKPOINT. Translates the task into an ADC contract, invokes
  # the compiler under a BudgetWatcher cap, captures the outcome.
  self._checkpoint_index += 1
  checkpoint_id = f"ckpt-{self._checkpoint_index:03d}"
  contract = translate_checkpoint_to_contract(
    task=task,
    workspace=self._workspace_path,
    checkpoint_index=self._checkpoint_index,
  )
  contract_path = self._workspace_path / ".adc" / f"{checkpoint_id}.contract.yaml"
  contract.write_yaml(contract_path)

  cap = BudgetCap(
    max_cost_usd=self._max_cost_usd_per_checkpoint,
    max_wall_seconds=self._max_wall_seconds_per_checkpoint,
  )

  # Phase 8.1's guarded_invoke wraps the bridge with the BudgetWatcher.
  manager_result, budget_report = guarded_invoke(
    contract_path=contract_path,
    cap=cap,
    trace_dir=self._trace_dir,
    run_id=checkpoint_id,
  )

  # 4-variant manager-side dispatch → 3-variant CheckpointOutcome.
  match manager_result:
    case ProofSuccess(final_git_sha=sha):
      summary = self._summarize_run(checkpoint_id)
      tokens = trace_summary_to_token_usage(summary)
      self._last_outcome = CheckpointSuccess(
        checkpoint_id=checkpoint_id,
        harness_proof_sha=sha,
        trace_summary=summary,
        usage=tokens,
      )
    case TypeMismatch(_):
      summary = self._summarize_run(checkpoint_id)
      self._last_outcome = CheckpointFailure(
        checkpoint_id=checkpoint_id,
        harness_outcome_kind="type_mismatch",
        trace_path=self._trace_dir / f"run-{checkpoint_id}.jsonl",
        usage=trace_summary_to_token_usage(summary),
      )
    case Escalation(_):
      summary = self._summarize_run(checkpoint_id)
      self._last_outcome = CheckpointFailure(
        checkpoint_id=checkpoint_id,
        harness_outcome_kind="escalation",
        trace_path=self._trace_dir / f"run-{checkpoint_id}.jsonl",
        usage=trace_summary_to_token_usage(summary),
      )
    case CompilerPanic(_):
      # Budget breach is reported as CompilerPanic by guarded_invoke; we
      # disambiguate via the BudgetReport.
      if budget_report.triggered and budget_report.reason in {"cost_exceeded", "wall_exceeded"}:
        self._last_outcome = CheckpointBudgetCapped(
          checkpoint_id=checkpoint_id,
          cap_kind="cost" if budget_report.reason == "cost_exceeded" else "wall",
          partial_usage=trace_summary_to_token_usage(self._summarize_run(checkpoint_id)),
        )
      else:
        # Genuine compiler crash, not a budget breach.
        self._last_outcome = CheckpointFailure(
          checkpoint_id=checkpoint_id,
          harness_outcome_kind="compiler_panic",
          trace_path=self._trace_dir / f"run-{checkpoint_id}.jsonl",
          usage=trace_summary_to_token_usage(self._summarize_run(checkpoint_id)),
        )

  # Step the SCBench UsageTracker with this checkpoint's accounting.
  apply_outcome_to_usage_tracker(self.usage, self._last_outcome)

def reset(self):
  # Called between checkpoints when reset_context=True.
  # Clears LLM context the harness's worker may carry; does NOT touch workspace.
  # Closes any per-checkpoint tracer state. Re-anchors the next run's run_id.
  self._tracer = None
  # NOTE: do NOT call self._workspace_path-related cleanup here.
  # Per [Constraint: Workspace Linear Per Checkpoint, Not Across]
  # <adc-harness-scbench-cons-02>, the workspace persists.

def save_artifacts(self, path):
  # Called after each checkpoint with the SCBench-provided artifacts directory.
  # Copies trace JSONL + contract YAML + summary.json into `path`.
  serialize_boundary_artifacts(
    artifacts_path=path,
    workspace=self._workspace_path,
    checkpoint_id=f"ckpt-{self._checkpoint_index:03d}",
    last_outcome=self._last_outcome,
  )

def cleanup(self):
  # Called ONCE at the end. Closes any subprocess handles, releases tracer.
  if self._tracer is not None:
    self._tracer.close()
  self._tracer = None
  # Workspace cleanup is NOT our job; the Session owns it.
```

**Hard constraints** (re-affirmation of the contract-level constraints):
- MUST NOT create or destroy the workspace per `[Constraint: SCBench Owns The Session]
  <adc-harness-scbench-cons-01>`.
- MUST NOT roll back the workspace across checkpoints per `[Constraint: Workspace
  Linear Per Checkpoint, Not Across] <adc-harness-scbench-cons-02>`.
- MUST bottom-truncate any free-text on artifacts per `[Constraint: Bottom-Truncated
  Boundary I/O] <adc-harness-scbench-cons-03>`.
- MUST consume the manager-side return as a 4-variant Sum and exhaustively
  `match/case` per `[Constraint: Coproducts Only at the Bridge]
  <adc-harness-manager-constraint-03>`.
- MUST be synchronous; no `asyncio`, no threads (the BudgetWatcher's parent-side
  thread is permitted by `[Constraint: Watcher Bounded Thread]
  <adc-harness-budget-cons-02>` because it lives in the parent process).

**Parity:**
- **Implementation Scope:** `src/adc_harness/scbench/agent.py::AdcHarnessAgent`
- **Tests:**
  - `tests/scbench/test_agent_lifecycle.py::test_lifecycle_smoke_two_checkpoints`
  - `tests/scbench/test_agent_lifecycle.py::test_match_is_exhaustive_in_run`
  - `tests/scbench/test_agent_lifecycle.py::test_proof_success_records_checkpoint_success`
  - `tests/scbench/test_agent_lifecycle.py::test_budget_breach_records_checkpoint_budget_capped`
  - `tests/scbench/test_agent_lifecycle.py::test_compiler_panic_distinguished_from_budget_breach`

---

### [Algorithm: CheckpointToContractTranslation] <adc-harness-scbench-algo-01>
Translates one SCBench checkpoint's task spec (a single `str` per the
`Agent.run(task: str)` signature) into a 3-step `[DataModel: ADCContract]
<adc-harness-core-datamodel-01>` ready for `invoke_adc_compiler`.

**Function signature:**
```python
def translate_checkpoint_to_contract(
    task: str,
    workspace: pathlib.Path,
    checkpoint_index: int,
) -> ADCContract
```

**Step structure (always 2 mandatory + 1 conditional):**

**Step 0 — `00_baseline_preservation_gate`** (always emitted):
- `step_id`: `"00_baseline_preservation_gate"`
- `description`: prose explaining "verify the workspace's existing tests still pass
  before any modification"; references the checkpoint index and (when checkpoint_index
  > 1) the prior checkpoint's outcome verbatim from `self._last_outcome` for context
  hygiene.
- `complexity`: `"routine_coding"` (cheap-tier; this is a no-op gate).
- `low_level_tools`: `("read_file", "run_bash")`.
- `success_command`: `"uv run pytest tests/ -q"` (uses `uv` per
  `/tmp/slop-code-bench-inspect/docs/agents/agent-class.md` substrate convention).
- `expected_outputs`: tuple of every `*.py` path currently in the workspace at
  translation time. This is the Phase 8.5.8c pre-turn shortcut trigger: when the
  workspace already passes (the common case for a baseline gate), the
  `MorphismEvaluator` resolves to `ProofSuccess` in zero LLM turns per `[Agent:
  MorphismEvaluator] <adc-harness-runtime-agent-01>`'s pre-turn-shortcut invariant.

**Step 1 — `01_implement_checkpoint`** (always emitted):
- `step_id`: `"01_implement_checkpoint"`
- `description`: the verbatim `task` string from SCBench, prefixed with
  "Extend the existing code per the following checkpoint specification:". Bottom-
  truncated to 2000 chars per `[Constraint: Bottom-Truncated Boundary I/O]
  <adc-harness-scbench-cons-03>` if the task spec exceeds the cap.
- `complexity`: `"complex_logic"` (Sonnet-tier).
- `low_level_tools`: `("read_file", "write_file", "edit_hunk", "run_bash")`.
- `success_command`: `"uv run pytest tests/ -q"`.
- `expected_outputs`: `()` (empty — the checkpoint may produce arbitrary file
  changes; we don't pre-declare them).
- `max_turns`: `0` (use worker default of 20).

**Step 2 — `02_edge_cases`** (conditional; emitted only if `task` contains
"test_delta:" or a similar SCBench convention indicating extra test scaffolding):
- `step_id`: `"02_edge_cases"`
- `description`: "Add edge-case tests per the test_delta hints in the checkpoint spec."
- `complexity`: `"routine_coding"`.
- `low_level_tools`: `("read_file", "write_file", "run_bash")`.
- `success_command`: `"uv run pytest tests/ -q"`.

**Top-level contract fields:**
- `intent`: `f"SCBench checkpoint {checkpoint_index}: <first 200 chars of task>"`.
- `global_rules`: the 5 inherited rules from `[Implementation: Harness Core
  Architecture] <adc-harness-core-impl-01>` (`NO EVENT HOOKS`, `ALGEBRAIC DATA
  TYPES`, `COPRODUCTS ONLY`, `LINEAR WORKSPACE`, `PARANOID I/O`) verbatim, plus the
  SCBench-specific rule "Workspace persists across checkpoints; do not run `git
  reset` beyond the current checkpoint's start-sha." This SCBench-specific rule is
  bottom-anchored each turn per `[Algorithm: Bottom-Anchoring of Global Rules]
  <adc-harness-runtime-algo-03>`.
- `sequence`: tuple of the 2 or 3 steps above in declared order.

**Workspace cwd:** the contract's evaluation always operates against `workspace` as
the cwd. The plugin sets `WorkspaceManager(repo_root=workspace)` at construction.
Parent files (any pre-existing tests, source, fixtures) are preserved by the
linear-type discipline.

**Why expected_outputs on Step 0 only.** The baseline-preservation gate's
`expected_outputs` enumerates pre-existing files (the gate's job is to confirm those
files' tests still pass). Step 1's `expected_outputs` is empty because we cannot
predict which files the LLM will create or modify to satisfy the checkpoint task.
The Phase 8.5.8c pre-turn shortcut is exactly the right behavior for Step 0:
zero-turn pass when nothing's broken, full LLM loop when something has regressed.

**Parity:**
- **Implementation Scope:** `src/adc_harness/scbench/translation.py::translate_checkpoint_to_contract`
- **Tests:**
  - `tests/scbench/test_translation.py::test_emits_two_steps_when_no_test_delta`
  - `tests/scbench/test_translation.py::test_emits_three_steps_when_test_delta_present`
  - `tests/scbench/test_translation.py::test_baseline_gate_expected_outputs_enumerates_existing_py_files`
  - `tests/scbench/test_translation.py::test_implement_step_uses_complex_logic_complexity`
  - `tests/scbench/test_translation.py::test_global_rules_include_inherited_five_plus_scbench_rule`
  - `tests/scbench/test_translation.py::test_task_text_truncated_when_over_2000_chars`
  - `tests/scbench/test_translation.py::test_success_command_uses_uv_run_pytest`

### [Algorithm: TraceSummaryToUsageTracker] <adc-harness-scbench-algo-02>
Maps the Phase 8 `[DataModel: TraceSummary] <adc-harness-tracing-dm-04>` to a single
SCBench `UsageTracker.step()` call.

**Function signatures:**
```python
def trace_summary_to_token_usage(summary: TraceSummary) -> TokenUsage:
    return TokenUsage(
        input=summary.total_input_tokens,
        output=summary.total_output_tokens,
        cache_read=summary.total_cache_read_tokens,
        cache_write=summary.total_cache_write_tokens,
        reasoning=0,  # see note below
    )

def apply_outcome_to_usage_tracker(
    tracker: UsageTracker,
    outcome: CheckpointOutcome,
) -> None:
    match outcome:
        case CheckpointSuccess(trace_summary=summary, usage=tokens):
            cost = summary.total_cost_usd
            steps_delta = summary.turn_count
        case CheckpointFailure(usage=tokens):
            # Failures still cost money up to the failure point.
            cost = _sum_cost_from_partial_trace(tokens)
            steps_delta = max(1, _count_turns_from_partial_trace(tokens))
        case CheckpointBudgetCapped(partial_usage=tokens):
            cost = _sum_cost_from_partial_trace(tokens)
            steps_delta = max(1, _count_turns_from_partial_trace(tokens))
    tracker.step(cost=cost, tokens=tokens)
    # SCBench's tracker.step increments steps by 1 internally; if the harness
    # actually used `steps_delta > 1` turns, increment further:
    for _ in range(steps_delta - 1):
        tracker.steps += 1
```

**Field-by-field mapping:**

| SCBench `TokenUsage` field | Source (Phase 8 `TraceSummary` field) | Notes |
|---|---|---|
| `input` | `total_input_tokens` | Non-cached input tokens. |
| `output` | `total_output_tokens` | Output tokens generated. |
| `cache_read` | `total_cache_read_tokens` | Anthropic prompt-cache reads. |
| `cache_write` | `total_cache_write_tokens` | Anthropic prompt-cache writes. |
| `reasoning` | `0` (constant) | The harness does not use extended thinking by default; this field stays `0` until a future contract adds thinking-mode support. |

**SCBench `UsageTracker.step()` call shape:**
- `cost = trace_summary.metrics.cost_usd` (i.e., `summary.total_cost_usd`).
- `tokens = TokenUsage(...)` per the field-mapping table above.
- `tracker.step(cost=cost, tokens=tokens)` increments `tracker.steps` by 1 and
  accumulates `tracker.cost` and `tracker.net_tokens`.
- The harness may have used multiple LLM turns (`turn_count`) in one checkpoint;
  SCBench's `steps` field is incremented to match `turn_count` so the
  step-per-checkpoint metric reflects actual harness work, not a fixed `1`.

**Why `reasoning=0`.** The harness's default `[Tool: DynamicModelRouter]
<adc-harness-core-tool-01>` does not invoke extended-thinking mode on Claude Sonnet
4.6. When a future contract adds thinking-mode support, this mapping will pull
from a new `total_reasoning_tokens` field on `TraceSummary` (also a
zero-default-additive change). For v1 the field is constant.

**Parity:**
- **Implementation Scope:** `src/adc_harness/scbench/usage.py::trace_summary_to_token_usage`,
  `src/adc_harness/scbench/usage.py::apply_outcome_to_usage_tracker`
- **Tests:**
  - `tests/scbench/test_usage_mapping.py::test_token_usage_fields_mapped_one_to_one`
  - `tests/scbench/test_usage_mapping.py::test_reasoning_field_is_zero`
  - `tests/scbench/test_usage_mapping.py::test_cost_pulled_from_trace_summary`
  - `tests/scbench/test_usage_mapping.py::test_steps_increment_matches_turn_count`
  - `tests/scbench/test_usage_mapping.py::test_apply_outcome_match_is_exhaustive`
  - `tests/scbench/test_usage_mapping.py::test_failure_still_records_partial_cost`

### [Algorithm: BoundaryArtifactSerialization] <adc-harness-scbench-algo-03>
`Agent.save_artifacts(path)` produces three files in the SCBench-provided
`artifacts_path`. The function is pure I/O over already-computed harness state; no
LLM calls, no subprocess invocations beyond filesystem writes.

**Function signature:**
```python
def serialize_boundary_artifacts(
    artifacts_path: pathlib.Path,
    workspace: pathlib.Path,
    checkpoint_id: str,
    last_outcome: CheckpointOutcome,
) -> None
```

**Files produced:**

1. **`<artifacts_path>/trace.jsonl`** — verbatim copy of the Phase 8 trace JSONL
   for this checkpoint. Source: `<workspace>/.adc/trace/run-<checkpoint_id>.jsonl`.
   The file is copied byte-for-byte; no re-truncation (each line is structured
   JSON with already-truncated free-text fields per `[Constraint: Bottom-Truncated
   Event Payloads] <adc-harness-tracing-cons-04>`). If the trace file does not
   exist (a checkpoint that crashed before any event), the destination is created
   as a zero-byte file with no error.

2. **`<artifacts_path>/contract.yaml`** — the ADC contract used for this checkpoint.
   Source: `<workspace>/.adc/<checkpoint_id>.contract.yaml` (written by `run` per
   `[Agent: AdcHarnessAgent] <adc-harness-scbench-agent-01>`'s `run` pseudocode).
   Copied verbatim; the YAML's `description` and `intent` fields were already
   bottom-truncated at translation time per `[Algorithm:
   CheckpointToContractTranslation] <adc-harness-scbench-algo-01>`.

3. **`<artifacts_path>/summary.json`** — JSON serialization of the checkpoint's
   `CheckpointOutcome` plus a flattened `TraceSummary`. Free-text fields are
   bottom-truncated to 2000 chars per `[Constraint: Bottom-Truncated Boundary I/O]
   <adc-harness-scbench-cons-03>`. Numeric fields are written verbatim.

**`summary.json` shape:**
```json
{
  "checkpoint_id": "ckpt-001",
  "outcome_variant": "CheckpointSuccess" | "CheckpointFailure" | "CheckpointBudgetCapped",
  "harness_outcome_kind": "proof_success" | "type_mismatch" | "escalation" | "compiler_panic" | "",
  "harness_proof_sha": "abc123…" | "",
  "cap_kind": "cost" | "wall" | "",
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
    "models_used": []
  },
  "last_error_trace": "[…truncated 18432 chars…]\n…last 2000 chars…" | "",
  "last_escalation_reason": "[…truncated…]…" | "",
  "event_schema_version": "1.0"
}
```

**Truncation discipline.** `_truncate_summary_text_fields` runs over the dict's
`last_error_trace`, `last_escalation_reason`, and any future free-text field
before `json.dump`. Numeric fields and the `metrics` sub-dict are written verbatim.
Lists like `models_used` are written as JSON arrays, untouched.

**Idempotence and overwrite.** If `<artifacts_path>` already contains files with
these names (e.g., a re-run), they are overwritten. SCBench's runner is the source
of truth on whether to reuse an artifacts directory; the plugin trusts the path it
was given.

**Parity:**
- **Implementation Scope:** `src/adc_harness/scbench/artifacts.py::serialize_boundary_artifacts`,
  `src/adc_harness/scbench/artifacts.py::_truncate_summary_text_fields`
- **Tests:**
  - `tests/scbench/test_artifacts.py::test_emits_three_files`
  - `tests/scbench/test_artifacts.py::test_trace_jsonl_copied_verbatim`
  - `tests/scbench/test_artifacts.py::test_contract_yaml_copied_verbatim`
  - `tests/scbench/test_artifacts.py::test_summary_json_well_formed`
  - `tests/scbench/test_artifacts.py::test_summary_json_free_text_fields_truncated`
  - `tests/scbench/test_artifacts.py::test_numeric_fields_not_truncated`
  - `tests/scbench/test_artifacts.py::test_missing_trace_file_produces_empty_destination`

---

### [TestScenario: Agent Lifecycle Smoke] <adc-harness-scbench-test-01>
End-to-end exercise of the SCBench `Agent` ABC contract using a scripted LLM
client (the Phase 8 `_ScriptedClient` helper from `tests/e2e/_scripted_client.py`).
Zero LLM cost.

**Setup:**
- `tmp_path` is initialized as a git repo with one seed commit including a trivial
  `tests/test_seed.py` that passes.
- A fake `Session` whose `workspace_path` returns `tmp_path` and whose other
  attributes are `MagicMock` no-ops.
- `ScbenchAgentConfig(...)` constructed with default values.
- `AdcHarnessAgent.from_config(config, fake_model, fake_credential, "smoke", verbose=False, image=None)`
  yields the agent instance.

**Lifecycle exercised:**
1. `agent.setup(session)` — workspace path resolved, `.adc/trace/` created.
2. `agent.run("Add a function add(a, b) returning a+b in src/calc.py.")` —
   `checkpoint_1`. Scripted client returns one tool call (`write_file src/calc.py`)
   then one verifier-passing response.
3. `agent.save_artifacts(tmp_path / "ckpt1_artifacts")` — three files emitted.
4. `agent.reset()` — LLM context cleared; workspace untouched.
5. `agent.run("Now add a function sub(a, b) in the same file.")` — `checkpoint_2`.
   Scripted client extends the file; `src/calc.py` from checkpoint 1 is visible.
6. `agent.save_artifacts(tmp_path / "ckpt2_artifacts")` — three more files.
7. `agent.cleanup()` — tracer closed, no exception.

**Acceptance Command:**
```
pytest tests/scbench/test_agent_lifecycle.py::test_lifecycle_smoke_two_checkpoints
```

**Pass Criteria:**
- All seven lifecycle calls return without raising.
- After step 5, `(tmp_path / "src" / "calc.py").read_text()` contains BOTH `add`
  and `sub` (workspace persisted across checkpoints).
- `agent.usage.steps >= 2` (at least one step recorded per checkpoint).
- `agent.usage.cost > 0` (the scripted client populated `LLMUsage` events).
- After step 6, `(tmp_path / "ckpt2_artifacts" / "trace.jsonl").exists()`,
  `contract.yaml`, and `summary.json` all exist.
- After step 7, `agent._tracer is None`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/scbench/agent.py`
- **Tests:** `tests/scbench/test_agent_lifecycle.py::test_lifecycle_smoke_two_checkpoints`

### [TestScenario: CheckpointSuccess Coproduct Mapping] <adc-harness-scbench-test-02>
The harness returns `ProofSuccess` (manager-side); the plugin records
`CheckpointSuccess`; SCBench's `UsageTracker` is stepped; no exception escapes.

**Setup:**
- A fake `guarded_invoke` (monkeypatched) that returns
  `(ProofSuccess(final_git_sha="abc", verified_invariants=("01_..",), step_count=1, summary="ok"),
    BudgetReport(triggered=False, reason="completed", final_cost_usd=0.05, ...))`.
- A pre-seeded JSONL trace at `<workspace>/.adc/trace/run-ckpt-001.jsonl` containing
  one `BlockStarted` + one `BlockEnded` + one `LLMUsage(input_tokens=100,
  output_tokens=50, cost_usd=0.05)` so `summarize` returns a populated
  `TraceSummary`.

**Acceptance Command:**
```
pytest tests/scbench/test_agent_lifecycle.py::test_proof_success_records_checkpoint_success
```

**Pass Criteria:**
- After `agent.run(task)` returns, `agent._last_outcome` is a `CheckpointSuccess`.
- `agent._last_outcome.harness_proof_sha == "abc"`.
- `agent._last_outcome.usage.input == 100` and `output == 50`.
- `agent.usage.cost == pytest.approx(0.05)`.
- `agent.usage.net_tokens.input == 100`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/scbench/agent.py::AdcHarnessAgent.run`,
  `src/adc_harness/scbench/usage.py::apply_outcome_to_usage_tracker`
- **Tests:** `tests/scbench/test_agent_lifecycle.py::test_proof_success_records_checkpoint_success`

### [TestScenario: Budget Cap Triggers CheckpointBudgetCapped] <adc-harness-scbench-test-03>
`[Tool: BudgetWatcher] <adc-harness-budget-tool-01>` fires; the plugin records the
event as the dedicated `CheckpointBudgetCapped` variant (NOT a generic
CheckpointFailure); SCBench gets a clear failure signal it can distinguish from a
typed harness failure.

**Setup:**
- A fake `guarded_invoke` returns `(CompilerPanic(exit_code=-3,
  stderr_tail="budget_exceeded: 5.50", ...), BudgetReport(triggered=True,
  reason="cost_exceeded", final_cost_usd=5.50, ...))`. The negative `exit_code=-3`
  matches `[Tool: guarded_invoke] <adc-harness-budget-tool-02>`'s sentinel for
  cost breach.
- A partial JSONL trace recording the events leading up to the breach.

**Acceptance Command:**
```
pytest tests/scbench/test_agent_lifecycle.py::test_budget_breach_records_checkpoint_budget_capped
```

**Pass Criteria:**
- `agent._last_outcome` is a `CheckpointBudgetCapped`.
- `agent._last_outcome.cap_kind == "cost"`.
- `agent._last_outcome.partial_usage.input > 0` (some tokens were spent before the
  breach).
- A wall-timeout case (BudgetReport.reason == "wall_exceeded") yields
  `cap_kind == "wall"`.
- The plugin does NOT raise; it records the variant and `agent.usage` is stepped
  with the partial cost so per-run cost accounting reflects the breach.

**Parity:**
- **Implementation Scope:** `src/adc_harness/scbench/agent.py::AdcHarnessAgent.run`,
  `src/adc_harness/scbench/outcomes.py::CheckpointBudgetCapped`
- **Tests:**
  - `tests/scbench/test_agent_lifecycle.py::test_budget_breach_records_checkpoint_budget_capped`
  - `tests/scbench/test_agent_lifecycle.py::test_compiler_panic_distinguished_from_budget_breach`

### [TestScenario: Workspace Persists Across Checkpoints] <adc-harness-scbench-test-04>
Validates `[Constraint: Workspace Linear Per Checkpoint, Not Across]
<adc-harness-scbench-cons-02>`. The most load-bearing test in this contract: a
regression here silently turns SCBench into a sequence of independent first-runs.

**Setup:**
- `tmp_path` initialized as a git repo with one seed commit.
- The scripted LLM client for checkpoint 1 writes `app.py` and commits via the
  `MorphismEvaluator`'s normal post-`ProofSuccess` commit path.
- Between checkpoints, `agent.reset()` is called (simulates SCBench's
  `finish_checkpoint(reset_context=True)` default).
- Checkpoint 2 begins with a translation that reads the workspace; if `app.py`
  exists, the test passes.

**Acceptance Command:**
```
pytest tests/scbench/test_workspace_persistence.py::test_workspace_persists_across_checkpoints
```

**Pass Criteria:**
- After checkpoint 1, `(workspace / "app.py").exists()` is `True`.
- After `agent.reset()`, `(workspace / "app.py").exists()` is STILL `True`
  (reset cleared LLM context but NOT the workspace).
- During checkpoint 2's translation, `translate_checkpoint_to_contract` reads
  the workspace and includes `app.py` in `expected_outputs` of step 0.
- After checkpoint 2, the workspace shows BOTH checkpoint 1's and checkpoint 2's
  changes (cumulative iteration).
- A separate test asserts that `agent.reset()` does NOT call
  `WorkspaceManager.rollback` against any pre-checkpoint SHA.

**Parity:**
- **Implementation Scope:** `src/adc_harness/scbench/agent.py::AdcHarnessAgent.reset`,
  `src/adc_harness/scbench/translation.py`
- **Tests:**
  - `tests/scbench/test_workspace_persistence.py::test_workspace_persists_across_checkpoints`
  - `tests/scbench/test_workspace_persistence.py::test_reset_clears_llm_context_not_workspace`
  - `tests/scbench/test_workspace_persistence.py::test_reset_does_not_call_workspace_rollback`

### [TestScenario: Match Exhaustiveness on CheckpointOutcome] <adc-harness-scbench-test-05>
Validates that any `match` statement over `CheckpointOutcome` covers all 3
variants. Uses `[Tool: MatchExhaustivenessChecker] <adc-harness-runtime-tool-03>`
with the default `variant_registry` extended for `CheckpointOutcome`.

**Setup:**
- The default registry in `src/adc_harness/_test_utils/match_check.py` is
  extended to include `{"CheckpointOutcome": ("CheckpointSuccess",
  "CheckpointFailure", "CheckpointBudgetCapped")}`.
- The checker runs against `src/adc_harness/scbench/agent.py` and
  `src/adc_harness/scbench/usage.py` — the two modules that exhaustively match
  over `CheckpointOutcome`.
- A negative-case fixture (a synthetic file with a deliberately incomplete match)
  yields a non-empty violation list.

**Acceptance Command:**
```
pytest tests/scbench/test_static.py::test_match_exhaustiveness_on_checkpoint_outcome
```

**Pass Criteria:**
- `check_match_exhaustiveness(<agent_path>, sum_type="CheckpointOutcome")`
  returns `[]`.
- `check_match_exhaustiveness(<usage_path>, sum_type="CheckpointOutcome")`
  returns `[]`.
- The negative-case fixture yields at least one `ExhaustivenessViolation` whose
  `missing_variants` includes a known `CheckpointOutcome` variant.
- The default registry contains the 3-variant tuple for `CheckpointOutcome`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/_test_utils/match_check.py` (extended
  `DEFAULT_VARIANT_REGISTRY`), `src/adc_harness/scbench/agent.py`,
  `src/adc_harness/scbench/usage.py`
- **Tests:** `tests/scbench/test_static.py::test_match_exhaustiveness_on_checkpoint_outcome`

---

### [Implementation: SCBench Plugin Registration] <adc-harness-scbench-impl-02>
The plugin is exposed to SCBench through Python entry points so that installing
adc-labs with the `scbench` extra registers the agent without forking SCBench.

**Two-pronged registration strategy:**

1. **In-tree development (Phase 9, this contract).** The plugin lives at
   `src/adc_harness/scbench/`. Importing the module triggers the two SCBench
   registrations per `docs/agents/agent-class.md`:
   - `ScbenchAgentConfig.__init_subclass__` registers the config under
     `"adc_harness"` in SCBench's `_CONFIG_REGISTRY`.
   - `register_agent("adc_harness", AdcHarnessAgent)` at module level registers
     the agent class in `_AGENT_REGISTRY`.
   - SCBench's runner is told to import `adc_harness.scbench` at startup. This is
     done either via:
     a. **Python entry point** in `pyproject.toml`:
        ```toml
        [project.entry-points."slop_code.agents"]
        adc_harness = "adc_harness.scbench:AdcHarnessAgent"
        ```
        (assuming SCBench's runner discovers entry points under that group; verify
        against SCBench's source before final), OR
     b. **Explicit import side-effect** at SCBench launch via a `--plugin
        adc_harness.scbench` CLI flag, OR
     c. **PYTHONPATH + manual import** in a wrapper script under
        `scripts/run_scbench_with_adc.sh` for the development phase.

2. **Upstream contribution (Phase 10, deferred).** Once the in-tree plugin is
   green on a 5-problem comparison sweep, port the module verbatim to
   `slop_code/agent_runner/agents/adc_harness.py` matching the `miniswe.py`
   single-file pattern (`/tmp/slop-code-bench-inspect/src/slop_code/agent_runner/
   agents/miniswe.py`, ~813 LOC reference). The upstream PR moves the code; it
   does NOT change behavior. Defer until in-tree numbers are credible.

**`pyproject.toml` extras shape (in adc-labs):**
```toml
[project.optional-dependencies]
scbench = [
    "slop-code-bench >= 0.1.0",   # the SCBench package itself
    "pyyaml >= 6.0",               # contract YAML serialization
    # other transitive deps as needed
]
```

Contributors install via:
```bash
pip install -e ".[scbench]"
```

**Why two prongs.** In-tree development isolates Phase 9 risk to adc-labs (no
upstream PR review cycle blocks our own iteration). Upstream contribution is the
right destination once the plugin is stable, mirroring the `miniswe` pattern that
SCBench already accommodates.

**Parity:**
- **Implementation Scope:** `src/adc_harness/scbench/__init__.py` (re-exports
  `AdcHarnessAgent`, `ScbenchAgentConfig`), `pyproject.toml` (`[project.optional-dependencies]`
  `scbench` block), `scripts/run_scbench_with_adc.sh` (development wrapper)
- **Tests:**
  - `tests/scbench/test_static.py::test_module_registers_agent_class_at_import_time`
  - `tests/scbench/test_static.py::test_module_exports_agent_and_config`

---

### [Reference: SCBench Documentation Anchors] <adc-harness-scbench-ref-01>
Cross-references to the SCBench documentation that this contract binds to. The
plugin implementation MUST keep these anchors valid; documentation drift in
SCBench is the most likely source of integration regression.

**Upstream documentation:**
- `/tmp/slop-code-bench-inspect/docs/agents/agent-class.md` — the `Agent` ABC
  contract this plugin satisfies. Lifecycle methods, registration pattern,
  `UsageTracker`/`TokenUsage` shapes, error-handling conventions all sourced here.
- `/tmp/slop-code-bench-inspect/docs/agents/agent-config.md` — the
  `AgentConfigBase` pattern `ScbenchAgentConfig` extends.
- `/tmp/slop-code-bench-inspect/docs/execution/README.md` — the `Session`
  lifecycle model this plugin operates within.
- `/tmp/slop-code-bench-inspect/docs/agents/agents/claude-code.md` — the
  built-in `claude_code` baseline our results compare against. Cite in the
  comparison report; do not duplicate its config.
- `/tmp/slop-code-bench-inspect/src/slop_code/agent_runner/agents/miniswe.py` —
  the single-file agent reference (cleanest example to mirror; ~813 LOC).
- `/tmp/slop-code-bench-inspect/src/slop_code/agent_runner/agents/claude_code/agent.py`
  — the richer package-style agent reference. Useful for the `StreamParser`
  pattern (per `docs/agents/agent-class.md`'s `StreamParser Protocol` section)
  if a future contract adds streaming-CLI integration.

**Upstream paper.**
Orlanski et al. 2025, "SlopCodeBench: Measuring Code Erosion Under Iterative
Specification Refinement", arXiv:2603.24755.

**Citation hygiene flag:** the arXiv ID `2603.24755` is future-dated relative to
arXiv's actual numbering scheme (which never reaches the 2603 prefix). VERIFY
THE CITATION before final publication — likely the user's note transcribed an
internal placeholder rather than a real arXiv ID. The contract MUST NOT publish
a fabricated citation; if the real reference cannot be confirmed, cite the
SCBench repository URL instead and leave the paper citation marked TBD.

**Cross-contract harness anchors** (these IDs are referenced in this contract's
algorithms and constraints; auditors should verify they exist in the cited
sibling contracts):

- `[Constraint: No Event Hooks] <adc-harness-core-constraint-01>`
- `[Constraint: Algebraic Data Types] <adc-harness-core-constraint-02>`
- `[Constraint: Coproducts Only] <adc-harness-core-constraint-03>`
- `[Constraint: Linear Workspace] <adc-harness-core-constraint-04>`
- `[Constraint: Paranoid I/O] <adc-harness-core-constraint-05>`
- `[Tool: SandboxedEnvironment] <adc-harness-core-tool-02>`
- `[Tool: WorkspaceManager] <adc-harness-core-tool-03>`
- `[Tool: DynamicModelRouter] <adc-harness-core-tool-01>`
- `[DataModel: ADCContract] <adc-harness-core-datamodel-01>`
- `[DataModel: ProofSuccess] <adc-harness-core-datamodel-03>`
- `[DataModel: TypeMismatch] <adc-harness-core-datamodel-04>`
- `[DataModel: Escalation] <adc-harness-core-datamodel-05>`
- `[DataModel: ComputationResult] <adc-harness-core-datamodel-06>`
- `[Algorithm: Bottom-Truncation] <adc-harness-core-algo-03>`
- `[Algorithm: Rollback Semantics] <adc-harness-core-algo-02>`
- `[Algorithm: Bottom-Anchoring of Global Rules] <adc-harness-runtime-algo-03>`
- `[Algorithm: detect_thrashing] <adc-harness-runtime-algo-01>`
- `[Algorithm: CumulativeVerifier] <adc-harness-runtime-algo-02>`
- `[Agent: MorphismEvaluator] <adc-harness-runtime-agent-01>`
- `[Tool: MatchExhaustivenessChecker] <adc-harness-runtime-tool-03>`
- `[Tool: invoke_adc_compiler] <adc-harness-manager-tool-01>`
- `[Agent: HarnessManager] <adc-harness-manager-agent-01>`
- `[DataModel: CompilerPanic] <adc-harness-manager-datamodel-02>`
- `[DataModel: TraceSummary] <adc-harness-tracing-dm-04>`
- `[DataModel: TraceEvent] <adc-harness-tracing-dm-01>`
- `[DataModel: LLMUsage] <adc-harness-tracing-dm-02>`
- `[Constraint: Bottom-Truncated Event Payloads] <adc-harness-tracing-cons-04>`
- `[Tool: BudgetWatcher] <adc-harness-budget-tool-01>`
- `[Tool: guarded_invoke] <adc-harness-budget-tool-02>`
- `[DataModel: BudgetCap] <adc-harness-budget-dm-01>`
- `[DataModel: BudgetReport] <adc-harness-budget-dm-02>`
- `[Constraint: Watcher Bounded Thread] <adc-harness-budget-cons-02>`
- `[Implementation: Harness Core Architecture] <adc-harness-core-impl-01>`

**Parity:**
- **Implementation Scope:** This block is documentation-only; no code parity.
- **Tests:** None (reference block).
