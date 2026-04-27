---
contract_id: "adc-harness-tracing-007"
title: "ADC Typed Harness — Benchmark-Grade Tracing (JSONL Event Stream)"
author: "OwlDuet-Labs"
status: "proposed"
version: 1.0
created_date: "2026-04-25"
last_updated: "2026-04-25"
---

### [Rationale: Benchmark-Grade Observability] <adc-harness-tracing-rat-01>
The harness from contracts 001–006 emits *correctness* tracing — `RuntimeReport`'s per-step Coproduct tuple, `[DataModel: TypeMismatch] <adc-harness-core-datamodel-04>`'s `trace` string, and the `compiler_trace` field on `[DataModel: CompilerPanic] <adc-harness-manager-datamodel-02>`. That is the right surface for the *typed* contract: every evaluation resolves to a Coproduct variant, and the variant carries enough trace to triage. It is, however, **not** the surface a benchmark consumer needs.

`/Volumes/X10/owl/adc/iterate-bench/swe_bench_adc/metrics/` quantifies harness performance against the PR #8 baseline (`sequential_workflow.py`). The metrics it expects are per-task: wall-clock duration, input/output/cache token counts, USD cost, model used per turn, success/failure rate, and `ADC-IMPLEMENTS` marker counts. None of that is currently captured by the harness — token usage is invisible to `MorphismEvaluator`, per-block timings are not recorded, and the model identifier never crosses the `LLMClient.generate` Protocol. Without this layer the harness cannot be benchmarked head-to-head against PR #8.

This contract closes the gap with an **additive** observability layer. The design follows the precedent in `[Constraint: Index is Additive Context] <adc-harness-blockindex-cons-01>`: the trace augments the runtime, never gates it. A failure in the tracer does not fail the harness run. The trace is a side-channel JSONL event stream written synchronously to `.adc/trace/run-<id>.jsonl`, replayable into a `RunTimeline` that summarizes into a `TraceSummary` row compatible with iterate-bench's `EvaluationResult` model.

The pattern is forced by the global rules from `[Implementation: Harness Core Architecture] <adc-harness-core-impl-01>`:

- **NO EVENT HOOKS** (`<adc-harness-core-constraint-01>`) — every event is written synchronously when emitted by the call-site (`MorphismEvaluator` or `HarnessRuntime`). No async, no threads, no background flushing daemon. See `[Constraint: Synchronous Tracing Only] <adc-harness-tracing-cons-02>`.
- **ALGEBRAIC DATA TYPES** (`<adc-harness-core-constraint-02>`) — every event variant is a `@dataclass(frozen=True, slots=True)` Sum/Product type. The 9 variants compose into a `TraceEvent` Coproduct whose match-exhaustiveness is enforced statically by `[Tool: MatchExhaustivenessChecker] <adc-harness-runtime-tool-03>`.
- **COPRODUCTS ONLY** (`<adc-harness-core-constraint-03>`) — `TraceEvent` is a `Union` alias dispatched by `match/case`; the `_test_utils/match_check.py` registry is extended to cover all 9 variants.
- **LINEAR WORKSPACE** (`<adc-harness-core-constraint-04>`) — `.adc/trace/` lives inside the workspace and is wiped by `[Algorithm: Rollback Semantics] <adc-harness-core-algo-02>`'s `git clean -fd` (the directory is gitignored alongside `.adc/index/`). See `[Constraint: Trace Linear with Workspace] <adc-harness-tracing-cons-03>`.
- **PARANOID I/O** (`<adc-harness-core-constraint-05>`) — every free-text field on an event (tool args, command output, trace summaries) is bottom-truncated to 2000 chars per `[Algorithm: Bottom-Truncation] <adc-harness-core-algo-03>`. See `[Constraint: Bottom-Truncated Event Payloads] <adc-harness-tracing-cons-04>`.

**Why JSONL.** The trace must be replay-friendly without loading the entire run into memory, must be append-safe under crash (each line is an atomic write), and must be human-readable for debugging. JSONL satisfies all three. The schema is versioned via `event_schema_version` so iterate-bench can detect drift.

**Worker default is `NullTracer`.** Every existing test in the suite continues to pass without modification because `MorphismEvaluator.__init__` and `HarnessRuntime.__init__` default `tracer` to `NullTracer()`, which drops events on the floor and creates no files.

---

### [Implementation: Tracing Architecture] <adc-harness-tracing-impl-01>
The tracing layer is a Python package at `src/adc_harness/tracing/`, organized as five pure modules with no daemons and no implicit global state. The trace store is one append-only JSONL file per run at `.adc/trace/run-<id>.jsonl`. The directory `.adc/trace/` is gitignored and treated as part of the linear workspace per `[Tool: WorkspaceManager] <adc-harness-core-tool-03>` discipline.

**Parity:**
- **Implementation Scope:** `src/adc_harness/tracing/`
  - `src/adc_harness/tracing/events.py` — `TraceEvent` ADT (9 variants)
  - `src/adc_harness/tracing/llm_usage.py` — `LLMUsage`, `ModelCostRate`, default rate table
  - `src/adc_harness/tracing/tracer.py` — `Tracer`, `NullTracer`
  - `src/adc_harness/tracing/replay.py` — `TraceReplay`, `RunTimeline`
  - `src/adc_harness/tracing/summary.py` — `TraceSummary`, `summarize`
  - `src/adc_harness/tracing/__init__.py` — clean re-exports
- **Tests:**
  - `tests/tracing/test_events.py`
  - `tests/tracing/test_llm_usage.py`
  - `tests/tracing/test_tracer.py`
  - `tests/tracing/test_replay.py`
  - `tests/tracing/test_summary.py`
  - `tests/tracing/test_worker_instrumentation.py`
  - `tests/tracing/test_runtime_instrumentation.py`
  - `tests/tracing/test_token_accounting.py`
  - `tests/tracing/test_integration.py`
  - `tests/tracing/test_static.py`

---

### [Constraint: Trace is Additive Observability] <adc-harness-tracing-cons-01>
The trace is a side-channel that augments the harness; it never gates execution. A failure in `Tracer.emit` (disk full, permission denied, encoding error) MUST log a one-line warning to stderr, set `Tracer.degraded = True`, and return silently. The harness MUST continue running and MUST resolve the contract on the same Coproduct it would have resolved without tracing. There is exactly one acceptable behavior on tracer failure: the run continues; the trace is incomplete.

**Why this matters.** Observability that can fail the system it observes is itself a failure mode. The benchmark consumer can detect a degraded trace by reading `Tracer.degraded` (or by observing missing events at replay time). Forcing the harness to halt because a JSONL line could not be flushed would re-introduce a non-local effect of the kind `[Constraint: No Event Hooks] <adc-harness-core-constraint-01>` exists to prevent.

**Enforcement.**
- `Tracer.emit` MUST wrap its `write` in `try/except (OSError, IOError, UnicodeError)` and degrade-not-raise.
- A test fixture under `tests/tracing/test_integration.py::test_tracer_failure_does_not_fail_run` MUST simulate a write failure (read-only trace dir) and assert the harness still completes successfully.

**Parity:**
- **Implementation Scope:** `src/adc_harness/tracing/tracer.py`, `src/adc_harness/worker.py` (call-sites swallow tracer panics)
- **Tests:** `tests/tracing/test_integration.py::test_tracer_failure_does_not_fail_run`

### [Constraint: Synchronous Tracing Only] <adc-harness-tracing-cons-02>
No async, no threads, no background flushing, no debouncing, no batching daemon. Each `TraceEvent` is written synchronously at the call-site that emits it: `MorphismEvaluator.evaluate_morphism` per turn, `HarnessRuntime.run` per block transition. This re-affirms `[Constraint: No Event Hooks] <adc-harness-core-constraint-01>` at the tracing layer.

**Permitted I/O modes (the complete enumeration):**
1. **Append+flush** — `Tracer.emit` calls `self._fh.write(line)` followed by `self._fh.flush()` synchronously. The OS may buffer below the file descriptor, but no application-level batching exists.
2. **Close on shutdown** — `Tracer.close()` is called explicitly by the call-site (typically a `finally` block in the harness factory). No `atexit` hooks; no signal handlers; no `__del__` magic.

Anything else (a thread that drains a queue, an async writer, a watchdog) is forbidden.

**Parity:**
- **Implementation Scope:** `src/adc_harness/tracing/tracer.py`
- **Tests:** `tests/tracing/test_tracer.py::test_no_async_or_threading_modules_imported`

### [Constraint: Trace Linear with Workspace] <adc-harness-tracing-cons-03>
`.adc/trace/` is part of the linear-type workspace governed by `[Constraint: Linear Workspace] <adc-harness-core-constraint-04>` and `[Tool: WorkspaceManager] <adc-harness-core-tool-03>`. A failed evaluation that triggers `WorkspaceManager.rollback(sha)` MUST leave `.adc/trace/` either (a) wiped entirely or (b) restored to the state at `sha`. Half-applied trace files (a `run-<id>.jsonl` mid-write that no longer matches any committed run) MUST NOT persist past rollback.

**Implementation guidance.**
- `.adc/trace/` MUST be added to `.gitignore` (the parent `.adc/` entry already covers it). The trace is regenerable; committing it would defeat the linear-type discipline.
- Because the trace is gitignored, `git clean -fd` (the second step of `[Algorithm: Rollback Semantics] <adc-harness-core-algo-02>`) erases it. This is the desired behavior: rollback wipes both code and trace in one atomic operation.
- The runtime MAY pass `tracer.close()` explicitly before returning from `run`, ensuring no half-flushed line outlives the call.

**Parity:**
- **Implementation Scope:** `.gitignore` (entry `.adc/` already present and covers `.adc/trace/`), `src/adc_harness/state.py` (no extra logic; `git clean -fd` already covers it)
- **Tests:** `tests/tracing/test_integration.py::test_rollback_wipes_trace`

### [Constraint: Bottom-Truncated Event Payloads] <adc-harness-tracing-cons-04>
Any free-text field on a `TraceEvent` (tool argument summaries, command output excerpts, trace strings) MUST be bottom-truncated to at most 2000 characters before serialization, using `[Algorithm: Bottom-Truncation] <adc-harness-core-algo-03>`. This honors `[Constraint: Paranoid I/O] <adc-harness-core-constraint-05>` at the trace layer.

**Affected fields:**
- `ToolCalled.args_summary`
- `ToolReturned.output_summary`
- `ThrashingDetected` payload fields
- `BlockEnded.outcome_kind` (categorical, not free-text — exempt)

Numerical fields (token counts, cost, duration_ms, exit_code) are NOT truncated — they are bounded by their type.

**Parity:**
- **Implementation Scope:** `src/adc_harness/tracing/events.py` (truncation applied in factory helpers / `__post_init__`)
- **Tests:** `tests/tracing/test_events.py::test_free_text_fields_bottom_truncated`

---

### [DataModel: TraceEvent] <adc-harness-tracing-dm-01>
The Coproduct (Sum type) bounding every event written to the JSONL stream. Mirrors the discipline of `[DataModel: ComputationResult] <adc-harness-core-datamodel-06>` and `[DataModel: IndexLookupResult] <adc-harness-blockindex-dm-05>`.

```python
TraceEvent = Union[
    BlockStarted,
    BlockEnded,
    TurnStarted,
    TurnEnded,
    ToolCalled,
    ToolReturned,
    ThrashingDetected,
    RollbackPerformed,
    WorkspaceUnchanged,
    LLMUsage,
]
```

**Common fields (every variant carries):**
- `event_type: str` — Discriminator string for JSONL deserialization (e.g., `"block_started"`); set by each variant's `__post_init__` if not already populated; defaults to `""`
- `event_schema_version: str` — Version string for forward-compatibility detection; defaults to `"1.0"`
- `wallclock_iso: str` — ISO 8601 UTC timestamp at emission; defaults to `""` (caller MUST populate)

**Variant: `BlockStarted`**
- `block_id: str` — Step ID being entered; defaults to `""`
- `step_index: int` — Zero-based index in `contract.sequence`; defaults to `0`
- `started_at: float` — UNIX wall-clock seconds at entry; defaults to `0.0`

**Variant: `BlockEnded`**
- `block_id: str` — Step ID being exited; defaults to `""`
- `step_index: int` — Zero-based index; defaults to `0`
- `outcome_kind: str` — One of `"proof_success"`, `"type_mismatch"`, `"escalation"` (string enum mirroring `ComputationResult` variants — string for JSONL portability); defaults to `""`
- `ended_at: float` — UNIX wall-clock seconds at exit; defaults to `0.0`
- `duration_ms: int` — Wall-clock duration in milliseconds (computed from `started_at`/`ended_at`); defaults to `0`

**Variant: `TurnStarted`**
- `block_id: str` — Step ID containing the turn; defaults to `""`
- `turn_index: int` — Zero-based turn index within the block; defaults to `0`
- `started_at: float` — UNIX wall-clock seconds; defaults to `0.0`

**Variant: `TurnEnded`**
- `block_id: str` — Step ID; defaults to `""`
- `turn_index: int` — Zero-based turn index; defaults to `0`
- `ended_at: float` — UNIX wall-clock seconds; defaults to `0.0`
- `duration_ms: int` — Turn duration in ms; defaults to `0`

**Variant: `ToolCalled`**
- `block_id: str` — Step ID; defaults to `""`
- `turn_index: int` — Turn index; defaults to `0`
- `tool_name: str` — Name of the tool invoked (e.g., `"run_bash"`); defaults to `""`
- `args_summary: str` — One-line argument summary (e.g., the bash command); bottom-truncated to 2000 chars per `[Constraint: Bottom-Truncated Event Payloads] <adc-harness-tracing-cons-04>`; defaults to `""`

**Variant: `ToolReturned`**
- `block_id: str` — Step ID; defaults to `""`
- `turn_index: int` — Turn index; defaults to `0`
- `tool_name: str` — Tool name (matches the corresponding `ToolCalled.tool_name`); defaults to `""`
- `exit_code: int` — Process exit code; defaults to `0`
- `output_summary: str` — Output excerpt (already bottom-truncated by `SandboxedEnvironment` to 2000 chars; re-truncated here as a defensive measure); defaults to `""`
- `duration_ms: int` — Tool execution duration in ms; defaults to `0`

**Variant: `ThrashingDetected`**
- `block_id: str` — Step ID where thrashing was detected; defaults to `""`
- `turn_index: int` — Turn index at detection (the turn that completed the third near-identical trace); defaults to `0`
- `similarity_score: float` — The minimum pairwise similarity over the last three traces (per `[Algorithm: detect_thrashing] <adc-harness-runtime-algo-01>`); defaults to `0.0`

**Variant: `RollbackPerformed`**
- `block_id: str` — Step ID at which rollback occurred; defaults to `""`
- `from_sha: str` — Pre-rollback HEAD SHA (the dirty/failed state); defaults to `""`
- `to_sha: str` — Target SHA (the snapshot taken at iteration start); defaults to `""`

**Variant: `WorkspaceUnchanged`** *(Phase 8.5.2 addition; `turns_since_write` added in Phase 8.5.3; `minhash_jaccard` added in Phase 8.5.6)*
- `block_id: str` — Step ID where consecutive turns produced an unchanged workspace; defaults to `""`
- `turn_index: int` — Turn index at which the unchanged hash was observed (i.e., the second turn in the unchanged pair); defaults to `0`
- `workspace_hash: str` — The shared content hash across the consecutive turns (typically a `git stash create -u` output SHA, or HEAD SHA when the tree is clean); defaults to `""`
- `turns_since_write: int` — Phase 8.5.3 third signal feeding `detect_thrashing`. The number of consecutive turns since the worker last wrote to the workspace, as observed at this `turn_index`. `0` means the model just wrote on the current turn (the unchanged event records a coincidental hash match); `>=3` means three consecutive read-only turns and is the value that combined with signals 1 and 2 fires the breaker. Defaults to `0`.
- `minhash_jaccard: float` — Phase 8.5.6 content-divergence signal that supersedes binary workspace stagnation in `detect_thrashing`. The Jaccard between this turn's workspace MinHash and the prior turn's, in `[0.0, 1.0]`: `1.0` = byte-equivalent line content (Claude is producing the same code), `0.0` = totally disjoint (Claude rewrote everything), intermediate = productive iteration. The breaker fires when the last 2 Jaccards both exceed `MINHASH_JACCARD_THRESHOLD` (0.9). Defaults to `0.0`.

Emitted by `MorphismEvaluator` whenever two adjacent turns produce identical hashes from `[Tool: WorkspaceManager] <adc-harness-core-tool-03>`'s `compute_workspace_hash`. Companion to `[Algorithm: detect_thrashing] <adc-harness-runtime-algo-01>`'s three-signal AND: this event surfaces the workspace-stagnation, write-counter, and content-divergence halves independently of whether the breaker fires. When the MinHash Jaccard is low (Claude is iterating productively but the binary hash happens to match — verification cycle), the breaker correctly holds back and this event records all three signals for analysis.

**Variant: `LLMUsage`** — see `[DataModel: LLMUsage] <adc-harness-tracing-dm-02>` for the full field list. This is the benchmark-critical event.

**Functional Design Note:** All 10 variants are `@dataclass(frozen=True, slots=True)`. Defaults eliminate Optional. `TraceEvent` is a `Union` alias, not a base class — Python 3.10+ structural pattern matching dispatches on type identity. JSONL serialization uses `dataclasses.asdict` keyed on `event_type`.

**Match-exhaustiveness.** Consumers (notably `summarize` in `tracing/summary.py`) MUST dispatch via `match/case` and MUST cover all 10 variants. A `case _:` fallthrough that does not raise is forbidden, mirroring `[Constraint: Coproducts Only] <adc-harness-core-constraint-03>`. Static enforcement comes from `[Tool: MatchExhaustivenessChecker] <adc-harness-runtime-tool-03>`; the default `variant_registry` is extended with `{"TraceEvent": ("BlockStarted", "BlockEnded", "TurnStarted", "TurnEnded", "ToolCalled", "ToolReturned", "ThrashingDetected", "RollbackPerformed", "WorkspaceUnchanged", "LLMUsage")}`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/tracing/events.py`
- **Tests:**
  - `tests/tracing/test_events.py::test_all_variants_are_frozen_dataclasses`
  - `tests/tracing/test_events.py::test_event_type_discriminator_set`
  - `tests/tracing/test_events.py::test_free_text_fields_bottom_truncated`
  - `tests/tracing/test_events.py::test_trace_event_union_membership`
  - `tests/tracing/test_static.py::test_match_exhaustiveness_on_trace_event`

### [DataModel: LLMUsage] <adc-harness-tracing-dm-02>
The benchmark-critical event. Captures one LLM API response's token / cost accounting. Required fields match the return shapes of Anthropic, OpenAI, and Gemini SDKs so an adapter layer can populate it from any provider.

- `block_id: str` — Step ID containing the LLM call; defaults to `""`
- `turn_index: int` — Turn index within the block; defaults to `0`
- `model: str` — Model identifier as returned by the provider (e.g., `"claude-opus-4-20250514"`, `"claude-sonnet-4-20250929"`); defaults to `""`
- `input_tokens: int` — Non-cached input tokens consumed; defaults to `0`
- `output_tokens: int` — Output tokens generated; defaults to `0`
- `cache_read_tokens: int` — Tokens read from prompt cache (Anthropic `cache_read_input_tokens`; equivalent fields on other providers); defaults to `0`
- `cache_write_tokens: int` — Tokens written to prompt cache (Anthropic `cache_creation_input_tokens`); defaults to `0`
- `cost_usd: float` — USD cost computed from token counts via the active `ModelCostRate`; defaults to `0.0`
- Plus the common `event_type`, `event_schema_version`, `wallclock_iso` fields shared by every `TraceEvent` variant.

**Functional Design Note:** Frozen dataclass with `slots=True`. `cost_usd` is computed at emission time (not at summary time) so the recorded cost reflects the rate table active when the call was made — locking in the price the user actually paid. A helper `LLMUsage.from_anthropic_response(response, model_id, rate_table)` constructor handles the SDK-specific field mapping; analogous helpers for OpenAI / Gemini are deferred (not in v1; the worker's LLM adapter is responsible for population).

**Parity:**
- **Implementation Scope:** `src/adc_harness/tracing/llm_usage.py::LLMUsage`
- **Tests:**
  - `tests/tracing/test_llm_usage.py::test_llm_usage_is_frozen`
  - `tests/tracing/test_llm_usage.py::test_llm_usage_defaults`
  - `tests/tracing/test_llm_usage.py::test_llm_usage_cost_computation`
  - `tests/tracing/test_llm_usage.py::test_llm_usage_from_anthropic_response_shape`

### [DataModel: ModelCostRate] <adc-harness-tracing-dm-03>
Per-model pricing record used to convert token counts into USD cost at `LLMUsage` emission time.

- `model_id: str` — Provider-specific model identifier (e.g., `"claude-opus-4-20250514"`); defaults to `""`
- `input_per_mtok: float` — USD per million non-cached input tokens; defaults to `0.0`
- `output_per_mtok: float` — USD per million output tokens; defaults to `0.0`
- `cache_read_per_mtok: float` — USD per million cache-read tokens (typically 10x cheaper than `input_per_mtok`); defaults to `0.0`
- `cache_write_per_mtok: float` — USD per million cache-write tokens (typically 1.25x `input_per_mtok` for Anthropic 5-minute cache); defaults to `0.0`

**Default rate table.** Lives in the same module as `ModelCostRate` and covers the Claude 4.x family at the rates published by Anthropic at contract creation date. The table is editable (callers may construct their own `ModelCostRate` and pass it to `LLMUsage` constructors) but provides sensible defaults so benchmarks work without configuration. Unknown models fall back to a conservative default rate (treated as the highest-tier rate to avoid under-counting cost).

**Functional Design Note:** Frozen dataclass with `slots=True`. The default rate table is a module-level `dict[str, ModelCostRate]` mapping `model_id → ModelCostRate`; lookups are pure (no env-var reads, no network).

**Parity:**
- **Implementation Scope:** `src/adc_harness/tracing/llm_usage.py::ModelCostRate`, `src/adc_harness/tracing/llm_usage.py::DEFAULT_RATE_TABLE`
- **Tests:**
  - `tests/tracing/test_llm_usage.py::test_model_cost_rate_is_frozen`
  - `tests/tracing/test_llm_usage.py::test_default_rate_table_includes_claude_4_family`
  - `tests/tracing/test_llm_usage.py::test_unknown_model_falls_back_to_conservative_rate`

### [DataModel: TraceSummary] <adc-harness-tracing-dm-04>
The bench-compatible result row produced by `summarize(timeline)`. Aggregates a full `RunTimeline` of events into a single row that maps directly into iterate-bench's `EvaluationResult` / `IterationResult` model.

- `run_id: str` — Stable identifier for the run (matches the `<id>` in `.adc/trace/run-<id>.jsonl`); defaults to `""`
- `contract_id: str` — The contract whose execution produced this run; defaults to `""`
- `outcome: str` — One of `"success"`, `"type_mismatch"`, `"escalation"`, `"panic"` (string enum mirroring `RuntimeReport.status` plus the `panic` case for non-canonical exits); defaults to `""`
- `total_duration_ms: int` — Wall-clock duration from earliest `BlockStarted` to latest `BlockEnded`; defaults to `0`
- `total_input_tokens: int` — Sum of `LLMUsage.input_tokens` across all events; defaults to `0`
- `total_output_tokens: int` — Sum of `LLMUsage.output_tokens`; defaults to `0`
- `total_cache_read_tokens: int` — Sum of `LLMUsage.cache_read_tokens`; defaults to `0`
- `total_cache_write_tokens: int` — Sum of `LLMUsage.cache_write_tokens`; defaults to `0`
- `total_cost_usd: float` — Sum of `LLMUsage.cost_usd`; defaults to `0.0`
- `block_count: int` — Number of distinct `BlockStarted` events; defaults to `0`
- `turn_count: int` — Number of distinct `TurnStarted` events; defaults to `0`
- `tool_call_count: int` — Number of `ToolCalled` events; defaults to `0`
- `rollback_count: int` — Number of `RollbackPerformed` events; defaults to `0`
- `thrashing_event_count: int` — Number of `ThrashingDetected` events; defaults to `0`
- `models_used: tuple[str, ...]` — Distinct `LLMUsage.model` values in first-seen order; defaults to `()`
- `adc_implements_marker_count: int` — Number of `ADC-IMPLEMENTS` markers in the workspace at run-end. Computed by ripgrepping `src/` (or any non-test source root) through `[Tool: SandboxedEnvironment] <adc-harness-core-tool-02>`. When `[Tool: LibraryVerifier] <adc-library-loader-tool-01>` (deferred contract 003) lands, the marker scan SHOULD migrate to `MarkerVerifier.find_markers()` for ~99% token reduction. In v1 a simple ripgrep is sufficient; defaults to `0`
- `event_schema_version: str` — Forward-compatibility field; defaults to `"1.0"`

**Method: `to_iterate_bench_row()` -> dict** — Returns a dict whose keys match the field names expected by iterate-bench's `IterationResult.to_dict()` (cross-referenced against `/Volumes/X10/owl/adc/iterate-bench/swe_bench_adc/models.py` at v1). The shape is:
```python
{
  "task_id": run_id,
  "contract_id": contract_id,
  "method": "adc-harness",
  "execution": {
    "status": outcome,
    "duration_seconds": total_duration_ms // 1000,
  },
  "metrics": {
    "tokens": {
      "input": total_input_tokens,
      "output": total_output_tokens,
      "cache_read": total_cache_read_tokens,
      "cache_write": total_cache_write_tokens,
    },
    "cost_usd": total_cost_usd,
    "blocks": block_count,
    "turns": turn_count,
    "tool_calls": tool_call_count,
    "rollbacks": rollback_count,
    "thrashing_events": thrashing_event_count,
    "adc_compliance": {
      "implements_markers": adc_implements_marker_count,
    },
  },
  "models_used": list(models_used),
  "event_schema_version": event_schema_version,
}
```

A test under `tests/tracing/test_summary.py::test_to_iterate_bench_row_shape` defensively reads `/Volumes/X10/owl/adc/iterate-bench/swe_bench_adc/models.py` at test time and asserts the row produces all keys iterate-bench's loader expects. If iterate-bench's schema drifts, the test fails loudly — a forced sync point.

**Functional Design Note:** Frozen dataclass with `slots=True`. All collection fields are `tuple[...]`. `total_*` fields are computed exactly once by `summarize` and never mutated; the dataclass is consumed read-only by the iterate-bench loader.

**Parity:**
- **Implementation Scope:** `src/adc_harness/tracing/summary.py::TraceSummary`
- **Tests:**
  - `tests/tracing/test_summary.py::test_summary_is_frozen`
  - `tests/tracing/test_summary.py::test_summary_aggregates_token_totals`
  - `tests/tracing/test_summary.py::test_summary_counts_blocks_and_turns`
  - `tests/tracing/test_summary.py::test_summary_records_models_used_in_order`
  - `tests/tracing/test_summary.py::test_to_iterate_bench_row_shape`

---

### [Tool: Tracer] <adc-harness-tracing-tool-01>
Synchronous append-only writer. The single I/O boundary for emitting `TraceEvent`s.

**Interface:**
```python
class Tracer:
    def __init__(self, trace_dir: pathlib.Path, run_id: str) -> None: ...
    def emit(self, event: TraceEvent) -> None: ...
    def close(self) -> None: ...
    @classmethod
    def null(cls) -> "NullTracer": ...
```

**Behavior:**
1. Constructor opens `<trace_dir>/run-<run_id>.jsonl` in append mode (creating `<trace_dir>` if absent). The file handle is held open for the run's lifetime so each `emit` is one atomic `write+flush`.
2. `emit(event)` serializes the event via `dataclasses.asdict`, JSON-encodes it on one line, writes the line + newline to the open file, and flushes. If any I/O error occurs (`OSError`, `IOError`, `UnicodeError`), the tracer logs a one-line warning to stderr, sets `self.degraded = True`, and returns silently per `[Constraint: Trace is Additive Observability] <adc-harness-tracing-cons-01>`.
3. `close()` closes the file handle. Idempotent — calling `close()` twice is a no-op. Called explicitly by the harness factory in a `finally` block; never via `atexit` or `__del__`.
4. `Tracer.null()` returns a `NullTracer` instance whose `emit` and `close` are no-ops — used by tests and by call-sites that disable tracing.

**Determinism.** Same `(trace_dir, run_id)` against the same sequence of events → byte-identical JSONL output (modulo `wallclock_iso` which is caller-set). No buffering above the OS layer; no batching.

**Parity:**
- **Implementation Scope:** `src/adc_harness/tracing/tracer.py::Tracer`, `src/adc_harness/tracing/tracer.py::NullTracer`
- **Tests:**
  - `tests/tracing/test_tracer.py::test_tracer_writes_jsonl_to_real_file`
  - `tests/tracing/test_tracer.py::test_tracer_emit_roundtrips_event_fields`
  - `tests/tracing/test_tracer.py::test_tracer_degrades_on_write_failure`
  - `tests/tracing/test_tracer.py::test_tracer_close_is_idempotent`
  - `tests/tracing/test_tracer.py::test_null_tracer_creates_no_files`
  - `tests/tracing/test_tracer.py::test_no_async_or_threading_modules_imported`

### [Tool: TraceReplay] <adc-harness-tracing-tool-02>
Reads a JSONL trace file back into a `RunTimeline`. Robust to corrupted lines.

**Interface:**
```python
def replay(trace_path: pathlib.Path) -> RunTimeline

@dataclass(frozen=True, slots=True)
class RunTimeline:
    events: tuple[TraceEvent, ...]
    # Computed properties:
    def per_block_durations_ms(self) -> dict[str, int]: ...
    def total_cost_usd(self) -> float: ...
    def total_tokens(self) -> tuple[int, int]: ...  # (input, output)
```

**Behavior:**
1. Read `trace_path` line by line.
2. For each line: `json.loads`, dispatch on `event_type` to the appropriate dataclass constructor, append to `events`.
3. Corrupted lines (invalid JSON, unknown `event_type`, missing required fields) are skipped with a one-line warning to stderr; the rest of the file is preserved. This honors the additive-observability principle — a partial trace is more useful than no trace.
4. Returns `RunTimeline(events=tuple(events))`. If the file does not exist, returns `RunTimeline(events=())`.

**Computed properties.** `RunTimeline` exposes pure functions over the event tuple: `per_block_durations_ms` walks `BlockStarted`/`BlockEnded` pairs; `total_cost_usd` sums `LLMUsage.cost_usd`; `total_tokens` sums input/output. These are derived; the source of truth is `events`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/tracing/replay.py::replay`, `src/adc_harness/tracing/replay.py::RunTimeline`
- **Tests:**
  - `tests/tracing/test_replay.py::test_replay_reconstructs_events`
  - `tests/tracing/test_replay.py::test_replay_skips_corrupted_lines`
  - `tests/tracing/test_replay.py::test_replay_returns_empty_on_missing_file`
  - `tests/tracing/test_replay.py::test_run_timeline_per_block_durations`
  - `tests/tracing/test_replay.py::test_run_timeline_total_cost`

### [Tool: trace_summary] <adc-harness-tracing-tool-03>
Collapses a `RunTimeline` into a `TraceSummary` row.

**Interface:**
```python
def summarize(
    timeline: RunTimeline,
    *,
    run_id: str = "",
    contract_id: str = "",
    workspace: pathlib.Path | None = None,
) -> TraceSummary
```

**Behavior:**
1. Walk `timeline.events`. Use `match/case` over the `TraceEvent` Coproduct (statically enforced exhaustive per `[Tool: MatchExhaustivenessChecker] <adc-harness-runtime-tool-03>`).
2. Aggregate per variant:
   - `BlockStarted` → increment `block_count`; record `started_at` if it's the earliest seen.
   - `BlockEnded` → record `ended_at` if it's the latest seen; map `outcome_kind` to the final `outcome` (the last `BlockEnded`'s kind wins, defaulting to `"success"` if every block ended in `proof_success`).
   - `TurnStarted` → increment `turn_count`.
   - `TurnEnded` → no-op (turn count is `TurnStarted`-driven).
   - `ToolCalled` → increment `tool_call_count`.
   - `ToolReturned` → no-op (tool call count is `ToolCalled`-driven).
   - `ThrashingDetected` → increment `thrashing_event_count`.
   - `RollbackPerformed` → increment `rollback_count`.
   - `LLMUsage` → accumulate `total_input_tokens`, `total_output_tokens`, `total_cache_read_tokens`, `total_cache_write_tokens`, `total_cost_usd`; append `model` to `models_used` if not already present.
3. Compute `total_duration_ms` from earliest-start / latest-end across `BlockStarted`/`BlockEnded`.
4. If `workspace` is provided, count `ADC-IMPLEMENTS` markers via ripgrep through `SandboxedEnvironment` (or a simple grep fallback) and record `adc_implements_marker_count`. If `workspace` is `None`, leave the count at `0`.
5. Return the assembled `TraceSummary`.

**Determinism.** Same `RunTimeline` + same `run_id`/`contract_id` → identical `TraceSummary` (modulo the marker count, which depends on workspace state).

**Parity:**
- **Implementation Scope:** `src/adc_harness/tracing/summary.py::summarize`
- **Tests:**
  - `tests/tracing/test_summary.py::test_summarize_handles_empty_timeline`
  - `tests/tracing/test_summary.py::test_summarize_walks_all_variants`
  - `tests/tracing/test_summary.py::test_summarize_records_outcome_from_last_block_ended`
  - `tests/tracing/test_summary.py::test_summarize_counts_marker_files_when_workspace_given`

---

### [Algorithm: TurnTimingInstrumentation] <adc-harness-tracing-algo-01>
Wires `Tracer` into `[Agent: MorphismEvaluator] <adc-harness-runtime-agent-01>`'s loop. The worker accepts an optional `tracer: Tracer` constructor argument (defaulting to `NullTracer()`); emits `BlockStarted` on entry, `TurnStarted` / `TurnEnded` per loop iteration, `ToolCalled` / `ToolReturned` per tool dispatch, `ThrashingDetected` when the breaker trips, and `BlockEnded` on resolution.

**Pseudocode:**
```python
def evaluate_morphism(self, block, contract):
    block_started_at = time.time()
    self.tracer.emit(BlockStarted(
        block_id=block.step_id, step_index=self._step_index,
        started_at=block_started_at, wallclock_iso=_iso_now(),
    ))
    try:
        for turn in range(self.max_turns):
            turn_started_at = time.time()
            self.tracer.emit(TurnStarted(block_id=block.step_id, turn_index=turn,
                                         started_at=turn_started_at, wallclock_iso=_iso_now()))
            # ... existing loop body ...
            for call in response.tool_calls:
                self.tracer.emit(ToolCalled(
                    block_id=block.step_id, turn_index=turn,
                    tool_name=call.name,
                    args_summary=_truncate_2000(json.dumps(call.arguments)),
                    wallclock_iso=_iso_now(),
                ))
                tool_started_at = time.time()
                tool_result = self.sandbox.run(...)
                tool_duration_ms = int((time.time() - tool_started_at) * 1000)
                self.tracer.emit(ToolReturned(
                    block_id=block.step_id, turn_index=turn,
                    tool_name=call.name, exit_code=tool_result.exit_code,
                    output_summary=_truncate_2000(tool_result.output),
                    duration_ms=tool_duration_ms, wallclock_iso=_iso_now(),
                ))
            # If the LLM response carries usage, emit it here.
            if response.usage is not None:
                self.tracer.emit(response.usage)
            # ... verify, thrashing check, etc ...
            if thrashing_tripped:
                self.tracer.emit(ThrashingDetected(
                    block_id=block.step_id, turn_index=turn,
                    similarity_score=score, wallclock_iso=_iso_now(),
                ))
            turn_ended_at = time.time()
            self.tracer.emit(TurnEnded(
                block_id=block.step_id, turn_index=turn,
                ended_at=turn_ended_at,
                duration_ms=int((turn_ended_at - turn_started_at) * 1000),
                wallclock_iso=_iso_now(),
            ))
    finally:
        block_ended_at = time.time()
        outcome_kind = _kind_of(result)  # "proof_success" | "type_mismatch" | "escalation"
        self.tracer.emit(BlockEnded(
            block_id=block.step_id, step_index=self._step_index,
            outcome_kind=outcome_kind,
            ended_at=block_ended_at,
            duration_ms=int((block_ended_at - block_started_at) * 1000),
            wallclock_iso=_iso_now(),
        ))
```

**Default to NullTracer.** The constructor signature is:
```python
def __init__(self, router, sandbox, verifier, workspace, max_turns=MAX_TURNS, tracer=None):
    self.tracer = tracer if tracer is not None else NullTracer()
```
This preserves backwards-compatibility — every existing test that constructs `MorphismEvaluator` without a `tracer` argument continues to pass.

**Parity:**
- **Implementation Scope:** `src/adc_harness/worker.py` (extends existing module — adds tracer wiring; no new file)
- **Tests:** `tests/tracing/test_worker_instrumentation.py::*`

### [Algorithm: RuntimeInstrumentation] <adc-harness-tracing-algo-02>
Wires `Tracer` into `[Agent: HarnessRuntime] <adc-harness-runtime-agent-02>`'s top-level loop. The runtime accepts an optional `tracer: Tracer` constructor argument (defaulting to `NullTracer()`); emits `RollbackPerformed` after `WorkspaceManager.rollback`.

**Pseudocode:**
```python
def __init__(self, worker, workspace, verifier, tracer=None):
    self.worker = worker
    self.workspace = workspace
    self.verifier = verifier
    self.tracer = tracer if tracer is not None else NullTracer()

def run(self, contract):
    for block in contract.sequence:
        snapshot_sha = self.workspace.snapshot()
        result = self.worker.evaluate_morphism(block, contract)
        match result:
            case ProofSuccess(...):
                # No rollback — no event.
                results.append(result)
            case TypeMismatch(step_id=sid):
                pre_rollback_sha = self.workspace.snapshot()  # current dirty HEAD
                self.workspace.rollback(snapshot_sha)
                self.tracer.emit(RollbackPerformed(
                    block_id=sid,
                    from_sha=pre_rollback_sha,
                    to_sha=snapshot_sha,
                    wallclock_iso=_iso_now(),
                ))
                results.append(result)
                return RuntimeReport(...)
            case Escalation(step_id=sid):
                pre_rollback_sha = self.workspace.snapshot()
                self.workspace.rollback(snapshot_sha)
                self.tracer.emit(RollbackPerformed(
                    block_id=sid,
                    from_sha=pre_rollback_sha,
                    to_sha=snapshot_sha,
                    wallclock_iso=_iso_now(),
                ))
                results.append(result)
                return RuntimeReport(...)
```

**Default to NullTracer.** Same backwards-compat strategy as `MorphismEvaluator`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/runtime.py` (extends existing module — adds tracer wiring; no new file)
- **Tests:** `tests/tracing/test_runtime_instrumentation.py::*`

### [Algorithm: TokenAccounting] <adc-harness-tracing-algo-03>
Extends the worker's `LLMResponse` dataclass with an optional `usage: LLMUsage | None` field (defaulting to `None`) and emits the `LLMUsage` event after each successful generate. Cost is computed at emission time via `ModelCostRate` lookup, locking in the rate active when the call was made (not at summary time, when rate tables may have changed).

**LLMResponse extension:**
```python
@dataclass(frozen=True, slots=True)
class LLMResponse:
    tool_calls: tuple[ToolCall, ...] = ()
    summary: str = ""
    usage: LLMUsage | None = None  # NEW — defaults to None for backwards-compat
```

**Cost computation (in `LLMUsage` constructor or factory):**
```python
def compute_cost_usd(model_id, input_tokens, output_tokens, cache_read, cache_write,
                    rate_table=DEFAULT_RATE_TABLE):
    rate = rate_table.get(model_id, _CONSERVATIVE_DEFAULT_RATE)
    return (
        input_tokens * rate.input_per_mtok / 1_000_000
        + output_tokens * rate.output_per_mtok / 1_000_000
        + cache_read * rate.cache_read_per_mtok / 1_000_000
        + cache_write * rate.cache_write_per_mtok / 1_000_000
    )
```

**Worker emission:**
```python
response = client.generate(context, tools=...)
if response.usage is not None:
    self.tracer.emit(response.usage)
```

**Per-step `max_tokens` override (Phase 8.5.1):**
The worker forwards `block.max_tokens or None` to `client.generate(..., max_tokens=...)`. The default (16000 for `AnthropicClient`) is a CEILING, not a target — pricing is per emitted token. The override is a per-step lever for known-large turns (multi-file code-gen) that would otherwise truncate mid-tool-call. Clients that don't accept the kwarg degrade via a `TypeError` fallback in the worker (legacy/scripted test fakes keep working unchanged).

```python
step_max_tokens = block.max_tokens if block.max_tokens > 0 else None
try:
    response = client.generate(context, tools=[], max_tokens=step_max_tokens)
except TypeError:
    response = client.generate(context, tools=[])  # legacy client w/o kwarg
```

The LLM client adapter is responsible for populating `response.usage`. For Anthropic SDK, the adapter calls `LLMUsage.from_anthropic_response(response, model_id, rate_table)`. For test fakes (`_ScriptedClient`), `usage` is set explicitly when relevant.

**Parity:**
- **Implementation Scope:** `src/adc_harness/worker.py` (extends `LLMResponse`), `src/adc_harness/tracing/llm_usage.py` (cost helper)
- **Tests:** `tests/tracing/test_token_accounting.py::*`

---

### [TestScenario: End-to-End Trace From Contract Run] <adc-harness-tracing-test-01>
Runs a fake contract through `HarnessRuntime` with a real `Tracer` writing to `tmp_path`, replays the JSONL into a `RunTimeline`, summarizes into a `TraceSummary`, and asserts plausibility of the totals.

**Setup:**
- A `tmp_path`-rooted git repo seeded with one commit.
- A `Tracer(tmp_path / ".adc/trace", run_id="e2e-1")`.
- A fake `LLMClient` that returns one `LLMResponse` per turn with a non-`None` `usage` field carrying token counts.
- A 2-step contract; first step succeeds in turn 1, second step succeeds in turn 1.

**Acceptance Command:**
```
pytest tests/tracing/test_integration.py::test_end_to_end_trace_from_contract_run
```

**Pass Criteria:**
- `.adc/trace/run-e2e-1.jsonl` exists after `runtime.run` completes.
- `replay(...)` returns a `RunTimeline` with `len(timeline.events) > 0`.
- The events include at least: 2 `BlockStarted`, 2 `BlockEnded`, 2 `TurnStarted`, 2 `TurnEnded`, 2 `LLMUsage`.
- `summarize(timeline)` produces a `TraceSummary` with: `block_count == 2`, `turn_count == 2`, `total_input_tokens > 0`, `total_output_tokens > 0`, `total_cost_usd > 0`, `total_duration_ms > 0`, `outcome == "success"`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/tracing/`, `src/adc_harness/worker.py`, `src/adc_harness/runtime.py`
- **Tests:** `tests/tracing/test_integration.py::test_end_to_end_trace_from_contract_run`

### [TestScenario: Tracer Failure Does Not Fail Run] <adc-harness-tracing-test-02>
Validates `[Constraint: Trace is Additive Observability] <adc-harness-tracing-cons-01>`. The trace directory is made read-only; `Tracer.emit` fails on every write; the harness still completes successfully on its Coproduct dispatch.

**Setup:**
- A `tmp_path`-rooted git repo.
- A read-only `trace_dir` (created with `0o555` permissions before instantiating `Tracer`, OR a `Tracer` whose internal file handle has been closed prematurely to force `OSError` on subsequent writes).
- A simple 1-step contract that succeeds.

**Acceptance Command:**
```
pytest tests/tracing/test_integration.py::test_tracer_failure_does_not_fail_run
```

**Pass Criteria:**
- After `runtime.run(contract)` returns, `report.status == "complete"`.
- `tracer.degraded` is `True` (the tracer recorded the failure).
- A warning was printed to stderr (captured via `capsys` or equivalent).
- No exception escaped `runtime.run`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/tracing/tracer.py`
- **Tests:** `tests/tracing/test_integration.py::test_tracer_failure_does_not_fail_run`

### [TestScenario: Bench-Compatible Summary] <adc-harness-tracing-test-03>
Validates that `TraceSummary.to_iterate_bench_row()` produces a dict whose keys match what iterate-bench's `IterationResult.to_dict()` consumes. Defensively reads `/Volumes/X10/owl/adc/iterate-bench/swe_bench_adc/models.py` and asserts against the actual field names — fails loud if iterate-bench's schema has drifted.

**Setup:**
- A synthetic `RunTimeline` with hand-crafted events covering all 9 variants (one of each, plus extras for token aggregation).
- The test imports iterate-bench's `models.py` (or reads it as text and pattern-matches the field set) at the top of the module.

**Acceptance Command:**
```
pytest tests/tracing/test_summary.py::test_to_iterate_bench_row_shape
```

**Pass Criteria:**
- `summary.to_iterate_bench_row()` returns a dict.
- The returned dict contains the keys `task_id`, `execution`, `metrics`, `models_used`.
- `metrics` is a nested dict containing `tokens` (with `input`, `output`, `cache_read`, `cache_write`), `cost_usd`, and `adc_compliance` (with `implements_markers`).
- If iterate-bench is importable and its `IterationResult` is constructable from the row (via a permissive adapter), the construction succeeds; if not importable (sibling repo not on path), the test still asserts the local schema and does not skip silently.

**Parity:**
- **Implementation Scope:** `src/adc_harness/tracing/summary.py`
- **Tests:** `tests/tracing/test_summary.py::test_to_iterate_bench_row_shape`

### [TestScenario: NullTracer Drops Events] <adc-harness-tracing-test-04>
Validates that passing `NullTracer()` (or omitting the `tracer` argument entirely, since the default is `NullTracer()`) creates no `.adc/trace/` files and emits no errors.

**Setup:**
- A `tmp_path`-rooted git repo.
- A 2-step contract; both steps succeed.
- The runtime is constructed with `tracer=NullTracer()` (or with `tracer` omitted).

**Acceptance Command:**
```
pytest tests/tracing/test_integration.py::test_null_tracer_drops_events
```

**Pass Criteria:**
- After `runtime.run` returns, `(tmp_path / ".adc" / "trace").exists()` is `False`.
- `report.status == "complete"`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/tracing/tracer.py::NullTracer`
- **Tests:** `tests/tracing/test_integration.py::test_null_tracer_drops_events`

### [TestScenario: Match Exhaustiveness on TraceEvent] <adc-harness-tracing-test-05>
Validates that any `match` over `TraceEvent` covers all 9 variants. Uses `[Tool: MatchExhaustivenessChecker] <adc-harness-runtime-tool-03>` with the `variant_registry` extended for `TraceEvent`. The default registry in `src/adc_harness/_test_utils/match_check.py` MUST be updated to include `TraceEvent`.

**Setup:**
- The checker runs against `src/adc_harness/tracing/summary.py` (the only module that exhaustively matches over `TraceEvent` in v1).
- A negative-case fixture (a synthetic file with a deliberately incomplete match) yields a non-empty violation list.

**Acceptance Command:**
```
pytest tests/tracing/test_static.py::test_match_exhaustiveness_on_trace_event
```

**Pass Criteria:**
- `check_match_exhaustiveness(<summary_path>, sum_type="TraceEvent")` returns `[]`.
- The negative-case fixture yields at least one `ExhaustivenessViolation` whose `missing_variants` includes a known `TraceEvent` variant.
- The default registry contains the 9-variant tuple for `TraceEvent`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/_test_utils/match_check.py` (extended `DEFAULT_VARIANT_REGISTRY`), `src/adc_harness/tracing/summary.py`
- **Tests:** `tests/tracing/test_static.py::test_match_exhaustiveness_on_trace_event`

---

### [Reference: Cross-Contract Anchors] <adc-harness-tracing-ref-01>
This contract depends on the following blocks defined in sibling contracts. Implementations MUST NOT duplicate the referenced types; they MUST import them.

- `[Constraint: No Event Hooks] <adc-harness-core-constraint-01>` — bound at `[Constraint: Synchronous Tracing Only] <adc-harness-tracing-cons-02>`.
- `[Constraint: Algebraic Data Types] <adc-harness-core-constraint-02>` — bound across every variant of `[DataModel: TraceEvent] <adc-harness-tracing-dm-01>` and across `LLMUsage` / `ModelCostRate` / `TraceSummary`.
- `[Constraint: Coproducts Only] <adc-harness-core-constraint-03>` — bound at `[DataModel: TraceEvent] <adc-harness-tracing-dm-01>`.
- `[Constraint: Linear Workspace] <adc-harness-core-constraint-04>` — bound at `[Constraint: Trace Linear with Workspace] <adc-harness-tracing-cons-03>`.
- `[Constraint: Paranoid I/O] <adc-harness-core-constraint-05>` — bound at `[Constraint: Bottom-Truncated Event Payloads] <adc-harness-tracing-cons-04>`.
- `[Tool: SandboxedEnvironment] <adc-harness-core-tool-02>` — the I/O envelope the marker-count ripgrep routes through.
- `[Tool: WorkspaceManager] <adc-harness-core-tool-03>` — the State Monad whose rollback wipes `.adc/trace/`.
- `[Algorithm: Bottom-Truncation] <adc-harness-core-algo-03>` — used to truncate free-text event payloads.
- `[Algorithm: Rollback Semantics] <adc-harness-core-algo-02>` — the operation that wipes the trace per `[Constraint: Trace Linear with Workspace] <adc-harness-tracing-cons-03>`.
- `[DataModel: ComputationResult] <adc-harness-core-datamodel-06>` — the algebraic-data-type discipline `TraceEvent` mirrors; `outcome_kind` on `BlockEnded` mirrors its variant names.
- `[Agent: MorphismEvaluator] <adc-harness-runtime-agent-01>` — the primary call-site for turn-level events; extended with optional `tracer` argument per `[Algorithm: TurnTimingInstrumentation] <adc-harness-tracing-algo-01>`.
- `[Agent: HarnessRuntime] <adc-harness-runtime-agent-02>` — the call-site for `RollbackPerformed`; extended with optional `tracer` argument per `[Algorithm: RuntimeInstrumentation] <adc-harness-tracing-algo-02>`.
- `[Tool: MatchExhaustivenessChecker] <adc-harness-runtime-tool-03>` — the static enforcement of match-exhaustiveness on `TraceEvent`.
- `[Tool: LibraryVerifier] <adc-library-loader-tool-01>` — the future home of `adc_implements_marker_count` computation; deferred to contract 003 / Phase 9.
- `[Constraint: Index is Additive Context] <adc-harness-blockindex-cons-01>` — the precedent for the additive-observability pattern this contract implements.
