---
contract_id: "adc-harness-block-index-006"
title: "ADC Typed Harness — Queryable Block Index for Task-Minified Worker Context"
author: "OwlDuet-Labs"
status: "proposed"
version: 1.0
created_date: "2026-04-25"
last_updated: "2026-04-25"
---

### [Rationale: Task-Minified Worker Context via Design-Block Index] <adc-harness-blockindex-rat-01>
The harness's efficiency thesis vs PR #8's `sequential_workflow.py` rests on a single observation: the cost of an LLM turn scales with the size of the context the worker has to chew. PR #8 won that argument the hard way — commit ADC-041 added contract-driven file discovery via Parity-section globs, and ULL integration (`adc-library-loader-003.md`) demonstrated a 96% auditor-token reduction by replacing "read 5000 lines of source" with "scan markers + verify interface." The lesson is general: **workers should be handed slices of context that match the morphism they are evaluating, not whole files.**

`[Agent: MorphismEvaluator] <adc-harness-runtime-agent-01>` (contract 002) is the consumer of this discipline at the block level. Each invocation of `evaluate_morphism(block, contract)` is a single morphism — it touches a small, statically-known subset of the codebase: the block's own contract excerpt, the source files named in its Parity section, the test files named in its Parity section, and (transitively) the few neighboring blocks that share Parity files with it. Today the worker has no direct access to that subset; it must use `read_file` and `grep` to reconstruct it from scratch every turn. This contract eliminates that waste by exposing a queryable index over the structure the codebase already encodes.

The structure is already there. Every design block has a stable `<ID>`. Every implementation has an `ADC-IMPLEMENTS: <ID>` marker (per `adc-schema.md`). Every block's Parity section names its source and test files. That is a tripartite graph — contracts ↔ source ↔ tests, joined by IDs and globs — and this contract makes it queryable by the worker.

**Parallel-pattern precedent.** `[Tool: LibraryVerifier] <adc-library-loader-tool-01>` (contract 003, deferred) is the same pattern at library scope: a structured query replaces a broad read. ULL operates across languages; the block index operates within a single contract. The block index lands first (Phase 7.7) because every worker invocation in Phases 6–7 benefits from task-minified context, regardless of whether ULL is yet wired in. ULL is cross-language scaffolding; the block index is a foundational efficiency layer for the harness itself.

**Honoring the global rules from `adc-harness-core-001.md`.** The five global_rules cited in `[Implementation: Harness Core Architecture] <adc-harness-core-impl-01>` bind this contract:

- **NO EVENT HOOKS** (`<adc-harness-core-constraint-01>`) — the index is rebuilt synchronously on explicit calls. No filesystem watchers, no inotify, no background threads. See `[Constraint: Synchronous Rebuild Only] <adc-harness-blockindex-cons-02>`.
- **ALGEBRAIC DATA TYPES** (`<adc-harness-core-constraint-02>`) — every index data structure is a `@dataclass(frozen=True, slots=True)` Sum or Product type.
- **COPRODUCTS ONLY** (`<adc-harness-core-constraint-03>`) — `lookup_block` returns `IndexLookupResult = IndexHit | IndexMiss | IndexStale`, mirroring the discipline of `[DataModel: ComputationResult] <adc-harness-core-datamodel-06>`. Match-exhaustiveness on the worker side is enforced via `[Tool: MatchExhaustivenessChecker] <adc-harness-runtime-tool-03>`.
- **LINEAR WORKSPACE** (`<adc-harness-core-constraint-04>`) — index files live under `.adc/index/` inside the workspace; rollback wipes them along with code. See `[Constraint: Index Linear with Workspace] <adc-harness-blockindex-cons-03>`.
- **PARANOID I/O** (`<adc-harness-core-constraint-05>`) — slice payloads are bottom-truncated to a 2000-char budget by `[Algorithm: Bottom-Anchored Slice Truncation] <adc-harness-blockindex-algo-04>`, and any subprocess scan (ripgrep) routes through `[Tool: SandboxedEnvironment] <adc-harness-core-tool-02>`.

**Tradeoff acknowledged.** A queryable index introduces RAG miss risk: a worker that trusts the index too much may miss code outside the indexed slice. The mitigation is encoded in `[Constraint: Index is Additive Context] <adc-harness-blockindex-cons-01>` — `lookup_block` is purely additive, never gating. Workers retain `read_file` and `grep` as escape hatches at all times. The index reduces token cost; it does not enforce access boundaries. The Parity-neighbor expansion in `lookup_block` (default depth=1) further lowers the miss probability by surfacing related blocks the worker would otherwise have to discover by hand.

**Distinction from `[Tool: list_adc_contracts] <adc-harness-dispatcher-tool-02>`.** Discovery and slice-retrieval are different tiers. The dispatcher uses `list_adc_contracts` to pick a contract for a routine-mode handoff; that surface is contract-grained and lives at the dispatcher tier. The block index is block-grained and lives at the worker tier — exposed to `MorphismEvaluator` as one of its `low_level_tools`. The two tools share a discovery flavor but solve different problems and never conflict.

---

### [Implementation: Block Index Architecture] <adc-harness-blockindex-impl-01>
The block index is a Python package at `src/adc_harness/block_index/`, organized as six pure modules with no daemons and no implicit global state. The index store is a flat JSONL file at `.adc/index/blocks.jsonl` plus a small JSON metadata file at `.adc/index/meta.json` (recording the workspace SHA at build time). The directory `.adc/index/` is gitignored and treated as part of the linear workspace per `[Tool: WorkspaceManager] <adc-harness-core-tool-03>` discipline. All ripgrep invocations route through `[Tool: SandboxedEnvironment] <adc-harness-core-tool-02>` so timeouts and stdin-killing apply.

**Parity:**
- **Implementation Scope:** `src/adc_harness/block_index/`
  - `src/adc_harness/block_index/models.py` — frozen-dataclass ADTs (BlockRecord, MarkerLocation, BlockSlice, SourceExcerpt, IndexLookupResult, IndexBuildReport, ParseError)
  - `src/adc_harness/block_index/parser.py` — block heading + Parity section parser
  - `src/adc_harness/block_index/build.py` — `rebuild_block_index` entry point
  - `src/adc_harness/block_index/lookup.py` — `lookup_block` query path
  - `src/adc_harness/block_index/staleness.py` — workspace-SHA staleness check
  - `src/adc_harness/block_index/neighbors.py` — Parity-neighbor expansion
  - `src/adc_harness/block_index/truncate.py` — bottom-anchored slice truncation
- **Tests:**
  - `tests/block_index/test_models.py`
  - `tests/block_index/test_parser.py`
  - `tests/block_index/test_build.py`
  - `tests/block_index/test_lookup.py`
  - `tests/block_index/test_staleness.py`
  - `tests/block_index/test_neighbors.py`
  - `tests/block_index/test_truncate.py`
  - `tests/block_index/test_integration.py`
  - `tests/block_index/test_static.py`

---

### [Constraint: Index is Additive Context] <adc-harness-blockindex-cons-01>
`[Tool: lookup_block] <adc-harness-blockindex-tool-01>` returns slices to **augment** worker context, never to replace `read_file` or `grep`. Workers always retain those escape hatches at full strength. The index reduces token cost on the common case (the worker is asking for the slice that maps to the block it is evaluating); it does not gate access to any path outside that slice.

**Why this matters.** A queryable index is a shortcut, and shortcuts that pretend to be authoritative create silent failure modes. If `lookup_block` returns `IndexMiss` or `IndexStale`, the worker can and MUST fall back to direct file reads. If `lookup_block` returns `IndexHit` but the block has been edited under a still-valid SHA (e.g., uncommitted changes), the worker can and MUST refresh by reading the file directly. The index is a hint, not a contract.

**Enforcement.**
- The worker tool dispatch in `src/adc_harness/worker.py` (per `[Agent: MorphismEvaluator] <adc-harness-runtime-agent-01>`) MUST register `lookup_block` alongside `read_file` and `grep`-equivalent tools, never as a replacement.
- Tests under `tests/block_index/test_lookup.py` MUST include a "fallback after IndexMiss" scenario asserting that the worker still has `read_file` available and uses it.

**Parity:**
- **Implementation Scope:** `src/adc_harness/worker.py` (tool registration), `src/adc_harness/block_index/lookup.py`
- **Tests:** `tests/block_index/test_lookup.py::test_index_miss_does_not_remove_read_file_tool`

### [Constraint: Synchronous Rebuild Only] <adc-harness-blockindex-cons-02>
The index MUST be rebuilt only by explicit caller-driven triggers. No filesystem watchers, no inotify hooks, no background threads, no scheduled rebuilds. This re-affirms `[Constraint: No Event Hooks] <adc-harness-core-constraint-01>` at the block-index layer.

**Permitted explicit triggers (the complete enumeration):**
1. **Manual CLI invocation** — `python -m adc_harness.block_index rebuild` (a thin shim over `[Tool: rebuild_block_index] <adc-harness-blockindex-tool-02>`).
2. **Post-snapshot rebuild** — `[Tool: WorkspaceManager] <adc-harness-core-tool-03>`'s `commit` operation (the only legitimate workspace mutator after `ProofSuccess`) MAY call `rebuild_block_index` synchronously after the commit returns. This is a forward call from the manager into the index, not a reverse hook from filesystem to index.
3. **Pre-evaluation staleness check** — `[Agent: HarnessRuntime] <adc-harness-runtime-agent-02>` MAY call `[Algorithm: Staleness Check] <adc-harness-blockindex-algo-03>` before each iteration of `for block in contract.sequence`. If stale, the runtime MAY call `rebuild_block_index` before dispatching to the worker. The check itself is read-only and does NOT trigger rebuild on its own.

Any other rebuild trigger (a watcher, a subscriber, a debouncer) is forbidden.

**Parity:**
- **Implementation Scope:** `src/adc_harness/block_index/build.py`, `src/adc_harness/runtime.py` (pre-evaluation hook-up)
- **Tests:** `tests/block_index/test_build.py::test_no_filesystem_watcher_modules_imported`

### [Constraint: Index Linear with Workspace] <adc-harness-blockindex-cons-03>
`.adc/index/` is part of the linear-type workspace governed by `[Constraint: Linear Workspace] <adc-harness-core-constraint-04>` and `[Tool: WorkspaceManager] <adc-harness-core-tool-03>`. A failed evaluation that triggers `WorkspaceManager.rollback(sha)` MUST leave the index either (a) wiped entirely (so the next caller sees `IndexStale` and rebuilds) or (b) restored to the state that matches `sha` (if the index was committed at that SHA). Half-applied indexes — a `meta.json` that no longer matches any committed SHA, a `blocks.jsonl` mid-write — are forbidden.

**Implementation guidance.**
- `.adc/index/` MUST be added to `.gitignore`. The index is regenerable; committing it would defeat the linear-type discipline by making it part of the immutable history.
- Because the index is gitignored, `git clean -fd` (the second step of `[Algorithm: Rollback Semantics] <adc-harness-core-algo-02>`) erases it. This is the desired behavior: rollback wipes both code and index in one atomic operation.
- The runtime's pre-evaluation staleness check (per `[Constraint: Synchronous Rebuild Only] <adc-harness-blockindex-cons-02>`) handles the regenerate-after-rollback case with no explicit hook.

**Parity:**
- **Implementation Scope:** `.gitignore` (entry for `.adc/index/`), `src/adc_harness/state.py` (no extra logic; `git clean -fd` already covers it)
- **Tests:** `tests/block_index/test_integration.py::test_rollback_wipes_index`

---

### [DataModel: BlockRecord] <adc-harness-blockindex-dm-01>
One row per indexed design block. The atom of the index store; each line of `.adc/index/blocks.jsonl` deserializes to one `BlockRecord`.

- `block_id: str` — Stable block identifier (e.g., `"adc-harness-runtime-tool-03"`); defaults to `""`
- `block_type: str` — Block type from the heading (e.g., `"Tool"`, `"Agent"`, `"DataModel"`, `"Algorithm"`, `"Constraint"`, `"Rationale"`, `"TestScenario"`); defaults to `""`
- `block_name: str` — Human-readable name from the heading; defaults to `""`
- `contract_path: pathlib.Path` — Absolute path to the contract file containing the block
- `contract_lineno_start: int` — 1-based line number of the `### [Type: Name] <ID>` heading; defaults to `0`
- `contract_lineno_end: int` — 1-based line number of the last line belonging to the block (the line before the next `### ` heading or EOF); defaults to `0`
- `parity_sources: tuple[pathlib.Path, ...]` — Absolute paths from `**Implementation Scope:**` and `**File:**` entries in the block's Parity section; defaults to `()`
- `parity_tests: tuple[pathlib.Path, ...]` — Absolute paths from `**Tests:**` entries in the block's Parity section; defaults to `()`
- `parity_neighbors: tuple[str, ...]` — Block IDs reachable through shared Parity files (computed at index-build time); defaults to `()`
- `implements_markers: tuple[MarkerLocation, ...]` — Locations of `ADC-IMPLEMENTS: <block_id>` in source files; defaults to `()`
- `test_references: tuple[MarkerLocation, ...]` — Locations of the block ID as a literal string in test files (comments, assertion messages); defaults to `()`

**Functional Design Note:** Frozen dataclass with `slots=True`. All collection fields are `tuple[...]` (not `list`) for immutability. Empty tuples are the identity values for unindexed/un-marked blocks; `Optional` is forbidden per `[Constraint: Algebraic Data Types] <adc-harness-core-constraint-02>`. JSONL serialization converts tuples to JSON arrays; `pathlib.Path` is serialized as its string form.

**Parity:**
- **Implementation Scope:** `src/adc_harness/block_index/models.py::BlockRecord`
- **Tests:**
  - `tests/block_index/test_models.py::test_block_record_is_frozen`
  - `tests/block_index/test_models.py::test_block_record_jsonl_roundtrip`
  - `tests/block_index/test_models.py::test_block_record_defaults`

### [DataModel: MarkerLocation] <adc-harness-blockindex-dm-02>
A single location in source where an `ADC-IMPLEMENTS: <id>` marker (or a test reference to the block ID) was found. Carries enough context for a worker to preview the marker without re-reading the file.

- `path: pathlib.Path` — Absolute path to the file containing the marker
- `lineno: int` — 1-based line number of the marker; defaults to `0`
- `context_line: str` — The literal line containing the marker, suitable for a one-line preview; defaults to `""`

**Functional Design Note:** Frozen dataclass with `slots=True`. The `context_line` is captured at index-build time so that lookups need not re-read the file just to render a preview.

**Parity:**
- **Implementation Scope:** `src/adc_harness/block_index/models.py::MarkerLocation`
- **Tests:** `tests/block_index/test_models.py::test_marker_location_is_frozen`

### [DataModel: SourceExcerpt] <adc-harness-blockindex-dm-03>
A windowed slice of a source or test file, anchored on a marker location.

- `path: pathlib.Path` — Absolute path to the source/test file
- `lineno_start: int` — 1-based line number of the first line in the excerpt; defaults to `0`
- `lineno_end: int` — 1-based line number of the last line in the excerpt; defaults to `0`
- `text: str` — Excerpt content (the lines `[lineno_start..lineno_end]` of the file at index-build time); defaults to `""`

**Functional Design Note:** Frozen dataclass with `slots=True`. `text` is materialized at lookup time (not stored in `BlockRecord`), so the JSONL store stays small and fresh-by-construction. If the underlying file has changed since index build, `lookup_block` returns `IndexStale` per `[Algorithm: Staleness Check] <adc-harness-blockindex-algo-03>`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/block_index/models.py::SourceExcerpt`
- **Tests:** `tests/block_index/test_models.py::test_source_excerpt_is_frozen`

### [DataModel: BlockSlice] <adc-harness-blockindex-dm-04>
The payload returned by `[Tool: lookup_block] <adc-harness-blockindex-tool-01>` on `IndexHit`. Bundles the block's contract excerpt with windowed slices of every Parity-referenced source/test file and (recursively, depth-bounded) its Parity-neighbor blocks.

- `block: BlockRecord` — The matched block record
- `contract_excerpt: str` — The block's full text from `contract_path` between `contract_lineno_start` and `contract_lineno_end`; defaults to `""`
- `source_excerpts: tuple[SourceExcerpt, ...]` — One `SourceExcerpt` per `ADC-IMPLEMENTS` marker in `block.implements_markers`, with an N-line window (default N=20) centered on the marker line; defaults to `()`
- `test_excerpts: tuple[SourceExcerpt, ...]` — One `SourceExcerpt` per entry in `block.test_references`, same window rule; defaults to `()`
- `neighbors: tuple["BlockSlice", ...]` — Parity-linked neighbor slices (depth-bounded); defaults to `()`

**Methods:**
- `total_chars() -> int` — Sum of `len(contract_excerpt)` plus `len(text)` across all source/test excerpts plus the recursive `total_chars()` of every neighbor.
- `truncate_bottom(max_chars: int = 2000) -> "BlockSlice"` — Returns a new `BlockSlice` whose `total_chars()` is at most `max_chars`. The truncation order is: (1) drop tail neighbors, (2) drop tail test excerpts, (3) drop tail source excerpts, (4) within the last remaining excerpt, truncate text from the bottom. The `block.contract_excerpt` is preserved unconditionally — it is the smallest and most important piece. See `[Algorithm: Bottom-Anchored Slice Truncation] <adc-harness-blockindex-algo-04>`. This honors `[Constraint: Paranoid I/O] <adc-harness-core-constraint-05>`.

**Functional Design Note:** Frozen dataclass with `slots=True`. The `neighbors` field is a recursive `tuple["BlockSlice", ...]`; default depth=1 means each `BlockSlice` carries one level of neighbor expansion (and those neighbors carry no further neighbors — `neighbors=()` at depth bound).

**Parity:**
- **Implementation Scope:** `src/adc_harness/block_index/models.py::BlockSlice`
- **Tests:**
  - `tests/block_index/test_models.py::test_block_slice_total_chars`
  - `tests/block_index/test_models.py::test_block_slice_is_frozen`
  - `tests/block_index/test_truncate.py::test_truncate_preserves_contract_excerpt`

### [DataModel: IndexLookupResult] <adc-harness-blockindex-dm-05>
The Coproduct (Sum type) bounding every `lookup_block` return. Mirrors the discipline of `[DataModel: ComputationResult] <adc-harness-core-datamodel-06>`.

```python
IndexLookupResult = Union[IndexHit, IndexMiss, IndexStale]
```

**Variant: `IndexHit`**
- `slice: BlockSlice` — The materialized slice payload

**Variant: `IndexMiss`**
- `block_id: str` — The block ID that was queried; defaults to `""`
- `suggestions: tuple[str, ...]` — Up to 5 known block IDs sharing a substring with `block_id`, ranked by descending substring overlap; defaults to `()`

**Variant: `IndexStale`**
- `workspace_sha: str` — The current workspace `HEAD` SHA (from `[Algorithm: Snapshot Semantics] <adc-harness-core-algo-01>`); defaults to `""`
- `index_sha: str` — The `built_at_sha` recorded in `.adc/index/meta.json`; defaults to `""`

**Match-exhaustiveness.** Consumers MUST dispatch via `match/case` and MUST cover all three variants. A `case _:` fallthrough that does not raise is forbidden, mirroring `[Constraint: Coproducts Only] <adc-harness-core-constraint-03>`. The discipline is enforced statically by `[Tool: MatchExhaustivenessChecker] <adc-harness-runtime-tool-03>` — see `[TestScenario: Match Exhaustiveness on IndexLookupResult] <adc-harness-blockindex-test-07>`. The checker's `variant_registry` constructor argument MUST be extended with `{"IndexLookupResult": ("IndexHit", "IndexMiss", "IndexStale")}` so static checks succeed.

**Functional Design Note:** All three variants are `@dataclass(frozen=True, slots=True)`. Defaults eliminate Optional. `IndexLookupResult` is a `Union` alias, not a base class — Python 3.10+ structural pattern matching dispatches on type identity.

**Parity:**
- **Implementation Scope:** `src/adc_harness/block_index/models.py::IndexHit`, `src/adc_harness/block_index/models.py::IndexMiss`, `src/adc_harness/block_index/models.py::IndexStale`, `src/adc_harness/block_index/models.py::IndexLookupResult`
- **Tests:**
  - `tests/block_index/test_models.py::test_all_variants_are_frozen_dataclasses`
  - `tests/block_index/test_models.py::test_index_lookup_result_union_membership`
  - `tests/block_index/test_static.py::test_match_exhaustiveness_on_index_lookup_result`

### [DataModel: IndexBuildReport] <adc-harness-blockindex-dm-06>
The result of `[Tool: rebuild_block_index] <adc-harness-blockindex-tool-02>`. Returned to the explicit caller; never persisted.

- `built_at_sha: str` — The workspace `HEAD` SHA at build time (also written into `.adc/index/meta.json`); defaults to `""`
- `block_count: int` — Total number of `BlockRecord` rows written to `blocks.jsonl`; defaults to `0`
- `marker_count: int` — Total number of `ADC-IMPLEMENTS` markers discovered across all source files; defaults to `0`
- `parse_errors: tuple[ParseError, ...]` — Non-fatal parse errors encountered (malformed Parity blocks, unparseable headings, etc.); defaults to `()`
- `duration_ms: int` — Wall-clock build duration in milliseconds, for telemetry; defaults to `0`

**Functional Design Note:** Frozen dataclass with `slots=True`. Parse errors are non-fatal by design: a malformed Parity section in one block does not prevent the rest of the index from building. Callers that want strict semantics MAY assert `len(parse_errors) == 0` after calling `rebuild_block_index`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/block_index/models.py::IndexBuildReport`
- **Tests:** `tests/block_index/test_models.py::test_index_build_report_is_frozen`

### [DataModel: ParseError] <adc-harness-blockindex-dm-07>
A single non-fatal parse error encountered during index build.

- `path: pathlib.Path` — Absolute path to the file where the error occurred
- `lineno: int` — 1-based line number of the offending line; defaults to `0`
- `message: str` — Human-readable description of the error; defaults to `""`

**Parity:**
- **Implementation Scope:** `src/adc_harness/block_index/models.py::ParseError`
- **Tests:** `tests/block_index/test_models.py::test_parse_error_is_frozen`

---

### [Tool: lookup_block] <adc-harness-blockindex-tool-01>
The worker-facing query tool. Exposed to `[Agent: MorphismEvaluator] <adc-harness-runtime-agent-01>` via the worker tool dispatch as one of `block.low_level_tools`. Returns a Coproduct slice; never raises.

**Interface:**
```python
def lookup_block(
    block_id: str,
    neighbor_depth: int = 1,
    source_window: int = 20,
) -> IndexLookupResult
```

**Parameters:**
- `block_id: str` — The block ID to look up (e.g., `"adc-harness-runtime-tool-03"`).
- `neighbor_depth: int` — How many levels of Parity-linked neighbor blocks to expand into the returned `BlockSlice`. Default `1` (immediate neighbors only). `0` disables neighbor expansion. Bounded above by `MAX_NEIGHBOR_DEPTH = 2` — deeper expansion is rejected to keep slice budgets predictable.
- `source_window: int` — Number of lines of context around each `ADC-IMPLEMENTS` marker location to include in the corresponding `SourceExcerpt`. Default `20` (10 lines before, 10 after). Bounded above by `MAX_SOURCE_WINDOW = 100`.

**Behavior:**
1. Read `.adc/index/meta.json`. If absent, return `IndexStale(workspace_sha=<current HEAD>, index_sha="")`.
2. Run `[Algorithm: Staleness Check] <adc-harness-blockindex-algo-03>`. If stale, return `IndexStale(workspace_sha, index_sha)` immediately. **The lookup does NOT auto-rebuild.** That decision belongs to the caller (the runtime), not to the worker.
3. Stream `.adc/index/blocks.jsonl` and find the row whose `block_id` matches. If no match, return `IndexMiss(block_id, suggestions)` where `suggestions` is up to 5 known IDs sharing a substring with `block_id`, ranked by descending overlap (simple longest-common-substring metric).
4. Materialize the `BlockSlice`:
   a. Read `block.contract_path` and extract lines `[contract_lineno_start..contract_lineno_end]` into `contract_excerpt`.
   b. For each marker in `block.implements_markers`, read the file and extract a `source_window`-line window centered on the marker line into a `SourceExcerpt`.
   c. For each test reference in `block.test_references`, same window rule.
   d. If `neighbor_depth > 0`, recursively materialize a `BlockSlice` for each ID in `block.parity_neighbors`, passing `neighbor_depth - 1` and the same `source_window`. Cycles are broken by a visited-set keyed on `block_id`.
5. Apply `BlockSlice.truncate_bottom(max_chars=2000)` per `[Algorithm: Bottom-Anchored Slice Truncation] <adc-harness-blockindex-algo-04>`. This honors `[Constraint: Paranoid I/O] <adc-harness-core-constraint-05>`.
6. Return `IndexHit(slice=<materialized>)`.

**Determinism.** Same `(block_id, neighbor_depth, source_window)` against the same on-disk index → byte-identical `BlockSlice`. No caching across calls; no env-var-driven behavior.

**Worker integration.** `lookup_block` is registered as a `low_level_tool` for steps where the worker is evaluating a block whose Parity is non-empty. `[Constraint: Index is Additive Context] <adc-harness-blockindex-cons-01>` requires that `read_file` and `grep` remain registered alongside it, never replaced.

**Parity:**
- **Implementation Scope:** `src/adc_harness/block_index/lookup.py::lookup_block`
- **Tests:**
  - `tests/block_index/test_lookup.py::test_lookup_returns_index_hit_for_known_block`
  - `tests/block_index/test_lookup.py::test_lookup_returns_index_miss_with_suggestions`
  - `tests/block_index/test_lookup.py::test_lookup_returns_index_stale_when_meta_sha_diverges`
  - `tests/block_index/test_lookup.py::test_lookup_does_not_auto_rebuild`
  - `tests/block_index/test_lookup.py::test_lookup_neighbor_depth_zero_skips_expansion`
  - `tests/block_index/test_lookup.py::test_lookup_neighbor_depth_above_max_rejected`
  - `tests/block_index/test_lookup.py::test_lookup_truncates_to_2000_chars`
  - `tests/block_index/test_lookup.py::test_index_miss_does_not_remove_read_file_tool`

### [Tool: rebuild_block_index] <adc-harness-blockindex-tool-02>
The explicit-trigger rebuild. Walks `contracts/**/*.md`, parses block headings and Parity sections, scans referenced source/test files for `ADC-IMPLEMENTS` markers and ID references, computes Parity-neighbor edges, and writes `.adc/index/blocks.jsonl` + `.adc/index/meta.json`. Synchronous; honors `[Constraint: Synchronous Rebuild Only] <adc-harness-blockindex-cons-02>`.

**Interface:**
```python
def rebuild_block_index(workspace: pathlib.Path) -> IndexBuildReport
```

**Behavior:**
1. Collect all `*.md` files under `<workspace>/contracts/` (recursively).
2. For each file, run `[Algorithm: Block Discovery via Heading Regex] <adc-harness-blockindex-algo-01>` to extract `BlockRecord`s with empty `implements_markers` / `test_references` / `parity_neighbors`.
3. Aggregate the union of all `parity_sources` and `parity_tests` paths.
4. Run `[Algorithm: ADC-IMPLEMENTS Marker Scan] <adc-harness-blockindex-algo-02>` over that union to populate `implements_markers` and `test_references` on the appropriate `BlockRecord`s.
5. Run `[Algorithm: Neighbor Expansion] <adc-harness-blockindex-algo-05>` (build-time pass, depth=1) to populate `parity_neighbors` on every record.
6. Atomic write: serialize each `BlockRecord` as a single JSONL line into `.adc/index/blocks.jsonl.tmp`, then `os.replace` to `.adc/index/blocks.jsonl`. Write `.adc/index/meta.json` with `{"built_at_sha": <HEAD SHA>, "built_at_time": <ISO8601 UTC>, "block_count": N}`.
7. Return `IndexBuildReport(built_at_sha, block_count, marker_count, parse_errors, duration_ms)`.

**Atomicity.** The `os.replace` rename is the commit point. If the build crashes before that point, the on-disk index remains the previous valid state. Half-applied indexes are forbidden per `[Constraint: Index Linear with Workspace] <adc-harness-blockindex-cons-03>`.

**I/O routing.** Ripgrep invocations (used by the marker-scan algorithm) MUST route through `[Tool: SandboxedEnvironment] <adc-harness-core-tool-02>` so timeouts and stdin-killing apply. Direct `open()` reads of contract files are permitted (no subprocess), but their cumulative time MUST be bounded by a wall-clock budget enforced inside the rebuild function (default `BUILD_TIMEOUT_S = 60`).

**Parity:**
- **Implementation Scope:** `src/adc_harness/block_index/build.py::rebuild_block_index`
- **Tests:**
  - `tests/block_index/test_build.py::test_rebuild_writes_jsonl_and_meta`
  - `tests/block_index/test_build.py::test_rebuild_is_atomic_under_crash`
  - `tests/block_index/test_build.py::test_rebuild_records_built_at_sha`
  - `tests/block_index/test_build.py::test_rebuild_returns_block_count`
  - `tests/block_index/test_build.py::test_rebuild_routes_ripgrep_through_sandbox`
  - `tests/block_index/test_build.py::test_no_filesystem_watcher_modules_imported`

---

### [Algorithm: Block Discovery via Heading Regex] <adc-harness-blockindex-algo-01>
Parses an ADC contract markdown file into a list of `BlockRecord`s by walking line-by-line and matching the canonical block-heading format from `adc-schema.md`.

**Inputs:**
- `contract_path: pathlib.Path` — Absolute path to the contract `.md` file.

**Heading regex:**
```
^### \[(\w+):\s*([^\]]+)\]\s*<([^>]+)>
```
- Group 1: `block_type` (e.g., `Tool`, `Agent`, `DataModel`).
- Group 2: `block_name` (human-readable, may contain spaces, parentheses, dashes).
- Group 3: `block_id` (e.g., `adc-harness-runtime-tool-03`).

**Algorithm:**
```
def discover_blocks(contract_path: pathlib.Path) -> tuple[BlockRecord, ...]:
  lines = contract_path.read_text().splitlines()
  records = []
  current = None  # incomplete BlockRecord under construction
  for i, line in enumerate(lines, start=1):
    m = HEADING_REGEX.match(line)
    if m:
      if current is not None:
        current = current._replace_(contract_lineno_end=i - 1)
        records.append(current)
      current = BlockRecord(
        block_id=m.group(3), block_type=m.group(1), block_name=m.group(2).strip(),
        contract_path=contract_path, contract_lineno_start=i, contract_lineno_end=i,
      )
    elif line.startswith("### "):
      # Some other ### heading (e.g., a sub-section header). Close current block.
      if current is not None:
        current = current._replace_(contract_lineno_end=i - 1)
        records.append(current)
        current = None
  if current is not None:
    current = current._replace_(contract_lineno_end=len(lines))
    records.append(current)
  return tuple(_attach_parity(r, lines) for r in records)
```

**Parity-section parsing (`_attach_parity`):**
- Within each block's line range, scan forward for a line matching `^\s*\*\*Parity:\*\*` (case-insensitive).
- Under that header, scan list items. A line of the form `- **Implementation Scope:** \`<path>\`` contributes `<path>` to `parity_sources`. A line of the form `- **File:** \`<path>\`` also contributes to `parity_sources`. A `- **Tests:**` header followed by indented list items contributes each item's path to `parity_tests`.
- Paths are resolved relative to the workspace root (the parent of the `contracts/` directory).
- Globs (e.g., `src/adc_harness/library_loader/`) are stored verbatim — expansion happens at marker-scan time.

**Out-of-band blocks.** Blocks without a Parity section (typically `[Rationale: ...]`, `[Constraint: ...]` for rule re-affirmations) are recorded with `parity_sources=()` and `parity_tests=()`. They are still queryable via `lookup_block`; the returned `BlockSlice` simply has empty `source_excerpts` / `test_excerpts`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/block_index/parser.py::discover_blocks`, `src/adc_harness/block_index/parser.py::_attach_parity`
- **Tests:**
  - `tests/block_index/test_parser.py::test_discover_blocks_finds_all_headings`
  - `tests/block_index/test_parser.py::test_discover_blocks_records_lineno_bounds`
  - `tests/block_index/test_parser.py::test_attach_parity_extracts_implementation_scope`
  - `tests/block_index/test_parser.py::test_attach_parity_extracts_test_paths`
  - `tests/block_index/test_parser.py::test_blocks_without_parity_have_empty_paths`

### [Algorithm: ADC-IMPLEMENTS Marker Scan] <adc-harness-blockindex-algo-02>
Scans a set of source/test files for `ADC-IMPLEMENTS: <id>` markers and for free-text references to known block IDs in test files. Binds each finding back to the appropriate `BlockRecord`.

**Inputs:**
- `paths: tuple[pathlib.Path, ...]` — Paths (or glob patterns) to scan; aggregated from `BlockRecord.parity_sources` and `BlockRecord.parity_tests` across all blocks.
- `known_ids: frozenset[str]` — The set of all block IDs discovered by `[Algorithm: Block Discovery via Heading Regex] <adc-harness-blockindex-algo-01>`.

**Algorithm:**

1. **Marker pattern (canonical, in source files):**
   ```
   #\s*ADC-IMPLEMENTS:\s*<?([a-zA-Z0-9_-]+)>?
   ```
   - The leading `#` is optional comment leader (handles Python `# ADC-IMPLEMENTS:`, hash-comment-using languages, and bare-marker fallbacks).
   - The angle brackets `<...>` are accepted but optional — historic markers from PR #8 may lack them; canonical markers per `adc-schema.md` carry them. Both forms parse identically.
2. **Test-reference pattern (in test files only):**
   - For each `block_id` in `known_ids`, search test files for the literal string `<block_id>` or the bare `block_id` in a comment line. Implementation: a single ripgrep pass with a regex alternation over known IDs, capturing the matched ID.
3. **Invocation:** Both patterns are executed via a single ripgrep call routed through `[Tool: SandboxedEnvironment] <adc-harness-core-tool-02>`:
   ```
   rg -n -o '#\s*ADC-IMPLEMENTS:\s*<?([a-zA-Z0-9_-]+)>?' <expanded_paths>
   ```
   plus a second pass for test-reference matches against the known-IDs alternation.
4. **Binding:** For each match, look up `block_id` in a dict-by-ID; append a `MarkerLocation(path=<file>, lineno=<line>, context_line=<full line>)` to the appropriate field (`implements_markers` for source files, `test_references` for test files). Source/test classification is by whether the file path is under `tests/` (test) or anywhere else under `parity_sources` (source).

**Edge cases.**
- A marker referencing an unknown ID is recorded as a `ParseError` (the contract may have been deleted; the marker is dangling).
- A file that does not exist (Parity globs that haven't yet been created — common in pre-implementation contracts) is silently skipped, not a `ParseError`.
- Empty match output is the legitimate "no markers found" outcome.

**Parity:**
- **Implementation Scope:** `src/adc_harness/block_index/parser.py::scan_implements_markers`
- **Tests:**
  - `tests/block_index/test_parser.py::test_marker_scan_finds_canonical_form`
  - `tests/block_index/test_parser.py::test_marker_scan_finds_bare_id_form`
  - `tests/block_index/test_parser.py::test_marker_scan_records_dangling_marker_as_parse_error`
  - `tests/block_index/test_parser.py::test_marker_scan_skips_missing_files`
  - `tests/block_index/test_parser.py::test_marker_scan_routes_through_sandbox`

### [Algorithm: Staleness Check] <adc-harness-blockindex-algo-03>
Compares the SHA recorded in `.adc/index/meta.json::built_at_sha` to the current workspace `HEAD` SHA. Read-only; never triggers a rebuild on its own.

**Inputs:**
- `workspace: pathlib.Path` — Absolute path to the workspace root.

**Algorithm:**
```
def check_staleness(workspace: pathlib.Path) -> tuple[bool, str, str]:
  meta_path = workspace / ".adc" / "index" / "meta.json"
  if not meta_path.exists():
    head = sandbox.run(["git", "rev-parse", "HEAD"], cwd=workspace).output.strip()
    return (True, head, "")  # stale; no index built yet
  meta = json.loads(meta_path.read_text())
  index_sha = meta.get("built_at_sha", "")
  head = sandbox.run(["git", "rev-parse", "HEAD"], cwd=workspace).output.strip()
  return (head != index_sha, head, index_sha)
```

Returns `(is_stale: bool, workspace_sha: str, index_sha: str)`. The `is_stale` flag is `True` iff the index was built against a different SHA from the current `HEAD`.

**What this does NOT detect.** Uncommitted changes (`git status --porcelain` non-empty) do not flip `is_stale`. The check is SHA-based by design — uncommitted changes are the worker's responsibility to refresh via `read_file` per `[Constraint: Index is Additive Context] <adc-harness-blockindex-cons-01>`.

**Caller responsibility.** `[Tool: lookup_block] <adc-harness-blockindex-tool-01>` calls this and returns `IndexStale` on staleness. `[Agent: HarnessRuntime] <adc-harness-runtime-agent-02>` MAY call this before each iteration of `for block in contract.sequence` and rebuild proactively. The check itself is pure.

**Parity:**
- **Implementation Scope:** `src/adc_harness/block_index/staleness.py::check_staleness`
- **Tests:**
  - `tests/block_index/test_staleness.py::test_returns_stale_when_meta_absent`
  - `tests/block_index/test_staleness.py::test_returns_stale_when_sha_differs`
  - `tests/block_index/test_staleness.py::test_returns_fresh_when_sha_matches`
  - `tests/block_index/test_staleness.py::test_check_does_not_rebuild`

### [Algorithm: Bottom-Anchored Slice Truncation] <adc-harness-blockindex-algo-04>
Truncates a `BlockSlice` to a maximum total character budget, dropping content from the bottom (tail) so that the most important pieces — the contract excerpt and the earliest source markers — are preserved. Honors `[Constraint: Paranoid I/O] <adc-harness-core-constraint-05>` and mirrors `[Algorithm: Bottom-Truncation] <adc-harness-core-algo-03>` (which truncates from the bottom of *output* streams; this one truncates from the bottom of *slice payloads*, with the reverse priority — the contract excerpt is preserved over tail excerpts because the contract excerpt IS the type the worker is implementing).

**Inputs:**
- `slice: BlockSlice` — The slice to truncate.
- `max_chars: int = 2000` — The total-character budget.

**Truncation order (each step short-circuits if budget is met):**
1. Drop tail entries from `slice.neighbors` one at a time until budget is met.
2. Drop tail entries from `slice.test_excerpts` one at a time.
3. Drop tail entries from `slice.source_excerpts` one at a time.
4. Within the last remaining `SourceExcerpt` (if any), truncate `text` from the bottom (drop trailing lines), prepending `[…truncated N chars…]` if any text was dropped.
5. The `block.contract_excerpt` is preserved unconditionally. If the contract excerpt alone exceeds `max_chars`, the returned slice has empty `source_excerpts`, empty `test_excerpts`, empty `neighbors`, and the contract excerpt itself unchanged. The contract excerpt is the smallest semantic unit the worker can act on; truncating it would defeat the purpose.

**Algorithm:**
```
def truncate_bottom(slice: BlockSlice, max_chars: int = 2000) -> BlockSlice:
  if slice.total_chars() <= max_chars:
    return slice
  s = slice
  while s.neighbors and s.total_chars() > max_chars:
    s = dataclasses.replace(s, neighbors=s.neighbors[:-1])
  while s.test_excerpts and s.total_chars() > max_chars:
    s = dataclasses.replace(s, test_excerpts=s.test_excerpts[:-1])
  while s.source_excerpts and s.total_chars() > max_chars:
    s = dataclasses.replace(s, source_excerpts=s.source_excerpts[:-1])
  if s.total_chars() > max_chars and s.source_excerpts:
    last = s.source_excerpts[-1]
    overage = s.total_chars() - max_chars
    truncated_text, _ = bottom_truncate_text(last.text, max(0, len(last.text) - overage))
    new_last = dataclasses.replace(last, text=truncated_text)
    s = dataclasses.replace(s, source_excerpts=s.source_excerpts[:-1] + (new_last,))
  return s
```

**Parity:**
- **Implementation Scope:** `src/adc_harness/block_index/truncate.py::truncate_bottom`
- **Tests:**
  - `tests/block_index/test_truncate.py::test_under_budget_passthrough`
  - `tests/block_index/test_truncate.py::test_drops_neighbors_first`
  - `tests/block_index/test_truncate.py::test_then_drops_test_excerpts`
  - `tests/block_index/test_truncate.py::test_then_drops_source_excerpts`
  - `tests/block_index/test_truncate.py::test_truncates_within_last_excerpt`
  - `tests/block_index/test_truncate.py::test_truncate_preserves_contract_excerpt`
  - `tests/block_index/test_truncate.py::test_oversized_contract_excerpt_returns_solo`

### [Algorithm: Neighbor Expansion] <adc-harness-blockindex-algo-05>
Computes the set of blocks "neighboring" a given block — i.e., blocks that share at least one Parity source path or test path. Used at index-build time to populate `BlockRecord.parity_neighbors`, and at lookup time to expand `BlockSlice.neighbors` up to `neighbor_depth` levels.

**Inputs:**
- `record: BlockRecord` — The starting block.
- `all_records: tuple[BlockRecord, ...]` — The full corpus of indexed blocks.
- `depth: int` — Recursion depth bound (build-time: `1`; lookup-time: caller-supplied `neighbor_depth`).

**Definition of neighborhood.** Block `A` is a neighbor of block `B` iff:
- `A.block_id != B.block_id`, AND
- `set(A.parity_sources) ∩ set(B.parity_sources) != ∅` OR `set(A.parity_tests) ∩ set(B.parity_tests) != ∅`.

The relation is symmetric and not reflexive.

**Algorithm:**
```
def expand_neighbors(record, all_records, depth, visited=None) -> tuple[str, ...]:
  visited = visited or set()
  visited.add(record.block_id)
  result = []
  for other in all_records:
    if other.block_id in visited:
      continue
    shares_source = bool(set(other.parity_sources) & set(record.parity_sources))
    shares_test = bool(set(other.parity_tests) & set(record.parity_tests))
    if shares_source or shares_test:
      result.append(other.block_id)
      visited.add(other.block_id)
      if depth > 1:
        result.extend(expand_neighbors(other, all_records, depth - 1, visited))
  return tuple(result)
```

**Cycle break.** The `visited` set prevents revisiting any block, so cycles in the neighbor graph (mutual Parity overlap) cannot loop. Build-time invocation passes `depth=1`; results are stored on `BlockRecord.parity_neighbors`. Lookup-time invocation rebuilds `BlockSlice.neighbors` by recursing into each ID in `parity_neighbors`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/block_index/neighbors.py::expand_neighbors`
- **Tests:**
  - `tests/block_index/test_neighbors.py::test_shared_source_creates_neighbor_edge`
  - `tests/block_index/test_neighbors.py::test_shared_test_creates_neighbor_edge`
  - `tests/block_index/test_neighbors.py::test_neighborhood_is_symmetric`
  - `tests/block_index/test_neighbors.py::test_neighborhood_is_not_reflexive`
  - `tests/block_index/test_neighbors.py::test_cycles_broken_by_visited_set`
  - `tests/block_index/test_neighbors.py::test_depth_one_excludes_neighbors_of_neighbors`

---

### [TestScenario: Index Build From Empty] <adc-harness-blockindex-test-01>
Validates `[Tool: rebuild_block_index] <adc-harness-blockindex-tool-02>` end-to-end on a fresh workspace.

**Setup:**
- A workspace containing only the existing `contracts/` tree (this repo's contracts).
- `.adc/index/` does not exist before the test.

**Acceptance Command:**
```
pytest tests/block_index/test_integration.py::test_index_build_from_empty
```

**Pass Criteria:**
- After `rebuild_block_index(workspace)` returns, `.adc/index/blocks.jsonl` exists and contains one JSONL line per `### [...]` heading found in `contracts/**/*.md`.
- `report.block_count` matches an independent count of headings via ripgrep.
- `.adc/index/meta.json` exists and `meta["built_at_sha"]` equals `git rev-parse HEAD` for the workspace.
- `report.parse_errors` is empty for a well-formed contract corpus.

**Parity:**
- **Implementation Scope:** `src/adc_harness/block_index/build.py`, `src/adc_harness/block_index/parser.py`
- **Tests:** `tests/block_index/test_integration.py::test_index_build_from_empty`

### [TestScenario: Lookup Returns IndexHit With Neighbors] <adc-harness-blockindex-test-02>
Validates `[Tool: lookup_block] <adc-harness-blockindex-tool-01>` and `[Algorithm: Neighbor Expansion] <adc-harness-blockindex-algo-05>` together.

**Setup:**
- Index built per `[TestScenario: Index Build From Empty] <adc-harness-blockindex-test-01>`.
- The fixture asserts that `[Tool: MatchExhaustivenessChecker] <adc-harness-runtime-tool-03>` (`<adc-harness-runtime-tool-03>`) shares Parity sources with at least one other block in `contracts/harness/adc-harness-runtime-002.md` (e.g., `<adc-harness-runtime-datamodel-03>` ExhaustivenessViolation, which shares `src/adc_harness/_test_utils/match_check.py`).

**Acceptance Command:**
```
pytest tests/block_index/test_integration.py::test_lookup_returns_hit_with_neighbors
```

**Pass Criteria:**
- `lookup_block("adc-harness-runtime-tool-03", neighbor_depth=1, source_window=20)` returns `IndexHit`.
- `result.slice.block.block_id == "adc-harness-runtime-tool-03"`.
- `result.slice.contract_excerpt` is non-empty and starts with `### [Tool: MatchExhaustivenessChecker]`.
- `result.slice.neighbors` is non-empty; every neighbor's `block_id` shares at least one Parity source with the queried block.
- `result.slice.total_chars() <= 2000`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/block_index/lookup.py`, `src/adc_harness/block_index/neighbors.py`
- **Tests:** `tests/block_index/test_integration.py::test_lookup_returns_hit_with_neighbors`

### [TestScenario: Lookup Returns IndexMiss With Suggestions] <adc-harness-blockindex-test-03>
Validates the `IndexMiss` variant and substring-based suggestion logic.

**Acceptance Command:**
```
pytest tests/block_index/test_integration.py::test_lookup_returns_miss_with_suggestions
```

**Pass Criteria:**
- `lookup_block("adc-harness-runtime-tool-99")` returns `IndexMiss`.
- `result.block_id == "adc-harness-runtime-tool-99"`.
- `result.suggestions` has length ≤ 5 and includes `"adc-harness-runtime-tool-03"` (sharing the substring `adc-harness-runtime-tool-`).
- Suggestions are ordered by descending substring overlap.

**Parity:**
- **Implementation Scope:** `src/adc_harness/block_index/lookup.py`
- **Tests:** `tests/block_index/test_integration.py::test_lookup_returns_miss_with_suggestions`

### [TestScenario: Stale Index Detected] <adc-harness-blockindex-test-04>
Validates `[Algorithm: Staleness Check] <adc-harness-blockindex-algo-03>` and the `IndexStale` variant. Caller (the runtime, not the lookup) decides what to do about it.

**Setup:**
- Index built at SHA `S1`.
- The test commits a no-op edit to `contracts/harness/adc-harness-core-001.md` (e.g., adds a trailing newline) producing SHA `S2`.

**Acceptance Command:**
```
pytest tests/block_index/test_integration.py::test_stale_index_detected
```

**Pass Criteria:**
- `lookup_block("adc-harness-core-tool-03")` returns `IndexStale`.
- `result.workspace_sha == S2`; `result.index_sha == S1`.
- `.adc/index/blocks.jsonl` is unchanged (the lookup did NOT auto-rebuild).
- A subsequent `rebuild_block_index(workspace)` followed by another `lookup_block(...)` returns `IndexHit`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/block_index/staleness.py`, `src/adc_harness/block_index/lookup.py`
- **Tests:** `tests/block_index/test_integration.py::test_stale_index_detected`

### [TestScenario: Rollback Wipes Index] <adc-harness-blockindex-test-05>
Validates `[Constraint: Index Linear with Workspace] <adc-harness-blockindex-cons-03>`. Cross-references `[Tool: WorkspaceManager] <adc-harness-core-tool-03>` and `[Algorithm: Rollback Semantics] <adc-harness-core-algo-02>`.

**Setup:**
- A test workspace; record `sha = workspace.snapshot()`.
- Run `rebuild_block_index(workspace)`; assert `.adc/index/blocks.jsonl` exists.
- Make a code edit AND rebuild the index (so both code and index have advanced past `sha`).

**Acceptance Command:**
```
pytest tests/block_index/test_integration.py::test_rollback_wipes_index
```

**Pass Criteria:**
- After `workspace.rollback(sha)`, `.adc/index/` either does not exist OR matches the state at `sha` (whichever the implementation chose). The "half-applied" state — `meta.json` referencing a SHA different from current `HEAD` AND `blocks.jsonl` content from a different build — MUST NOT occur.
- A subsequent `lookup_block(...)` either returns `IndexStale` (clean wipe case) or returns a hit consistent with `sha` (preserved case). It MUST NOT crash on malformed JSONL.
- `.gitignore` includes `.adc/index/` (verified by reading the file).

**Parity:**
- **Implementation Scope:** `src/adc_harness/state.py` (no changes; `git clean -fd` already covers it), `.gitignore`
- **Tests:** `tests/block_index/test_integration.py::test_rollback_wipes_index`

### [TestScenario: Slice Truncation Preserves Contract Excerpt] <adc-harness-blockindex-test-06>
Validates `[Algorithm: Bottom-Anchored Slice Truncation] <adc-harness-blockindex-algo-04>`. The contract excerpt is preserved over tail excerpts because the contract excerpt IS the type the worker is implementing.

**Setup:**
- A synthetic `BlockRecord` with 5 `parity_sources` and 5 `parity_tests`, each materialized into a `SourceExcerpt` of ~500 chars (total slice well over 2000).

**Acceptance Command:**
```
pytest tests/block_index/test_truncate.py::test_truncate_preserves_contract_excerpt
```

**Pass Criteria:**
- Pre-truncation: `slice.total_chars() > 2000`.
- After `slice.truncate_bottom(2000)`: `slice.total_chars() <= 2000`.
- `slice.block.contract_excerpt` is identical pre- and post-truncation.
- `len(slice.source_excerpts) + len(slice.test_excerpts)` strictly decreased (tail truncation occurred).
- The dropped entries are tail entries (the surviving entries are a prefix of the original lists).

**Parity:**
- **Implementation Scope:** `src/adc_harness/block_index/truncate.py`
- **Tests:** `tests/block_index/test_truncate.py::test_truncate_preserves_contract_excerpt`

### [TestScenario: Match Exhaustiveness on IndexLookupResult] <adc-harness-blockindex-test-07>
Validates that worker code matching on `IndexLookupResult` covers all three variants per `[Constraint: Coproducts Only] <adc-harness-core-constraint-03>`. Uses `[Tool: MatchExhaustivenessChecker] <adc-harness-runtime-tool-03>` with the `variant_registry` extended for `IndexLookupResult`.

**Setup:**
- The checker is constructed with `variant_registry={"IndexLookupResult": ("IndexHit", "IndexMiss", "IndexStale"), "ComputationResult": ("ProofSuccess", "TypeMismatch", "Escalation")}`.

**Acceptance Command:**
```
pytest tests/block_index/test_static.py::test_match_exhaustiveness_on_index_lookup_result
```

**Pass Criteria:**
- Running `check_match_exhaustiveness(<worker_path>, sum_type="IndexLookupResult")` against every Python file under `src/adc_harness/worker.py` and `src/adc_harness/runtime.py` returns an empty list.
- A negative-case test fixture (a file with a deliberately incomplete match) yields a non-empty `ExhaustivenessViolation` list whose `missing_variants` contains at least one of `"IndexHit"`, `"IndexMiss"`, `"IndexStale"`.
- A non-raising `case _:` over `IndexLookupResult` is treated as a violation per `[Tool: MatchExhaustivenessChecker] <adc-harness-runtime-tool-03>` semantics.

**Parity:**
- **Implementation Scope:** `src/adc_harness/_test_utils/match_check.py` (extended `variant_registry` default), `src/adc_harness/worker.py` (worker match arms)
- **Tests:** `tests/block_index/test_static.py::test_match_exhaustiveness_on_index_lookup_result`

---

### [Reference: Cross-Contract Anchors] <adc-harness-blockindex-ref-01>
This contract depends on the following blocks defined in sibling contracts. Implementations MUST NOT duplicate the referenced types; they MUST import them.

- `[Constraint: No Event Hooks] <adc-harness-core-constraint-01>` — bound at `[Constraint: Synchronous Rebuild Only] <adc-harness-blockindex-cons-02>`.
- `[Constraint: Algebraic Data Types] <adc-harness-core-constraint-02>` — bound across every `[DataModel: ...]` block in this contract.
- `[Constraint: Coproducts Only] <adc-harness-core-constraint-03>` — bound at `[DataModel: IndexLookupResult] <adc-harness-blockindex-dm-05>`.
- `[Constraint: Linear Workspace] <adc-harness-core-constraint-04>` — bound at `[Constraint: Index Linear with Workspace] <adc-harness-blockindex-cons-03>`.
- `[Constraint: Paranoid I/O] <adc-harness-core-constraint-05>` — bound at `[Algorithm: Bottom-Anchored Slice Truncation] <adc-harness-blockindex-algo-04>` and at the ripgrep routing in `[Algorithm: ADC-IMPLEMENTS Marker Scan] <adc-harness-blockindex-algo-02>`.
- `[Tool: SandboxedEnvironment] <adc-harness-core-tool-02>` — the I/O envelope all subprocess scans route through.
- `[Tool: WorkspaceManager] <adc-harness-core-tool-03>` — the State Monad whose rollback wipes `.adc/index/`.
- `[Algorithm: Snapshot Semantics] <adc-harness-core-algo-01>` — the source of `built_at_sha` written into `meta.json`.
- `[Algorithm: Rollback Semantics] <adc-harness-core-algo-02>` — the operation that wipes the index per `[Constraint: Index Linear with Workspace] <adc-harness-blockindex-cons-03>`.
- `[Algorithm: Bottom-Truncation] <adc-harness-core-algo-03>` — the parallel-pattern precedent at the I/O layer; this contract's `[Algorithm: Bottom-Anchored Slice Truncation] <adc-harness-blockindex-algo-04>` is its analogue at the slice-payload layer.
- `[DataModel: ComputationResult] <adc-harness-core-datamodel-06>` — the algebraic-data-type discipline `IndexLookupResult` mirrors.
- `[Agent: MorphismEvaluator] <adc-harness-runtime-agent-01>` — the consumer of `lookup_block`.
- `[Agent: HarnessRuntime] <adc-harness-runtime-agent-02>` — the caller that MAY invoke `rebuild_block_index` pre-evaluation.
- `[Tool: MatchExhaustivenessChecker] <adc-harness-runtime-tool-03>` — the static enforcement of match-exhaustiveness on `IndexLookupResult`.
- `[Tool: list_adc_contracts] <adc-harness-dispatcher-tool-02>` — the dispatcher-tier discovery surface, distinguished from this contract's worker-tier slice retrieval.
- `[Tool: LibraryVerifier] <adc-library-loader-tool-01>` — the parallel-pattern precedent at library scope (deferred contract 003); the block index applies the same selective-loading discipline at block scope.
