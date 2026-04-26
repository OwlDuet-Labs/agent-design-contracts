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
- **Validation gate:** `pytest tests/e2e/test_smoke.py tests/budget/`
- **Cost ceiling:** $0 (no LLM)

### Phase 8.2 — Single Live Task ($2 cap)
First real-API run. Translate `adc-task-001-rest-api` from `../iterate-bench/swe_bench_adc/tasks/adc_tasks.jsonl` into an ADCContract YAML, run via `python -m adc_harness.runtime` wrapped in `BudgetWatcher` with `max_cost_usd=2.00`, `max_wall_seconds=300`. Use `$ANTHROPIC_ITERATE_BENCH_API_KEY`. Capture full TraceSummary; verify watcher fires correctly on simulated overrun (test mode).
- **Validation gate:** task completes ProofSuccess OR watcher cleanly aborts under cap; final cost recorded
- **Cost ceiling:** $2 (hard cap), $0.50 (expected)

### Phase 8.3 — Three Monitored Live Tasks ($10 cap)
Sequential execution of 3 simple tasks with `[y/n]` interactive gate between each. Compare per-task cost / duration / token use against the `sequential_workflow.py` baseline if previously recorded in `evaluations/`.
- **Validation gate:** all 3 complete; cost variance documented
- **Cost ceiling:** $10 (hard cap across all 3), $3 (expected)

### Phase 8.4 — iterate-bench Adapter
Implements `/Volumes/X10/owl/adc/iterate-bench/swe_bench_adc/adapters/adc_harness_adapter.py` matching the existing `claude_code_adapter.py` interface; wraps the harness with the BudgetWatcher; emits `EvaluationResult` rows. Unit tests use `_ScriptedClient` (no API calls).
- **Validation gate:** `pytest swe_bench_adc/tests/test_adc_harness_adapter.py`
- **Cost ceiling:** $0 (no LLM in unit tests)

### Phase 8.5 — Eight-Task Simple Sweep ($20 cap)
`runners/run_comprehensive_evaluation.py --method adc-harness --tasks simple-only` against the 8 simple tasks. Per-task budget enforced. Per-task `[y/n]` gate disabled (autopilot) but a session-wide budget kill-switch is enabled.
- **Validation gate:** ≥6 of 8 complete with ProofSuccess; per-task cost ≤ $3; total ≤ $20
- **Cost ceiling:** $20 (hard session cap), $10 (expected)

### Phase 8.6 — Full 48-Task Comparison Sweep ($100 cap)
Full head-to-head: `adc-harness` vs `adc-sequential` across all 48 tasks. Gated on Phase 8.5 demonstrating cost stability AND explicit user approval before execution.
- **Validation gate:** comparison report with cost / success-rate / token-efficiency deltas
- **Cost ceiling:** $100 (hard session cap), $50 (expected)
- **Precondition:** Phase 8.5 green AND user approval

### Phase 9 — Cherry-Pick ULL (deferred)
- **Contract:** `adc-library-loader-003.md` (frontmatter `status: deferred`)
- **Precondition:** Phases 1–8 complete and green end-to-end on a non-trivial sample contract; Phase 8 tracing wired so ULL's `MarkerVerifier` can replace the v1 ripgrep-based `adc_implements_marker_count` in `[Tool: trace_summary] <adc-harness-tracing-tool-03>` for the 99.2% token reduction.
- **Scope:** Port `src/adc/library_loader/*` from PR #8 into `src/adc_harness/library_loader/` (note the namespace move). Wire `LibraryVerifier` as a tool dispatchable by `MorphismEvaluator` through the Sandbox.
- **Validation gate:** `pytest tests/library_loader/`

### Phase 10 — Cherry-Pick PR #8 Prompt Insights (not a contract)
A punch-list to fold into existing role markdown files in `roles/`. No new contracts; these are role-prompt edits.

- **Auditor model selection:** Update `roles/auditor.md` to specify Sonnet (not Haiku) for compliance audits — Haiku undermatches the task complexity and produces the 0%-compliance regressions seen in PR #8.
- **Auditor file discovery via Parity globs:** Add to `roles/auditor.md` an instruction to discover implementation files by globbing the paths listed under `**File:** \`...\`` and `**Implementation Scope:** \`...\`` lines in each contract's Parity sections.
- **JSON extraction from markdown-wrapped responses:** Add a small utility note in `roles/code_generator.md` and `roles/auditor.md` describing how to unwrap fenced-JSON returned from LLMs (strip ```` ```json ```` fences before `json.loads`).
- **Refactorer role:** Port the refactorer role definition from PR #8 into `roles/refactorer.md` (or merge into `roles/refiner.md` if behavior overlaps — decide at port time).

## What We Are NOT Doing

- **Not merging PR #8 as-is.** It conflicts and bundles features we are explicitly replacing.
- **Not porting `sequential_workflow.py`.** The typed harness (`runtime.py` + `worker.py`) supersedes it. Do not copy this file forward under any name.
- **Not porting `.qmd` Quarto files.** The codebase is plain `.md` after commit `6bd78c3`. Any `.qmd` content from PR #8 is converted to `.md` (or dropped) on cherry-pick.
- **Not introducing event hooks, asyncio, or background daemons.** See `[Constraint: No Event Hooks]` `<adc-harness-core-constraint-01>`.
- **Not implementing ULL before the harness is validated.** Phase 9 is gated on Phases 1–8 passing.
