# ADC Typed Harness — Roadmap

## Context

We are building `adc-typed-harness` — a deterministic, programmatic Python execution engine that treats ADC blocks as Types and LLM-generated code as Proofs. The harness replaces the brittle `sequential_workflow.py` from PR #8 (`OwlDuet-Labs/agent-design-contracts#8`, marked DO NOT MERGE) with a structurally-typed orchestrator: git workspace as a Linear Type, evaluation results as a Coproduct (`ProofSuccess | TypeMismatch | Escalation`), and test invariants as Intersection Types. This is a structural fix for PR #8's failure classes (infinite loops, 0% audit-compliance regressions, hung subprocesses) — not a patch storm. Once the harness is validated end-to-end, we cherry-pick the orthogonal Universal Library Loader (ULL) from PR #8 and fold a small punch-list of prompt-engineering insights into the existing role markdown files. PR #8 itself is not merged.

## Contract Index

| Contract | Path | Status | Covers |
|---|---|---|---|
| `adc-harness-core-001` | `contracts/harness/adc-harness-core-001.md` | proposed | Foundations: ADTs, router, sandbox, state monad (steps 01–03) |
| `adc-harness-runtime-002` | `contracts/harness/adc-harness-runtime-002.md` | proposed | Runtime: circuit-breakers, verifier, evaluator, orchestrator (steps 04–07) |
| `adc-library-loader-003` | `contracts/harness/adc-library-loader-003.md` | deferred | ULL cherry-pick (post-harness) |
| `adc-harness-manager-004` | `contracts/harness/adc-harness-manager-004.md` | proposed | Frontend Actor: HarnessManager + bridge tool + contract mutation/triage (Actor–Compiler split) |
| `adc-harness-dispatcher-005` | `contracts/harness/adc-harness-dispatcher-005.md` | proposed | CQRS dispatcher: Analyst / HarnessManager-routine / HarnessManager-novel + runtime adapters + hook subversion |
| `adc-harness-block-index-006` | `contracts/harness/adc-harness-block-index-006.md` | proposed | Queryable block index: `lookup_block` slice retrieval for `MorphismEvaluator`, `rebuild_block_index`, `IndexLookupResult` Coproduct |
| `adc-harness-tracing-007` | `contracts/harness/adc-harness-tracing-007.md` | proposed | Benchmark-grade JSONL tracing: `TraceEvent` Coproduct (9 variants), `Tracer`/`NullTracer`, `replay`, `summarize` → bench-compatible row |
| `adc-harness-budget-008` | `contracts/harness/adc-harness-budget-008.md` | proposed | Out-of-process cost / wall-clock kill-switch: `BudgetCap`, `BudgetReport`, `BudgetWatcher` (threaded JSONL tailer), `guarded_invoke` |
| `adc-harness-scbench-009` | `contracts/harness/adc-harness-scbench-009.md` | proposed | SCBench Agent plugin: `AdcHarnessAgent` + checkpoint→contract translation + `TraceSummary`→`UsageTracker` mapping |

## Execution Phases

Each phase exits when its validation gate (the harness `success_command`) passes. Do not advance until the gate is green.

### Phase 1 — Foundations: Domain ADTs and Router (step 01)
- **Contract sections:** `adc-harness-core-001.md`
  - `[DataModel: ADCContract]` `<adc-harness-core-datamodel-01>`
  - `[DataModel: SequenceStep]` `<adc-harness-core-datamodel-02>`
  - `[DataModel: ProofSuccess]` `<adc-harness-core-datamodel-03>`
  - `[DataModel: TypeMismatch]` `<adc-harness-core-datamodel-04>`
  - `[DataModel: Escalation]` `<adc-harness-core-datamodel-05>`
  - `[DataModel: ComputationResult]` `<adc-harness-core-datamodel-06>`
  - `[Tool: DynamicModelRouter]` `<adc-harness-core-tool-01>`
- **Validation gate:** `python -c 'from src.adc_harness.domain import ComputationResult; print("ADTs Valid")'`

### Phase 2 — Paranoid Sandbox (step 02)
- **Contract sections:** `adc-harness-core-001.md`
  - `[Tool: SandboxedEnvironment]` `<adc-harness-core-tool-02>`
  - `[Algorithm: Bottom-Truncation]` `<adc-harness-core-algo-03>`
  - `[Constraint: Paranoid I/O]` `<adc-harness-core-constraint-05>`
- **Validation gate:** `pytest tests/test_sandbox.py`

### Phase 3 — State Monad / Linear Workspace (step 03)
- **Contract sections:** `adc-harness-core-001.md`
  - `[Tool: WorkspaceManager]` `<adc-harness-core-tool-03>`
  - `[Algorithm: Snapshot Semantics]` `<adc-harness-core-algo-01>`
  - `[Algorithm: Rollback Semantics]` `<adc-harness-core-algo-02>`
  - `[Constraint: Linear Workspace]` `<adc-harness-core-constraint-04>`
- **Validation gate:** `pytest tests/test_state.py`

### Phase 4 — Circuit Breakers and Backpressure (step 04)
- **Contract sections:** `adc-harness-runtime-002.md`
  - `[Algorithm: detect_thrashing]` `<adc-harness-runtime-algo-01>`
  - `[Tool: yield_to_architect]` `<adc-harness-runtime-tool-01>`
- **Validation gate:** `pytest tests/test_breakers.py`

### Phase 5 — Intersection-Type Verifier (step 05)
- **Contract sections:** `adc-harness-runtime-002.md`
  - `[Algorithm: CumulativeVerifier]` `<adc-harness-runtime-algo-02>`
  - `[DataModel: VerifierOutcome]` `<adc-harness-runtime-datamodel-01>`
- **Validation gate:** `pytest tests/test_verifier.py`

### Phase 6 — Morphism Evaluator (step 06)
- **Contract sections:** `adc-harness-runtime-002.md`
  - `[Agent: MorphismEvaluator]` `<adc-harness-runtime-agent-01>`
  - `[Algorithm: Bottom-Anchoring of Global Rules]` `<adc-harness-runtime-algo-03>`
- **Validation gate:** `pytest tests/test_worker.py`

### Phase 7 — Harness Orchestrator (step 07)
- **Contract sections:** `adc-harness-runtime-002.md`
  - `[Agent: HarnessRuntime]` `<adc-harness-runtime-agent-02>`
  - `[DataModel: RuntimeReport]` `<adc-harness-runtime-datamodel-02>`
  - `[Tool: Runtime CLI Entry]` `<adc-harness-runtime-tool-02>` — exposes `python -m adc_harness.runtime` with canonical exit codes (0/130/140) consumed by Phase 7.5
  - `[Tool: MatchExhaustivenessChecker]` `<adc-harness-runtime-tool-03>` — AST walker enforcing match-exhaustiveness; backs `test_match_is_exhaustive` tests
  - `[DataModel: ExhaustivenessViolation]` `<adc-harness-runtime-datamodel-03>`
- **Validation gate:** `pytest tests/test_runtime.py tests/_test_utils/`

### Phase 7.5 — Frontend Agent: HarnessManager (Actor–Compiler split)
The deterministic Compiler from Phases 1–7 needs an operator. Phase 7.5 specifies the conversational Actor — an LLM session driven by `roles/harness_manager.md` plus thin Python helpers — that drafts ADC contract files, invokes the Compiler as a single blocking tool, and resolves the returned Coproduct by mutating the contract rather than by writing code. The agent operates in two modes (`routine` / `novel`) selected by the upstream Phase 7.6 dispatcher.
- **Contract sections:** `adc-harness-manager-004.md`
  - `[Rationale: Actor–Compiler Pattern]` `<adc-harness-manager-rationale-01>`
  - `[Agent: HarnessManager]` `<adc-harness-manager-agent-01>` — dual-mode (routine / novel)
  - `[Tool: invoke_adc_compiler]` `<adc-harness-manager-tool-01>` — bridge tool, exit-code → Coproduct mapping (0 → ProofSuccess, 130 → TypeMismatch, 140 → Escalation, else → CompilerPanic)
  - `[DataModel: DraftContract]` `<adc-harness-manager-datamodel-01>`
  - `[DataModel: CompilerPanic]` `<adc-harness-manager-datamodel-02>`
  - `[Algorithm: ContractMutationOnTypeMismatch]` `<adc-harness-manager-algo-01>` — decompose / tighten-tools / clarify-command / prepend-precondition / escalate, bounded by `MAX_MUTATIONS = 3`
  - `[Algorithm: EscalationTriage]` `<adc-harness-manager-algo-02>` — categorical dispatch on worker_reasoning
  - `[Constraint: Actor Does Not Code]` `<adc-harness-manager-constraint-01>`
  - `[Constraint: Synchronous Manager]` `<adc-harness-manager-constraint-02>`
  - `[Constraint: Coproducts Only at the Bridge]` `<adc-harness-manager-constraint-03>`
  - `[Constraint: Bounded Mutation Budget]` `<adc-harness-manager-constraint-04>`
- **Validation gate:** `pytest tests/test_bridge.py tests/test_mutator.py tests/test_triage.py tests/test_harness_manager.py`
- **Precondition:** Phases 1–7 green; the Compiler must reliably exit with codes `{0, 130, 140}`.

### Phase 7.6 — CQRS Dispatcher and Agent-Runtime Integration
Phase 7.5 gives the harness one Actor. Phase 7.6 puts a CQRS triage front-door in front of it so read-only audits don't burn planner-tier tokens and so the integration with agent runtimes (Claude Code, OpenClaw, Hermes) is specified as a runtime-agnostic adapter layer rather than baked into Phase 7.5. The dispatcher is a stateless, single-tool agent on the cheap tier; it classifies the user prompt into `Query | RoutineCommand | NovelCommand` and hands off to `Analyst` or to `HarnessManager` (in routine or novel mode). Hook subversion — the host runtime's event bus does not fire while the Compiler subprocess runs — is encoded as a constraint that adapters must enforce.
- **Contract sections:** `adc-harness-dispatcher-005.md`
  - `[Rationale: CQRS Agent Architecture]` `<adc-harness-dispatcher-rat-01>`
  - `[Agent: Dispatcher]` `<adc-harness-dispatcher-agent-01>` — cheap-tier classifier
  - `[Agent: Analyst]` `<adc-harness-dispatcher-agent-02>` — read-only query handler
  - `[Tool: handoff_to_agent]` `<adc-harness-dispatcher-tool-01>` — synchronous control transfer
  - `[Tool: list_adc_contracts]` `<adc-harness-dispatcher-tool-02>` — contract discovery utility
  - `[DataModel: RoutedIntent]` `<adc-harness-dispatcher-dm-01>` — Coproduct: `Query | RoutineCommand | NovelCommand`
  - `[Algorithm: IntentClassification]` `<adc-harness-dispatcher-algo-01>` — pattern-first decision tree, ambiguity-defaults-to-Query
  - `[Constraint: Hook Subversion]` `<adc-harness-dispatcher-cons-01>`
  - `[Constraint: Dispatcher Stateless]` `<adc-harness-dispatcher-cons-02>`
  - `[Constraint: Read-Only Analyst]` `<adc-harness-dispatcher-cons-03>`
  - `[Algorithm: ReadOnlyBashSemantics]` `<adc-harness-dispatcher-algo-02>` — pipeline / redirect / substitution rules for `run_bash_readonly`
  - `[Tool: RuntimeAdapter]` `<adc-harness-dispatcher-tool-03>` — Python `Protocol` every concrete adapter must conform to
  - `[DataModel: EventBusToken]` `<adc-harness-dispatcher-dm-02>` — opaque handle for `suspend_event_bus`/`resume_event_bus`
  - `[Implementation: Runtime Adapters]` `<adc-harness-dispatcher-impl-01>` — claude_code / openclaw / hermes (concrete adapters deferred; conform to `<adc-harness-dispatcher-tool-03>`)
- **Validation gate:** `pytest tests/test_dispatcher.py tests/test_analyst.py tests/test_handoff.py tests/test_discovery.py tests/test_intent_classification.py tests/dispatcher/ tests/adapters/`
- **Precondition:** Phase 7.5 green; the HarnessManager dual-mode interface is exercisable.

### Phase 7.7 — Block Index (Task-Minified Worker Context)
Foundational efficiency layer; lands before ULL because every worker invocation in Phases 6–7 benefits from task-minified context. The block index makes the Parity-section + `ADC-IMPLEMENTS` marker graph queryable by `MorphismEvaluator`: `lookup_block(block_id)` returns slices (contract excerpt + windowed source/test excerpts + Parity-neighbor expansion) instead of forcing the worker to reconstruct that subset via `read_file`/`grep` every turn. Synchronous-rebuild discipline only (no watchers); index is part of the linear workspace (rolled back with code); slice truncation honors PARANOID I/O. The index is additive context, never gating — `read_file` and `grep` remain registered alongside `lookup_block`.
- **Contract sections:** `adc-harness-block-index-006.md`
  - `[Rationale: Task-Minified Worker Context via Design-Block Index]` `<adc-harness-blockindex-rat-01>`
  - `[Tool: lookup_block]` `<adc-harness-blockindex-tool-01>` — worker-facing query; returns `IndexLookupResult` Coproduct
  - `[Tool: rebuild_block_index]` `<adc-harness-blockindex-tool-02>` — explicit-trigger synchronous rebuild
  - `[DataModel: BlockRecord]` `<adc-harness-blockindex-dm-01>` — one row per indexed block
  - `[DataModel: BlockSlice]` `<adc-harness-blockindex-dm-04>` — bottom-truncatable slice payload
  - `[DataModel: IndexLookupResult]` `<adc-harness-blockindex-dm-05>` — `IndexHit | IndexMiss | IndexStale`
  - `[Constraint: Index is Additive Context]` `<adc-harness-blockindex-cons-01>`
  - `[Constraint: Synchronous Rebuild Only]` `<adc-harness-blockindex-cons-02>`
  - `[Constraint: Index Linear with Workspace]` `<adc-harness-blockindex-cons-03>`
  - `[Algorithm: Block Discovery via Heading Regex]` `<adc-harness-blockindex-algo-01>`
  - `[Algorithm: ADC-IMPLEMENTS Marker Scan]` `<adc-harness-blockindex-algo-02>`
  - `[Algorithm: Staleness Check]` `<adc-harness-blockindex-algo-03>`
  - `[Algorithm: Bottom-Anchored Slice Truncation]` `<adc-harness-blockindex-algo-04>`
  - `[Algorithm: Neighbor Expansion]` `<adc-harness-blockindex-algo-05>`
- **Validation gate:** `pytest tests/block_index/`
- **Precondition:** Phase 7.6 green; `MorphismEvaluator` exists and the dispatcher's `list_adc_contracts` is wired (the index extends discovery to the worker tier).

### Phase 8 — Tracing (Benchmark-Grade Observability)
- **Contract sections:** `adc-harness-tracing-007.md`
  - `[DataModel: TraceEvent]` `<adc-harness-tracing-dm-01>` — 9-variant Coproduct
  - `[DataModel: LLMUsage]` `<adc-harness-tracing-dm-02>` — token + cost accounting
  - `[DataModel: ModelCostRate]` `<adc-harness-tracing-dm-03>` + default rate table
  - `[DataModel: TraceSummary]` `<adc-harness-tracing-dm-04>` — bench-compatible row
  - `[Tool: Tracer]` `<adc-harness-tracing-tool-01>` — synchronous JSONL writer + `NullTracer`
  - `[Tool: TraceReplay]` `<adc-harness-tracing-tool-02>` — `replay` + `RunTimeline`
  - `[Tool: trace_summary]` `<adc-harness-tracing-tool-03>` — `summarize`
  - `[Algorithm: TurnTimingInstrumentation]` `<adc-harness-tracing-algo-01>` — wires `Tracer` into `MorphismEvaluator`
  - `[Algorithm: RuntimeInstrumentation]` `<adc-harness-tracing-algo-02>` — wires `Tracer` into `HarnessRuntime` (`RollbackPerformed`)
  - `[Algorithm: TokenAccounting]` `<adc-harness-tracing-algo-03>` — extends `LLMResponse` with `usage`
  - `[Constraint: Trace is Additive Observability]` `<adc-harness-tracing-cons-01>` — degrade not raise
  - `[Constraint: Synchronous Tracing Only]` `<adc-harness-tracing-cons-02>` — no async/threads
  - `[Constraint: Trace Linear with Workspace]` `<adc-harness-tracing-cons-03>` — `.adc/trace/` wiped by rollback
  - `[Constraint: Bottom-Truncated Event Payloads]` `<adc-harness-tracing-cons-04>` — 2000-char free-text cap
- **Validation gate:** `pytest tests/tracing/`
- **Precondition:** Phase 7 green; `MorphismEvaluator` and `HarnessRuntime` exist and accept additive constructor arguments without breaking existing callers (default `NullTracer`).

### Phase 8.1 — Smoke Test (no LLM)
Wire-validation before any live calls. Implements `BudgetWatcher` (`src/adc_harness/budget/`) — tails the Phase 8 JSONL trace in a thread, sums `LLMUsage.cost_usd`, signals SIGTERM on cap breach. Adds `tests/e2e/test_smoke.py` driving a 2-step contract through the full Actor→Compiler→Worker→Verifier→Tracer stack with a `_ScriptedClient` returning canned responses. Zero API calls.
- **Contract sections:** `adc-harness-budget-008.md` — `[DataModel: BudgetCap]` `<adc-harness-budget-dm-01>`, `[DataModel: BudgetReport]` `<adc-harness-budget-dm-02>`, `[Tool: BudgetWatcher]` `<adc-harness-budget-tool-01>`, `[Tool: guarded_invoke]` `<adc-harness-budget-tool-02>`, `[Algorithm: TraceTailing]` `<adc-harness-budget-algo-01>`, plus `<adc-harness-budget-cons-01..04>` (out-of-process / bounded-thread / SIGTERM-SIGKILL / fail-closed).
- **Validation gate:** `pytest tests/e2e/test_smoke.py tests/budget/`
- **Cost ceiling:** $0 (no LLM)

### Phases 8.2–8.6 — iterate-bench Live Sweeps (SUPERSEDED by Phase 9)
Original sequence: 8.2 single live task ($2 cap, $0.50 expected); 8.3 three monitored live tasks ($10 cap, $3 expected); 8.4 iterate-bench adapter (no LLM); 8.5 eight-task simple sweep ($20 cap, $10 expected); 8.6 full 48-task comparison sweep ($100 cap, $50 expected). All five SUPERSEDED for the comparison goal by Phase 9 (SCBench substrate); kept in roadmap as historical lineage. Comparison effort flows through SCBench, not iterate-bench's bespoke runner. **Validation gates / cost caps preserved in git history** (commit `434babd` Phase 8 contract).

### Phase 9 — SCBench Integration
Pivot comparison substrate from iterate-bench (Phases 8.5.1–8.5.8c accumulated 8+ sub-phases of integration sediment: path conventions, parent-workspace layout, claude CLI cost-reporting gaps, mtime-freshness conflicts) to `SlopCodeBench` — purpose-built for iterative-refinement measurement with Docker isolation, uv tooling, a documented `Agent` ABC plugin, a built-in `claude_code` baseline, and a public leaderboard. Harness internals (`WorkspaceManager`, `MorphismEvaluator`, `HarnessManager`, `BudgetWatcher`, MinHash detector, Phase 8 tracing) reused as-is; this phase wires a thin SCBench plugin.
- **Contract sections:** `adc-harness-scbench-009.md` — `[Rationale]` `<adc-harness-scbench-rat-01>`; `[Agent: AdcHarnessAgent]` `<adc-harness-scbench-agent-01>` (implements SCBench `Agent` ABC: `_from_config`/`setup`/`run`/`reset`/`save_artifacts`/`cleanup`); `[DataModel: ScbenchAgentConfig]` `<adc-harness-scbench-dm-01>`; `[DataModel: CheckpointOutcome]` `<adc-harness-scbench-dm-02>` (3-variant Coproduct: `CheckpointSuccess | CheckpointFailure | CheckpointBudgetCapped`); `[Algorithm: CheckpointToContractTranslation]` `<adc-harness-scbench-algo-01>` (task string → 3-step ADCContract); `[Algorithm: TraceSummaryToUsageTracker]` `<adc-harness-scbench-algo-02>`; `[Algorithm: BoundaryArtifactSerialization]` `<adc-harness-scbench-algo-03>`; `[Constraint: SCBench Owns The Session]` `<adc-harness-scbench-cons-01>`; `[Constraint: Workspace Linear Per Checkpoint, Not Across]` `<adc-harness-scbench-cons-02>` (rollback inside checkpoint OK; ACROSS forbidden — would defeat iteration measurement); `[Constraint: Bottom-Truncated Boundary I/O]` `<adc-harness-scbench-cons-03>`; `[Implementation: SCBench Plugin Registration]` `<adc-harness-scbench-impl-02>` (in-tree dev; upstream PR deferred to Phase 11).
- **Validation gate:** `pytest tests/scbench/`
- **Precondition:** Phases 8 (tracing), 8.5.7 (HarnessManager refine mode), and 8.1 (`BudgetWatcher`/`guarded_invoke`) all green.
- **Cost ceiling:** $50 expected for ~5-problem comparison; $150 hard cap for full 20-problem sweep (Phase 9b, after 9 green).

### Phase 10 — Cherry-Pick ULL (deferred)
- **Contract:** `adc-library-loader-003.md` (`status: deferred`).
- **Precondition:** Phases 1–8 green end-to-end on a non-trivial sample; Phase 8 tracing wired so ULL's `MarkerVerifier` can replace the v1 ripgrep `adc_implements_marker_count` in `[Tool: trace_summary] <adc-harness-tracing-tool-03>` (99.2% token reduction).
- **Scope:** Port `src/adc/library_loader/*` from PR #8 into `src/adc_harness/library_loader/` (namespace move); wire `LibraryVerifier` as a Sandbox-dispatchable `MorphismEvaluator` tool.
- **Validation gate:** `pytest tests/library_loader/`

### Phase 11 — Cherry-Pick PR #8 Prompt Insights (not a contract)
Punch-list of role-prompt edits in `roles/`; no new contracts. **Auditor:** specify Sonnet in `roles/auditor.md` (Haiku undermatches — produced PR #8's 0%-compliance regressions); add globbing of `**File:**` / `**Implementation Scope:**` paths. **JSON unwrap:** `roles/code_generator.md` + `roles/auditor.md` strip ```` ```json ```` fences before `json.loads`. **Refactorer role:** port from PR #8 into `roles/refactorer.md` (or merge into `roles/refiner.md`).

## What We Are NOT Doing
- **Not merging PR #8 as-is** (conflicts; bundles features being replaced); **not porting `sequential_workflow.py`** (typed harness supersedes it); **not porting `.qmd` Quarto files** (plain `.md` only after commit `6bd78c3`).
- **Not introducing event hooks, asyncio, or background daemons** in the harness (`<adc-harness-core-constraint-01>`); BudgetWatcher is parent-process only (`<adc-harness-budget-cons-01>`).
- **Not implementing ULL before harness validated** — Phase 10 gated on Phases 1–9.
