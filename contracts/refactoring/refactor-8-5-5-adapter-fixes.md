---
contract_id: refactor-8-5-5-adapter-fixes
title: "Temporary Refactor: Phase 8.5.5 — Adapter prompt + provisioning fixes"
author: "ADC Refactorer Agent"
type: refactor
status: completed
target_contracts:
  - "adc-harness-adapter-001"   # iterate-bench AdcHarnessAdapter — contract translator + uv provisioning
created_date: "2026-04-25"
completion_criteria:
  - "All target adapter behavior updated (intent cwd hint, expected_outputs surfacing, pytest dev-dep)"
  - "All existing adc-labs tests pass (537 baseline)"
  - "All existing iterate-bench tests pass (137 baseline)"
  - "New adapter tests added (~4) all pass"
  - "Auditor confirms COMPLETE and recommends DELETE"
---

## [Rationale: Why This Refactoring] <refactor-rationale-01>

**Problem:** Phase 8.5 v6 sweep landed at 2/4 ProofSuccess at $5.12 — the three-signal
breaker, sandbox venv-activation (8.5.4), and MAX_TURNS=20 (8.5.4) are correct.
The remaining failures are all adapter-side prompt/setup bugs surfaced by trace
inspection. Three small fixes; zero LLM cost to validate.

**Bug 3 — Claude doesn't know its cwd.** Trace evidence from
`.adc/sweep-8-5/03-task-007/trace/.../run-edc5fcffc64149c6a41b73bf0bc9ea6e.jsonl`,
turn 0: Claude opens with `cd /workspace && ls -la` (Docker assumption from
training data), gets `bash: line 0: cd: /workspace: No such file or directory`.
Turn 1 then attempts `find / -name "pyproject.toml"` (which the sandbox has to
SIGKILL at 120s timeout). Turn 2 finally runs `pwd` to discover the cwd.
**Three turns wasted on cwd discovery before any real work.** The intent text
never tells Claude WHERE it is.

**Bug 4 — `expected_outputs` is silently enforced.** Trace evidence from
`.adc/sweep-8-5/04-task-002/trace/.../run-1423d75d22704c539bdb2a4e6cf2126d.jsonl`,
block `02_extend_with_core_logic`: the step's `expected_outputs` are
`["app.py", "tests/test_core.py"]`, but Claude only sees the prose `description`
in `_build_initial_context` (worker.py:225-226 puts ONLY
`description=block.description\nsuccess_command=...` in the initial context).
Claude rewrote `tests/test_basic.py` instead, the verifier kept failing on
missing `tests/test_core.py`, and the runtime escalated on thrashing because
the same fix kept missing the (invisible) requirement.

**Bug 2.5 — `uv run pytest` invokes ephemeral pytest.** Phase 8.5.4 pinned
the workspace to a Python <3.14 via `requires-python` and added sandbox-side
venv activation (PATH + VIRTUAL_ENV). But `pytest` is NOT a project dep, so
`uv run pytest` falls through to uv's "tool" resolution — which spawns an
ephemeral environment that does not see workspace `uv add`-ed deps. Trace
from task 2: Claude worked around this by adding `--with bs4` flags but burned
a turn on the diagnosis. **Fix: `uv add --dev pytest` at provisioning time so
`uv run pytest` resolves locally to the workspace's pytest.**

**Solution:**

1. **Prepend workspace cwd block to intent text.** Pass `workspace` through
   `_translate_to_contract → _build_contract_dict` and lead the intent with a
   `WORKSPACE: <abs path>` block telling Claude where it is, what's already
   provisioned, and not to `cd` away.

2. **Surface `expected_outputs` per step.** When building each step's
   `description`, append a `REQUIRED OUTPUT FILES (the verifier checks each
   exists with mtime > step start)` block listing the files. Backwards-compat:
   omit the block when `expected_outputs` is empty.

3. **`uv add --dev pytest` at provisioning.** Run after `uv venv` / before
   `uv sync`. Confirmed working with `uv 0.8.3` on the dev box. Falls back to
   pyproject `[dependency-groups.dev]` injection only if the command fails.

**Impact:**
- Tasks 3, 4 (file-converter, data-pipeline) clear cwd-discovery + invisible-
  requirement failures and reach ProofSuccess.
- Tasks that need pytest get the workspace's pytest from turn 1, no
  per-task `--with` workarounds.
- Zero regression: backwards-compat preserved (workspace path is a real
  Path obj already passed to `run`; `expected_outputs` is already a list).

---

## [TargetContracts: Components to Update] <refactor-targets-01>

### Component 1: `adc-harness-adapter-001` (iterate-bench AdcHarnessAdapter)

**Current State:**
- `_build_contract_dict(instance_id, problem_statement, adc_meta)` builds
  the intent string without any reference to the workspace cwd.
- Each step's `description` field is hand-written prose. The
  `expected_outputs` field is set but never referenced in the description.
- `_provision_uv_workspace` runs `uv venv` then `uv sync` against an empty
  `[project] dependencies = []`. No pytest is installed at provisioning time.

**Required Changes:**
- `_build_contract_dict` accepts `workspace: Path`. Intent text starts with
  a `WORKSPACE: <abs>` block listing what's already provisioned and forbidding
  `cd` / filesystem search.
- `_build_contract_dict` appends a `REQUIRED OUTPUT FILES` block to each
  step's `description` when `expected_outputs` is non-empty.
- `_provision_uv_workspace` runs `uv add --dev pytest` between `uv venv` and
  `uv sync` so `uv run pytest` resolves to the workspace's pytest binary.

**Updated Sections (in iterate-bench's adapter contract, when refined):**
- Adapter contract translator behavior: workspace path threaded through;
  step descriptions surface declared outputs.
- Provisioning behavior: pytest dev-dep installed up front.

(Note: the iterate-bench adapter contract lives in iterate-bench's contract
tree, separate from adc-labs's component contracts. The behavior changes are
coded directly; the contract update pass is left to a follow-up refinement
sweep on the iterate-bench side.)

---

## [RefactoringTasks: Phased Implementation] <refactor-tasks-01>

### Phase 1: Test Infrastructure
- [x] Verify baseline: 537 adc-labs tests + 137 iterate-bench tests pass.
- [x] Inspect trace evidence in `.adc/sweep-8-5/0[34]-*/trace/` to confirm the
      mechanism of each bug.

### Phase 2: Fix 1 — workspace cwd in intent (iterate-bench)
- [x] Thread `workspace: Path` from `_translate_to_contract` into
      `_build_contract_dict`.
- [x] Prepend `WORKSPACE:` block with absolute path + provisioned-files
      list + "do not cd / search" instruction.
- [x] Add test `test_intent_includes_workspace_cwd`.

### Phase 3: Fix 2 — surface expected_outputs in step descriptions
- [x] In `_build_contract_dict`, after constructing each step dict, augment
      the `description` field with a `REQUIRED OUTPUT FILES` block listing the
      step's `expected_outputs` (one path per line).
- [x] Skip the block when `expected_outputs` is empty (backwards-compat).
- [x] Add test `test_step_description_lists_expected_outputs`.
- [x] Add test `test_step_description_omits_required_outputs_when_empty`.

### Phase 4: Fix 3 — pytest as workspace dev-dep
- [x] In `_provision_uv_workspace`, after `uv venv` succeeds, run
      `uv add --dev pytest`. Surface failures via the existing error-string
      return convention.
- [x] Add test `test_provision_adds_pytest_as_dev_dep` (skip-when-uv-missing
      following the pattern in `test_run_provisions_pyproject_and_venv`).

### Phase 5: Validation & Cleanup
- [x] All 537 + new adc-labs tests pass.
- [x] All 137 + new iterate-bench tests pass.
- [x] Mark refactor contract `status: completed`.

---

## [TestStrategy: Verification Approach] <refactor-test-strategy-01>

**Baseline Tests:**
- `swe_bench_adc/tests/test_adc_harness_adapter.py` — adapter contract
  + provisioning (will gain ~4 tests).

**New Tests Required:**
1. `test_intent_includes_workspace_cwd` — assert the WORKSPACE: line + the
   absolute workspace path appear in `contract['intent']`.
2. `test_step_description_lists_expected_outputs` — assert
   `REQUIRED OUTPUT FILES` and each declared output path appear in each
   step's `description`.
3. `test_step_description_omits_required_outputs_when_empty` — backwards
   compat: a step with `expected_outputs=[]` does NOT get the block.
4. `test_provision_adds_pytest_as_dev_dep` — after provisioning, the
   workspace's `.venv` (or `pyproject.toml [dependency-groups.dev]`) lists
   pytest. Skip when uv is missing on PATH.

**Regression Prevention:**
- All 537 existing adc-labs tests continue passing.
- All 137 existing iterate-bench tests continue passing.

**Parity:**
- **Implementation Scope:**
  - `/Volumes/X10/owl/adc/iterate-bench/swe_bench_adc/adapters/adc_harness_adapter.py`
  - `/Volumes/X10/owl/adc/iterate-bench/swe_bench_adc/tests/test_adc_harness_adapter.py`

---

## [SuccessCriteria: Completion Conditions] <refactor-success-01>

The refactoring is complete when:
1. Adapter behavior matches the three fixes (intent cwd hint, expected_outputs
   surfacing, pytest dev-dep).
2. All 537 existing adc-labs tests pass; new tests added all pass.
3. All 137 existing iterate-bench tests pass.
4. Trace evidence in the next sweep shows: turn 0 of each task does NOT
   `cd /workspace` or `find /`; step 02 of each task creates the declared
   files; `uv run pytest` resolves locally on first invocation.
5. Auditor confirms COMPLETE and recommends DELETE.
