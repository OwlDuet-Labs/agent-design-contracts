---
contract_id: refactor-9a-scbench-fixes
title: "Temporary Refactor: Phase 9a — Three SCBench Plugin Fixes from Smoke"
author: "ADC Refactorer Agent"
type: refactor
status: completed
target_contracts:
  - "adc-harness-scbench-009"
created_date: "2026-04-25"
completion_criteria:
  - "Fix 1: Empty workspace (no *.py at translation time) skips the baseline gate; contract becomes 2 steps (or 3 if test_delta)."
  - "Fix 2: CheckpointFailure and CheckpointBudgetCapped carry an explicit cost_usd float field; agent populates it from trace_summary; usage tracker prefers it over duck-typed cost_usd extraction."
  - "Fix 3: artifacts.summary.json metrics block populated for ALL three CheckpointOutcome variants (Success / Failure / BudgetCapped) so SCBench's evaluation report has token + cost data on failed checkpoints too."
  - "Fix 4 (mid-Stage 2 discovery): guarded_invoke accepts an optional cwd kwarg; agent.py pins it to session.working_dir so the worker subprocess does NOT inherit the SCBench launcher's cwd (the slop-code monorepo)."
  - "Fix 5 (mid-Stage 2 discovery): AdcHarnessAgent.setup() initializes a git repo + initial commit at the workspace if one isn't present, because the harness's Workspace snapshot/rollback depends on `git rev-parse HEAD`."
  - "Fix 6 (mid-Stage 2 discovery): AdcHarnessAgent.setup() adds `.adc/` to .gitignore (and commits it) so WorkspaceManager.rollback()'s `git clean -fd` does NOT wipe our trace + contract metadata before save_artifacts can copy them to SCBench's output dir."
  - "Tests: ≥12 new tests covering all six fixes; zero regressions vs 662 baseline."
---

## [Rationale: Why This Refactoring] <refactor-9a-scbench-fixes-rationale-01>

Phase 9 smoke (`file_backup`, 4 checkpoints) confirmed the SCBench plugin wires up but exposed three bug-classes that systematically undercount our cost data and inflate escalation rates:

1. **Phantom baseline gate on empty workspace.** `translate_checkpoint_to_contract` always emits a `00_baseline_preservation_gate` step. On checkpoint 1 of any SCBench problem the workspace is empty, so the gate's `expected_outputs` enumerates no files, the worker has nothing to verify, but the LLM loop still runs — exploring with `ls`/`cat` for ≥3 turns until the thrashing breaker fires. All 4 file_backup checkpoints escalated this way.

2. **Lost cost on failure paths.** `CheckpointFailure` and `CheckpointBudgetCapped` only carry a `usage` / `partial_usage` `TokenUsage`-shaped object. SCBench's `_ShimTokenUsage` (and the real `TokenUsage`) has no `cost_usd` field, so `_partial_cost_from_usage`'s `getattr(usage, "cost_usd", 0.0)` always returns 0. SCBench's UsageTracker therefore records `cost=0.0` for every failed checkpoint, breaking the spend audit.

3. **Empty metrics on failure summaries.** `_summary_payload_for_outcome` only populates the `metrics` sub-dict for `CheckpointSuccess`. `CheckpointFailure` and `CheckpointBudgetCapped` get the placeholder zero block. SCBench's evaluation report — which reads `summary.json` — sees no token/cost data on any failed checkpoint, so per-problem cost aggregates drop the failure spend silently.

These three are the concrete blockers between Phase 9 (smoke) and Phase 9b (5-problem comparison). Fixing them is mechanical and adds no new variants.

## [Spot 1 Resolution: Empty-workspace baseline-gate skip] <refactor-9a-scbench-fixes-spot-01>

`_enumerate_existing_py_files(workspace)` already returns `()` on an empty workspace (the helper exists for `expected_outputs`). The fix layers on top: in `translate_checkpoint_to_contract`, when `existing_py == ()`, skip step 0 entirely. The contract becomes `[implement]` (2 steps if the legacy edge-cases conditional fires, but most checkpoint 1's are 1 step now).

Trade-off considered: should we instead make the baseline gate a no-op (zero turns guaranteed)? Rejected — the gate's `expected_outputs=()` would already pre-turn-shortcut to ProofSuccess, but only AFTER the worker is spawned and the contract loaded. The skip-the-step approach saves the worker spawn entirely and removes the surface area for the bug to recur if pre-turn shortcut logic is revisited.

## [Spot 2 Resolution: Explicit cost_usd field on failure variants] <refactor-9a-scbench-fixes-spot-02>

Add `cost_usd: float = 0.0` to both `CheckpointFailure` and `CheckpointBudgetCapped` dataclasses. The agent's `_map_manager_result_to_outcome` sites that construct these variants populate `cost_usd=summary.total_cost_usd` from the replay summary (which is already computed for the failure-path summary lookups). The `usage.py` helper `apply_outcome_to_usage_tracker` is updated to read `outcome.cost_usd` directly on failure variants instead of going through `_partial_cost_from_usage`.

Backward compatibility: the new field has a default, so existing test instantiations continue to work. The `_partial_cost_from_usage` helper is retained but now used only as a fallback when `cost_usd == 0.0` and the usage object happens to expose its own `cost_usd` (true defensive belt-and-suspenders for cases where the agent forgot to populate the new field).

## [Spot 3 Resolution: Metrics block populated for all variants] <refactor-9a-scbench-fixes-spot-03>

`_summary_payload_for_outcome` already constructs the `summary.json` payload from the live `last_outcome`. The Success branch reads `last_outcome.trace_summary` and writes a full metrics dict. We extend the Failure and BudgetCapped branches to do the same: pass the agent's most recent `TraceSummary` through. This requires either:

- Option A: thread the `TraceSummary` from the agent into `serialize_boundary_artifacts` (clean dataflow), OR
- Option B: extend `CheckpointFailure` and `CheckpointBudgetCapped` to carry a `trace_summary: TraceSummary` field.

We pick B — it parallels `CheckpointSuccess.trace_summary` and keeps the artifacts function pure over the outcome alone. The agent already computes the summary at every variant in `_map_manager_result_to_outcome`; we just thread it onto the dataclass.

`MatchExhaustivenessChecker` is unaffected: we do not add new variants, only fields. Existing match arms continue to compile.

## [Spot 4 Resolution: Worker subprocess inherits wrong cwd] <refactor-9a-scbench-fixes-spot-04>

Discovered mid-Stage 2 of Phase 9b after the first probe-run on `file_backup` produced 4 escalations and 0 file writes. The trace showed the worker running `find . -type f` and getting back `./.claude/agents/...`, `./tests/metrics/...`, `./uv.lock` — files from the slop-code monorepo, NOT the problem workspace.

**Root cause:** `guarded_invoke` calls `subprocess.Popen` without a `cwd=` argument. The worker therefore inherits the SCBench launcher's cwd (the slop-code repo where `slop-code run ...` was invoked). The agent's `setup` correctly captures `session.working_dir` into `self._workspace_path`, but never threads it down to the subprocess.

**Fix:** add an optional `cwd: pathlib.Path | None = None` kwarg to `guarded_invoke`; default `None` preserves existing test-shim behavior. `AdcHarnessAgent.run` passes `cwd=self._workspace_path`. The Phase-9a fix-#1 `_enumerate_existing_py_files(workspace)` call was already correct — it operates on `self._workspace_path`, the SCBench-owned dir — so no change needed there. The fix is purely on the subprocess-spawn side.

This bug-class (workspace path captured but not propagated) explains why the prior smoke saw 4 escalations: the breaker fired correctly on the LLM repeatedly running `find .` against the giant repo and producing no useful state changes.

## [Spot 5 Resolution: Workspace lacks git repo] <refactor-9a-scbench-fixes-spot-05>

After Fix #4 corrected the worker's cwd, the worker still crashed instantly with `not a git repository (or any of the parent directories): .git` (panic from `WorkspaceManager.snapshot()` at `state.py:55`). SCBench's `Workspace.prepare()` materializes a temp dir but never `git init`s it. The harness's snapshot/rollback machinery is git-based by design.

**Fix:** in `AdcHarnessAgent.setup()`, after capturing `self._workspace_path`, check for `.git/`. If absent: `git init -b main`, set local `user.email` / `user.name` (because SCBench may run in containers with no global git config), and create an empty initial commit so `HEAD` resolves. Idempotent: if a workspace already has a non-empty repo, do nothing.

This is intentionally a small footprint of a larger architectural decision: the harness *requires* a git workspace; we are adapting SCBench's bare temp dir to satisfy that requirement. A cleaner long-term path is a Phase 10 contract that decouples Workspace from git (e.g., a `FileSystemSnapshotter` Coproduct), but that's beyond Phase 9a's scope.

## [Spot 6 Resolution: git clean -fd wipes .adc/ before save_artifacts] <refactor-9a-scbench-fixes-spot-06>

After Fix #5, the worker spawned successfully and the LLM was driven, but `summary.json`, `contract.yaml`, and `trace.jsonl` in SCBench's output dir were all empty/zero. Trace examination showed the harness's `WorkspaceManager.rollback(start_sha)` runs on every failed checkpoint, calling `git clean -fd` which wipes ALL untracked files — including our own `.adc/` metadata directory containing the trace JSONL the agent's `_summarize_run()` and `serialize_boundary_artifacts()` need.

**Fix:** during `setup()`, add `.adc/` to the workspace's `.gitignore` and commit the `.gitignore` so it persists across rollbacks. With this, `git clean -fd` skips `.adc/` and our trace + contract files survive to be copied out by `save_artifacts()`.

Idempotency: the helper checks for an existing `.adc/` entry in `.gitignore` before appending, and skips the commit if no change is needed.

## [Implementation Steps] <refactor-9a-scbench-fixes-impl-plan>

1. `outcomes.py`: add `cost_usd: float = 0.0` and `trace_summary: TraceSummary = field(default_factory=TraceSummary)` to both `CheckpointFailure` and `CheckpointBudgetCapped`.
2. `agent.py::_map_manager_result_to_outcome`: pass `cost_usd=summary.total_cost_usd, trace_summary=summary` through to `CheckpointFailure` and `CheckpointBudgetCapped` constructions (4 sites: TypeMismatch, Escalation, CompilerPanic budget-triggered, CompilerPanic non-budget).
3. `usage.py::apply_outcome_to_usage_tracker`: prefer `outcome.cost_usd` for failure variants; keep `_partial_cost_from_usage` as a fallback only when `cost_usd == 0.0`.
4. `artifacts.py::_summary_payload_for_outcome`: extend Failure and BudgetCapped match arms to populate the `metrics` block from `last_outcome.trace_summary`, exactly like Success does.
5. `translation.py::translate_checkpoint_to_contract`: when `existing_py == ()`, omit `_build_baseline_step` from the steps list.
6. New tests in `tests/scbench/` and `tests/budget/`:
   - `test_translation.py::test_skip_baseline_gate_when_workspace_empty`
   - `test_translation.py::test_includes_baseline_gate_when_workspace_has_python`
   - `test_outcomes.py::test_failure_carries_cost_usd`
   - `test_outcomes.py::test_budget_capped_carries_cost_usd`
   - `test_usage.py::test_failure_outcome_uses_cost_usd_field`
   - `test_artifacts.py::test_summary_payload_includes_metrics_for_all_outcomes` (parametrized over 3 variants)
   - `test_guarded.py::test_guarded_invoke_runs_subprocess_in_provided_cwd`
   - `test_guarded.py::test_guarded_invoke_inherits_caller_cwd_when_cwd_omitted`
7. Wire `cwd=self._workspace_path` from `AdcHarnessAgent.run` through `guarded_invoke` to `subprocess.Popen` (Fix #4, mid-Stage-2).
8. `AdcHarnessAgent.setup` calls a new static helper `_ensure_git_repo(workspace)` that idempotently `git init`s and creates an empty initial commit (Fix #5, mid-Stage-2). Tests added: `test_setup_initializes_git_repo_when_workspace_lacks_one`, `test_setup_leaves_existing_git_repo_intact`.

## [Validation] <refactor-9a-scbench-fixes-validate-01>

```
.venv/bin/pytest tests/ --ignore=tests/test_config.py --ignore=tests/test_mcp_server.py --ignore=tests/test_providers.py 2>&1 | tail -10
```

Expected: 662 + ≥8 = ≥670 passing, zero regressions. Actual after all four fixes: **680 passing**. No live SCBench / LLM calls in the unit-test pass; one $0.48 live probe-run on `file_backup` was the trigger for discovering Fix #4.
