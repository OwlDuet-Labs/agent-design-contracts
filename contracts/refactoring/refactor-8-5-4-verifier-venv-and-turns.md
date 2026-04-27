---
contract_id: refactor-8-5-4-verifier-venv-and-turns
title: "Temporary Refactor: Phase 8.5.4 — Sandbox venv activation + MAX_TURNS bump"
author: "ADC Refactorer Agent"
type: refactor
status: completed
target_contracts:
  - "adc-harness-core-001"   # SandboxedEnvironment update
  - "adc-harness-runtime-002"  # MAX_TURNS bump + per-step max_turns override
created_date: "2026-04-25"
completion_criteria:
  - "All target contracts updated with new specifications"
  - "All existing adc-labs tests pass (525 baseline)"
  - "All existing iterate-bench tests pass (137 baseline)"
  - "New tests added cover venv-activation and max_turns override"
  - "Auditor confirms compliance and recommends DELETE"
---

## [Rationale: Why This Refactoring] <refactor-rationale-01>

**Problem:** Phase 8.5 v5 sweep landed at 1/6 ProofSuccess at $12.19. The three-signal
breaker is correct; two unrelated non-breaker bugs blocked higher pass rates.

**Bug 1 — `uv run pytest` invoked outside the workspace venv.** Trace evidence
from `.adc/sweep-8-5/05-task-005/trace/.../run-...jsonl`:

- Turn 1: `uv add requests beautifulsoup4` succeeded — packages installed into
  `workspace/.venv/lib/python3.12/site-packages/` (per the workspace's pinned
  Python from `pyproject.toml: requires-python = ">=3.10,<3.14"`).
- Turn 4: `uv add requests beautifulsoup4 && uv run pytest tests/test_basic.py -q`
  → `ModuleNotFoundError: No module named 'bs4'`. The pytest traceback shows
  `/opt/homebrew/Cellar/python@3.14/3.14.3_1/...` — pytest collected under the
  system Python 3.14, NOT under the workspace venv's Python 3.12.
- Turn 5 (diagnostic): `uv run python -c "import bs4"` returns
  `/.../workspace/.venv/bin/python3 3.12.11 ... bs4 ok` — the venv works when
  Python is the entrypoint.
- Turn 6 (diagnostic): direct `/opt/homebrew/bin/python3.14 -c "import bs4"`
  fails. The system pytest at `/opt/homebrew/bin/pytest` is shebang'd to 3.14,
  and `uv run pytest` resolves `pytest` from PATH (NOT from the workspace
  lockfile, since `pytest` isn't a project dep).

The same bug affects every `success_command` the verifier dispatches: subprocess
PATH does not include `<workspace>/.venv/bin`, and `VIRTUAL_ENV` is unset, so
both `uv run` and bare command resolution miss the workspace venv.

**Bug 2 — `MAX_TURNS=12` too low for routine coding.** Tasks 2-3 (cli-tool,
file-converter) exhausted MAX_TURNS=12 without thrashing — they were making
progress turn-over-turn, just ran out of turns. The 12-turn ceiling was set
before per-step verifier loops became standard; with the Phase 8.4 file-presence
check + Phase 8.5 verification cadence, real coding work needs ~14-18 turns.

**Solution:**

1. **Sandbox-level venv auto-activation.** `SandboxedEnvironment.run` detects
   a `.venv/bin/` directory under `cwd` and:
   - Prepends `<cwd>/.venv/bin` to the child's PATH.
   - Sets `VIRTUAL_ENV=<cwd>/.venv`.
   - Unsets `PYTHONHOME` if present (defensive — venv activation convention).

   This is the standard "activate the venv" semantic, applied as a sandbox
   discipline. It fixes BOTH the worker's tool calls AND the verifier's
   `success_command` calls in one place — neither layer needs to know about
   uv or Python tooling.

2. **MAX_TURNS bump 12 → 20** with optional per-step override.
   - `SequenceStep.max_turns: int = 0` (0 = use worker default; >0 overrides),
     mirroring the Phase 8.5.1 `max_tokens` pattern.
   - `MorphismEvaluator(max_turns=...)` constructor default stays the new
     class-level constant (20).
   - Worker's `_evaluate` uses `block.max_turns or self.max_turns`.

**Impact:**
- Tasks 4-6 (data-pipeline, web-scraper, config-library) should clear the
  venv-activation issue and reach ProofSuccess.
- Tasks 2-3 (cli-tool, file-converter) get headroom (20 turns) without
  unboundedness.
- Zero regression: backwards-compat preserved (default `max_turns=0` →
  use worker default; absence of `.venv` → no-op activation).

---

## [TargetContracts: Components to Update] <refactor-targets-01>

### Component 1: `adc-harness-core-001` (SandboxedEnvironment)

**Current State:** `SandboxedEnvironment.run(cmd, cwd, timeout_s=None)` runs
the child under PTY discipline with a secret-scrubbed env (Phase 8.5.1 Fix D).
The env passes through PATH and `VIRTUAL_ENV` if the parent had them set —
but the parent (the harness CLI) typically does NOT have a workspace venv on
PATH, so child subprocesses fall back to system-PATH binaries.

**Required Changes:** Add a sandbox-side workspace-venv auto-activation step.
When `<cwd>/.venv/bin/` exists, prepend it to PATH and set `VIRTUAL_ENV=<cwd>/.venv`
in the child's env. Document this as part of the `[Tool: SandboxedEnvironment]`
contract under a new "Workspace venv activation" sub-section.

**Updated Sections:**
- `[Tool: SandboxedEnvironment]` — add Workspace venv activation behavior.
- `[Constraint: Paranoid I/O]` — extend to cover venv-activation as standard
  subprocess discipline (no behavior change to the constraint itself; just
  documents the sandbox's contracted responsibility).

### Component 2: `adc-harness-runtime-002` (MorphismEvaluator + SequenceStep)

**Current State:**
- `MAX_TURNS: int = 12` constant in `worker.py`.
- `MorphismEvaluator(max_turns=MAX_TURNS)` constructor.
- `_evaluate` uses `self.max_turns` for the loop bound.
- `SequenceStep` has `max_tokens` per-step override but NO `max_turns` override.

**Required Changes:**
- Bump `MAX_TURNS` constant 12 → 20.
- Add `SequenceStep.max_turns: int = 0` field (0 = use worker default).
- Worker's `_evaluate` uses `effective = block.max_turns or self.max_turns`
  for the loop bound (so the per-step override wins when set).
- `ADCContract.from_dict` reads optional `max_turns` from sequence items and
  normalizes negative/non-int to 0 (mirrors `max_tokens`).

**Updated Sections:**
- `[DataModel: SequenceStep]` — add `max_turns` field doc (matches `max_tokens`
  pattern).
- `[Agent: MorphismEvaluator]` — bump documented default from 12 to 20; add
  per-step override behavior; update pseudo-code's `for turn in range(MAX_TURNS)`
  comment.

---

## [RefactoringTasks: Phased Implementation] <refactor-tasks-01>

### Phase 1: Test Infrastructure
- [x] Verify baseline: 525 adc-labs tests + 137 iterate-bench tests pass.

### Phase 2: Sandbox venv activation (Refactor 1)
- [x] Add `_activate_workspace_venv(cwd, env)` helper in `sandbox.py`.
- [x] Wire into `_run_under_pty` so the child env reflects activation.
- [x] Update `[Tool: SandboxedEnvironment]` in `adc-harness-core-001.md`.
- [x] Add tests:
  - `tests/test_sandbox.py::test_workspace_venv_activated_when_present`
  - `tests/test_sandbox.py::test_workspace_venv_skipped_when_absent`
  - `tests/test_sandbox.py::test_virtual_env_var_set`

### Phase 3: MAX_TURNS bump + override (Refactor 2)
- [x] Bump `MAX_TURNS` in `worker.py` from 12 → 20.
- [x] Add `SequenceStep.max_turns: int = 0` in `domain.py`.
- [x] Update `ADCContract.from_dict` to parse and normalize the field.
- [x] Update `MorphismEvaluator._evaluate` to use the per-step override when set.
- [x] Update `[DataModel: SequenceStep]` and `[Agent: MorphismEvaluator]`
      in `adc-harness-runtime-002.md`.
- [x] Add tests:
  - `tests/test_worker.py::test_default_max_turns_is_20`
  - `tests/test_worker.py::test_max_turns_per_step_override`
  - `tests/test_domain.py::test_sequence_step_max_turns_default_zero`
  - `tests/test_domain.py::test_sequence_step_round_trips_max_turns`

### Phase 4: Validation & Cleanup
- [x] All 525 + new tests pass.
- [x] All 137 iterate-bench tests pass.
- [x] Mark refactor contract `status: completed`.

---

## [TestStrategy: Verification Approach] <refactor-test-strategy-01>

**Baseline Tests:**
- `tests/test_sandbox.py` — sandbox subprocess discipline (will gain 3 tests)
- `tests/test_worker.py` — MAX_TURNS / override (will gain 2 tests)
- `tests/test_domain.py` — SequenceStep field validation (will gain 2 tests)

**New Tests Required:**
1. **Sandbox venv activation:**
   - `test_workspace_venv_activated_when_present` — provision a tmp `.venv/bin/`
     with a `marker.sh` script; verify `marker.sh` runs without abs path.
   - `test_workspace_venv_skipped_when_absent` — no `.venv/` in cwd → no
     PATH manipulation, no VIRTUAL_ENV set.
   - `test_virtual_env_var_set` — VIRTUAL_ENV env var equals `<cwd>/.venv`.

2. **MAX_TURNS:**
   - `test_default_max_turns_is_20` — `MorphismEvaluator()` default loop bound.
   - `test_max_turns_per_step_override` — `SequenceStep(max_turns=5)` wins
     over `MorphismEvaluator(max_turns=20)`.
   - `test_sequence_step_max_turns_default_zero` — field defaults to 0.
   - `test_sequence_step_round_trips_max_turns` — YAML/dict round-trip.

**Regression Prevention:**
- All 525 existing adc-labs tests must continue passing.
- All 137 existing iterate-bench tests must continue passing.
- Tests for `_filter_env_for_child` continue passing — venv activation
  composes with the secret-scrub.

**Parity:**
- **Implementation Scope:** `tests/test_sandbox.py`, `tests/test_worker.py`,
  `tests/test_domain.py`
- **Tests:** all enumerated above.

---

## [SuccessCriteria: Completion Conditions] <refactor-success-01>

The refactoring is complete when:
1. Both target component contracts updated with new specifications.
2. All code implementations link to component contracts (not refactor contract).
3. All 525 existing adc-labs tests pass; ~7 new tests added all pass.
4. All 137 existing iterate-bench tests pass.
5. The Phase 8.5.4 sweep relaunches successfully with venv activation visible
   in trace evidence (e.g., `uv run pytest` no longer crashes with
   `ModuleNotFoundError` on installed packages).
6. Auditor confirms COMPLETE and recommends DELETE.
