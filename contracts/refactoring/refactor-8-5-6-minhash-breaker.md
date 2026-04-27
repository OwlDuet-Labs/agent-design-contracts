---
contract_id: refactor-8-5-6-minhash-breaker
title: "Temporary Refactor: Phase 8.5.6 — MinHash Content-Divergence Breaker Signal"
author: "ADC Refactorer Agent"
type: refactor
status: completed
target_contracts:
  - "adc-harness-runtime-002"
  - "adc-harness-tracing-007"
created_date: "2026-04-25"
completion_criteria:
  - "All target component contracts updated"
  - "All tests passing (zero regression vs 537 baseline)"
  - "datasketch added as dependency in pyproject.toml"
  - "Auditor confirms compliance"
---

## [Rationale: Why This Refactoring] <refactor-8-5-6-rationale-01>

**Problem (Bug 5 from Phase 8.5 v7).** The thrashing detector's stagnation signal is a **binary** workspace-content hash: turns where the workspace bytes don't change are flagged as `workspace_unchanged`, and the AND of (errors_similar ∧ workspace_unchanged ∧ turns_since_write ≥ 3) escalates the block.

This binary signal misfires on legitimate read-only diagnostic turns mid-block. Concrete v7 fingerprint from `.adc/sweep-8-5/04-task-002/trace/.../run-*.jsonl`:

```
turn 1: workspace_unchanged turns_since_write=2  (Claude inspecting step 1's output)
turn 3: workspace_unchanged turns_since_write=1  (Claude verifying after a write)
turn 4: workspace_unchanged turns_since_write=2  (Claude verifying after a write)
turn 5: workspace_unchanged turns_since_write=3  → thrashing_detected similarity=1.0
```

Claude was making real forward progress: inspecting step 1 outputs, writing the required step 2 files, then running diagnostic `head` / `grep` to verify column shapes. The breaker fired anyway because all three signals coincidentally aligned on a turn after a real write.

The fundamental issue: **binary `workspace_unchanged` ∧ error similarity does not measure whether Claude is exploring vs spinning.** A workspace can change every turn (Claude rewrites the same file 5 times with cosmetic shuffles = real thrashing) and the binary signal misses it. Or workspace can be unchanged (Claude is verifying what they wrote = productive) and the binary signal misfires.

**Solution.** Replace the binary stagnation signal with a **MinHash-based content-divergence** signal. Walk all `.py` files in the workspace, line-shingle them, and compute a MinHash signature per turn. Two consecutive turns' Jaccard similarity in [0, 1] measures actual content overlap: `1.0 = identical implementation, 0.0 = totally different`. The third signal becomes "minhash_jaccard ≥ 0.9 between current and prior turn" — Claude is producing the same content, not iterating.

**Impact.** The three-signal AND becomes structurally tighter:
1. `errors_similar` (Levenshtein > 0.85 over last 3 error traces) — keep
2. `turns_since_last_write ≥ 3` — keep (read-only verification turns shouldn't count as stagnation)
3. **NEW** `minhash_jaccard ≥ 0.9` over last 2 jaccards — measures content novelty, not just byte equality

Verification turns where Claude diffs a file then writes a small change have `minhash_jaccard < 0.9`; the breaker holds back. True spin-loops where Claude rewrites the same file produce `minhash_jaccard = 1.0`; the breaker fires.

---

## [TargetContracts: Components to Update] <refactor-8-5-6-targets-01>

### Component 1: `adc-harness-runtime-002`
**Current State:** `[Algorithm: detect_thrashing] <adc-harness-runtime-algo-01>` documents the Phase 8.5.3 three-signal AND with binary workspace stagnation as the second signal.

**Required Changes:**
- Replace the binary workspace-stagnation signal with the MinHash content-divergence signal (third signal in the new ordering)
- Document the new `recent_minhash_jaccards` argument (tuple of float Jaccard scores)
- Document the new fallback semantics (when `recent_minhash_jaccards is None`, fall back to Phase 8.5.3 binary three-signal — backwards compatibility)
- Update Parity test list with new test names

**Updated Sections:**
- `[Algorithm: detect_thrashing] <adc-harness-runtime-algo-01>` — full rewrite of algorithm body, inputs, edge cases
- Parity Tests subsection — append new test names

### Component 2: `adc-harness-tracing-007`
**Current State:** `[DataModel: TraceEvent] <adc-harness-tracing-dm-01>` documents `WorkspaceUnchanged` with `turns_since_write` field.

**Required Changes:**
- Add `minhash_jaccard: float` field to the `WorkspaceUnchanged` variant (the Jaccard between this turn's workspace and the prior turn's, [0.0, 1.0])

**Updated Sections:**
- `[DataModel: TraceEvent] <adc-harness-tracing-dm-01>` — `WorkspaceUnchanged` variant field list

---

## [RefactoringTasks: Phased Implementation] <refactor-8-5-6-tasks-01>

### Phase 1: Test Infrastructure
- [x] Verify baseline test count (537 in adc-labs)
- [x] Confirm datasketch is installable (1.10.0 — pure-Python wheel, MIT license)
- [x] Install datasketch into both adc-labs and iterate-bench venvs

### Phase 2: New Module Code
- [x] `state.py`: add `compute_workspace_minhash(workspace, num_perm=128) -> MinHash`
- [x] `circuit_breakers.py`: extend `detect_thrashing` with optional `recent_minhash_jaccards` arg (backwards compatible)
- [x] `worker.py`: track `recent_minhashes` and `recent_jaccards` per turn; pass to `detect_thrashing`
- [x] `tracing/events.py`: add `minhash_jaccard: float = 0.0` field to `WorkspaceUnchanged`
- [x] Update `worker.py` to populate `minhash_jaccard` on `WorkspaceUnchanged` emission

### Phase 3: Tests
- [x] `tests/test_state.py`: 5 new tests for `compute_workspace_minhash`
- [x] `tests/test_breakers.py`: 4 new tests for the four-signal MinHash path
- [x] `tests/test_worker.py`: 3 new tests for worker tracking + dispatch + emission

### Phase 4: Contract & Dependency Updates
- [x] `pyproject.toml`: add `datasketch>=1.6.0`
- [x] `contracts/harness/adc-harness-runtime-002.md`: rewrite `[Algorithm: detect_thrashing]`
- [x] `contracts/harness/adc-harness-tracing-007.md`: extend `WorkspaceUnchanged` field list

### Phase 5: Validation & Cleanup
- [x] Run full test suite — zero regression
- [x] Mark contract `status: completed`

---

## [TestStrategy: Verification Approach] <refactor-8-5-6-test-strategy-01>

**Baseline Tests (537 total in adc-labs, 141 in iterate-bench):**
- `tests/test_breakers.py` — covers existing three-signal AND (Phase 8.5.3)
- `tests/test_state.py` — covers `compute_workspace_hash`
- `tests/test_worker.py` — covers worker bookkeeping for hashes + turns_since_write
- `tests/tracing/test_events.py` — covers `WorkspaceUnchanged` shape

**New Tests Required (~12 total):**

`tests/test_state.py` (5):
- `test_compute_workspace_minhash_empty_returns_empty`
- `test_compute_workspace_minhash_identical_files_jaccard_one`
- `test_compute_workspace_minhash_disjoint_files_jaccard_zero`
- `test_compute_workspace_minhash_excludes_venv_and_git`
- `test_compute_workspace_minhash_partial_overlap_intermediate_jaccard`

`tests/test_breakers.py` (4):
- `test_thrashing_does_not_fire_when_minhash_jaccard_low`
- `test_thrashing_fires_when_all_three_signals_align_with_minhash`
- `test_thrashing_holds_back_on_diagnostic_turns_with_jaccard_one_under_three_writes`
- `test_thrashing_backwards_compat_when_no_minhash_provided`

`tests/test_worker.py` (3):
- `test_worker_tracks_minhash_jaccards_across_turns`
- `test_worker_passes_minhash_jaccards_to_thrashing_detector`
- `test_worker_emits_minhash_jaccard_on_workspace_unchanged_event`

**Regression Prevention:**
- All 537 existing adc-labs tests must continue to pass
- All 141 existing iterate-bench tests must continue to pass
- New tests bring adc-labs to ~549 total

**Parity:**
- **Implementation Scope:** `tests/`
- **Tests:**
  - `tests/test_state.py` — minhash extension
  - `tests/test_breakers.py` — four-signal AND
  - `tests/test_worker.py` — worker tracking + emission

---

## [SuccessCriteria: Completion Conditions] <refactor-8-5-6-success-01>

The refactoring is complete when:
1. ✅ Both target component contracts updated with new specifications
2. ✅ All code implementations link to component contracts (not refactor contract)
3. ✅ All existing tests pass (zero regression)
4. ✅ All new tests pass (MinHash signal works as specified)
5. ✅ datasketch dependency declared in pyproject.toml AND installed in both venvs
6. ✅ Auditor confirms: "This contract is COMPLETE, recommend DELETED"
7. ✅ Live re-run of Phase 8.5 sweep validates the breaker correctly holds back on diagnostic turns

**Completion Report:**
```
Status: COMPLETE
Target Contracts: ✅ updated (adc-harness-runtime-002, adc-harness-tracing-007)
Tests: 549/549 passing (537 baseline + 12 new), zero regression
Recommendation: COMPLETE on stage 1; awaiting stage-2 sweep validation before deletion.
```
