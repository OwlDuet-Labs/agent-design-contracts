---
contract_id: "adc-harness-core-001"
title: "ADC Typed Harness — Core Foundations (Domain ADTs, Sandbox, State Monad)"
author: "OwlDuet-Labs"
status: "proposed"
version: 1.0
created_date: "2026-04-25"
last_updated: "2026-04-25"
---

### [Rationale: Type-Theoretic Harness Rationale] <adc-harness-core-rationale-01>
The prior ADC `sequential_workflow.py` orchestrator (PR #8 baseline) treats LLM output as untyped strings flowing through a procedural pipeline. This produces well-known failure classes: infinite turn loops, 0% audit-compliance regressions on previously-passing files, and silent corruption of working trees when subprocess calls hang on interactive `stdin`. These are not surface bugs — they are the consequence of missing type discipline at the orchestration boundary.

The `adc-typed-harness` reframes the system as an **Algebraic Effect Handler** that maps untyped LLM generation to formal Type-Theoretic properties:

- **ADC Blocks are Types.** Each `[DataModel]`, `[Tool]`, `[Algorithm]`, `[Agent]` block is a type whose inhabitants are valid implementations.
- **LLM-generated code is a Proof.** A candidate implementation is a *proof attempt* that the type is inhabited. The harness rejects ill-typed proofs and re-requests them under stricter context.
- **Linear Types govern the workspace.** The git working tree is single-use per evaluation; failed proofs trigger atomic `git reset --hard` so no half-applied edits leak into subsequent steps.
- **Coproducts bound agent results.** Every evaluation strictly resolves to `ProofSuccess | TypeMismatch | Escalation`, eliminating the "stuck-in-loop" failure mode by construction.
- **Intersection Types prevent regression.** Verifying step *N* re-runs the success commands of steps *1…N-1*, so the cumulative invariant is the intersection of all prior invariants.

This contract specifies the **foundations** — the algebraic data types, the dynamic model router, the paranoid I/O sandbox, and the linear-workspace state monad. The runtime/orchestration that consumes these foundations is specified in `adc-harness-runtime-002.md`.

### [Implementation: Harness Core Architecture] <adc-harness-core-impl-01>
The core is a Python 3.10+ package at `src/adc_harness/`, organized as four pure modules with no event hooks, no daemons, and no implicit global state. All execution is a synchronous DAG. Data structures are `@dataclass(frozen=True)` Sum/Product types. External I/O is funneled through a single `SandboxedEnvironment` to enforce stdin-killing and bottom-truncation. Git interactions are funneled through `WorkspaceManager` to enforce linear-type discipline.

**Parity:**
- **Implementation Scope:** `src/adc_harness/`
  - `src/adc_harness/domain.py` — ADTs (step 01)
  - `src/adc_harness/router.py` — DynamicModelRouter (step 01)
  - `src/adc_harness/sandbox.py` — SandboxedEnvironment (step 02)
  - `src/adc_harness/state.py` — WorkspaceManager (step 03)
- **Tests:**
  - `tests/test_domain.py`
  - `tests/test_sandbox.py`
  - `tests/test_state.py`

---

### [Constraint: No Event Hooks] <adc-harness-core-constraint-01>
Pub/sub mechanisms, background daemons, signal-based orchestration, and asyncio event loops are strictly forbidden in the harness orchestration layer. All control flow MUST be expressed as a synchronous, statically-traceable DAG. Rationale: hooks introduce non-local effects that defeat the type-theoretic guarantees and re-admit the failure classes the harness exists to eliminate.

**Parity:**
- **Implementation Scope:** Enforced across `src/adc_harness/` — no `asyncio`, no `threading`, no signal handlers in orchestration code
- **Tests:** `tests/test_no_event_hooks.py` (static import scan asserting forbidden modules absent)

### [Constraint: Algebraic Data Types] <adc-harness-core-constraint-02>
All harness data structures MUST be Python 3.10+ `@dataclass` declarations modeling Sum types (via `typing.Union`) or Product types (via dataclass field composition). Bare dicts, namedtuples, and ad-hoc classes are forbidden for harness-internal data. Sum-type members MUST be `frozen=True` and `slots=True`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/domain.py`
- **Tests:** `tests/test_domain.py::test_all_results_are_frozen_dataclasses`

### [Constraint: Coproducts Only] <adc-harness-core-constraint-03>
Any function that represents an evaluation result MUST return a value of type `ComputationResult = ProofSuccess | TypeMismatch | Escalation`. Callers MUST consume these values via Python `match/case`. Returning `None`, raising for control flow, or returning bare booleans across orchestration boundaries is forbidden. The match statement MUST be exhaustive — a `case _:` fallthrough that does not raise is forbidden.

**Parity:**
- **Implementation Scope:** `src/adc_harness/domain.py::ComputationResult`
- **Tests:** `tests/test_domain.py::test_match_exhaustiveness`

### [Constraint: Linear Workspace] <adc-harness-core-constraint-04>
The git working tree is a Linear Type: it has exactly one logical owner per evaluation step. A failed evaluation MUST trigger `WorkspaceManager.rollback(sha)` which atomically executes `git reset --hard <sha>` followed by `git clean -fd`. No code path may leave dirty working-tree state behind after a failed evaluation.

**Parity:**
- **Implementation Scope:** `src/adc_harness/state.py::WorkspaceManager`
- **Tests:** `tests/test_state.py::test_rollback_restores_clean_tree`

### [Constraint: Paranoid I/O] <adc-harness-core-constraint-05>
All subprocess invocations MUST go through `SandboxedEnvironment.run`. The sandbox MUST:
1. Wrap the child in a pseudo-terminal (PTY) so interactive `stdin` requests are intercepted and killed (not blocked-on).
2. Enforce a strict wall-clock timeout per call (default 120s).
3. Truncate combined stdout/stderr to the **bottom** 2000 characters before returning, with a leading `[…truncated N chars…]` marker if truncation occurred.
4. Apply "Bottom-Anchoring" — when assembling LLM prompts, the harness MUST pop the `global_rules` block and re-append it at the end of the context array on every turn so the constraint stays inside the model's recency window.

**Parity:**
- **Implementation Scope:** `src/adc_harness/sandbox.py`
- **Tests:** `tests/test_sandbox.py::test_stdin_request_is_killed`, `tests/test_sandbox.py::test_output_truncated_to_bottom_2000`

---

### [DataModel: ADCContract] <adc-harness-core-datamodel-01>
The top-level harness input. Models a single ADC contract specification loaded from YAML.

- `intent: str` — High-level prose statement of the contract's purpose (defaults to "")
- `global_rules: tuple[str, ...]` — Hard constraints that must be re-anchored into every LLM turn (defaults to `()`)
- `sequence: tuple[SequenceStep, ...]` — Ordered DAG of steps to evaluate (defaults to `()`)

**Functional Design Note:** Frozen dataclass with `slots=True`. Tuple-of-strings for rules and tuple-of-steps for sequence to preserve immutability. No Optional fields — empty tuples are the identity values.

**Parity:**
- **Implementation Scope:** `src/adc_harness/domain.py::ADCContract`
- **Tests:** `tests/test_domain.py::test_adc_contract_construction`

### [DataModel: SequenceStep] <adc-harness-core-datamodel-02>
A single ordered step in an `ADCContract.sequence`.

- `step_id: str` — Stable identifier (e.g., `"01_domain_adts_and_router"`)
- `description: str` — Prose description used as part of the LLM context
- `complexity: str` — One of `"planning"`, `"complex_logic"`, `"routine_coding"`; routes to a model tier via `DynamicModelRouter`
- `low_level_tools: tuple[str, ...]` — Tool names available to the worker for this step (e.g., `("read_file", "edit_hunk", "run_bash")`)
- `success_command: str` — Shell command whose exit-0 status proves the step's local invariant
- `expected_outputs: tuple[pathlib.Path, ...]` — File paths (relative to repo root) that this step MUST create or modify. Defaults to `()` (no presence check; backwards compatible). When non-empty, `CumulativeVerifier.verify` runs a per-step file-presence check BEFORE the `success_command` — each path must exist AND have an `mtime` strictly greater than the recorded `step_started_at` monotonic timestamp. This closes the Phase 8.3 loophole where steps with broad `success_command` (e.g., `pytest tests/ -q`) could trivially pass on artifacts created by earlier steps without doing any work themselves.
- `max_tokens: int` — Optional per-step override of the LLM client's `max_tokens` ceiling (Phase 8.5.1). Defaults to `0` (= "use the client default", currently 16000 for `AnthropicClient`). When `> 0`, the worker forwards it to `client.generate(context, tools, max_tokens=N)` for THIS step only. Use for steps known to need a wide single-turn output ceiling (multi-file code generation) without raising the global default. Pricing is per emitted token, so the override only costs more on calls that actually need the headroom. `from_yaml` defensively normalizes negative or non-int values back to `0`.
- `max_turns: int` — Optional per-step override of the `MorphismEvaluator.max_turns` ceiling (Phase 8.5.4). Defaults to `0` (= "use the worker default", currently `MAX_TURNS = 20`). When `> 0`, the worker uses it as the loop bound for THIS step only. Mirrors the `max_tokens` pattern. `from_yaml` defensively normalizes negative or non-int values back to `0`.

**Functional Design Note:** `expected_outputs=()`, `max_tokens=0`, and `max_turns=0` are identity values (no presence check / use client default / use worker default), preserving backwards compatibility with all pre-Phase-8.4 contracts. Tuple-of-`Path` keeps the field immutable and frozen.

**Parity:**
- **Implementation Scope:** `src/adc_harness/domain.py::SequenceStep`
- **Tests:**
  - `tests/test_domain.py::test_sequence_step_construction`
  - `tests/test_domain.py::test_sequence_step_expected_outputs_default_empty`
  - `tests/test_domain.py::test_sequence_step_round_trips_expected_outputs`
  - `tests/test_domain.py::test_sequence_step_max_tokens_default_zero`
  - `tests/test_domain.py::test_sequence_step_round_trips_max_tokens`
  - `tests/test_domain.py::test_sequence_step_max_tokens_negative_clamped_to_zero`
  - `tests/test_domain.py::test_sequence_step_max_turns_default_zero`
  - `tests/test_domain.py::test_sequence_step_round_trips_max_turns`
  - `tests/test_domain.py::test_sequence_step_max_turns_negative_clamped_to_zero`
  - `tests/test_worker.py::test_worker_forwards_step_max_tokens_to_client`
  - `tests/test_worker.py::test_worker_passes_none_when_step_has_no_override`
  - `tests/test_worker.py::test_worker_falls_back_when_legacy_client_lacks_max_tokens_kwarg`

### [DataModel: ProofSuccess] <adc-harness-core-datamodel-03>
Coproduct variant emitted when an evaluation produces a candidate implementation that satisfies the step's `success_command` and the cumulative intersection ledger.

- `git_sha: str` — The commit SHA recorded after the successful step (defaults to `""` only at construction time prior to the snapshot write; populated before the value is returned to the orchestrator)
- `step_id: str` — The `SequenceStep.step_id` this proof corresponds to
- `summary: str` — Human-readable one-line summary of what was implemented (defaults to "")

**Parity:**
- **Implementation Scope:** `src/adc_harness/domain.py::ProofSuccess`
- **Tests:** `tests/test_domain.py::test_proof_success_is_frozen`

### [DataModel: TypeMismatch] <adc-harness-core-datamodel-04>
Coproduct variant emitted when an evaluation's candidate implementation fails its `success_command` or breaks a previously-recorded intersection invariant. Triggers an atomic rollback in the orchestrator.

- `step_id: str` — The step that failed
- `trace: str` — Truncated execution trace (subject to `SandboxedEnvironment` bottom-2000 truncation rule)
- `failed_command: str` — The command whose non-zero exit produced the mismatch
- `turn_count: int` — Number of LLM turns expended on this step before mismatch (defaults to `0`)

**Parity:**
- **Implementation Scope:** `src/adc_harness/domain.py::TypeMismatch`
- **Tests:** `tests/test_domain.py::test_type_mismatch_carries_trace`

### [DataModel: Escalation] <adc-harness-core-datamodel-05>
Coproduct variant emitted when the worker explicitly yields control upward — either by invoking the `yield_to_architect` tool or by tripping a thrashing circuit-breaker. Halts the orchestrator immediately; the trace is bubbled up to the runtime's caller. When the runtime is invoked as a subprocess by the `HarnessManager` (the standard pattern, see `adc-harness-manager-004.md`), an `Escalation` causes the process to exit with code `140` and the manager triages the `reason` against `[Algorithm: EscalationTriage] <adc-harness-manager-algo-02>`.

- `step_id: str` — The step at which escalation occurred
- `reason: str` — One of: `"explicit_yield"`, `"thrashing_detected"`, `"timeout_exceeded"`, plus free-form detail
- `accumulated_trace: str` — Concatenation of all turn traces leading to the escalation, post bottom-truncation

**Parity:**
- **Implementation Scope:** `src/adc_harness/domain.py::Escalation`
- **Tests:** `tests/test_domain.py::test_escalation_halts_orchestrator`

### [DataModel: ComputationResult] <adc-harness-core-datamodel-06>
The Coproduct (Sum type) bounding every evaluation result.

```python
ComputationResult = Union[ProofSuccess, TypeMismatch, Escalation]
```

All consumers MUST dispatch via `match/case` and MUST cover all three variants. A wildcard `case _:` that does not `raise` is forbidden.

**Cross-Process Serialization:** This contract specifies `ComputationResult` as an in-process Python type. When the runtime is invoked as a subprocess by the `HarnessManager`, the Coproduct is conveyed via process exit code (`0` / `130` / `140`) and a JSON envelope on stdout. The exact JSON shape per variant — including the defensive `CompilerPanic` fourth state for non-canonical exit codes — is specified in `[Tool: invoke_adc_compiler] <adc-harness-manager-tool-01>`. This in-process contract is the source of truth for variant fields; the JSON shape mirrors it.

**Parity:**
- **Implementation Scope:** `src/adc_harness/domain.py::ComputationResult`
- **Tests:** `tests/test_domain.py::test_computation_result_union_membership`

---

### [Tool: DynamicModelRouter] <adc-harness-core-tool-01>
Maps a `SequenceStep.complexity` string to a concrete LLM client. Acts as the single point of model-tier selection so the rest of the harness remains model-agnostic.

**Interface:**
- `route(complexity: str) -> LLMClient` — Pure dispatch; raises `ValueError` only for unknown complexity strings
- Mapping (default policy):
  - `"planning"` → top-tier model (e.g., Claude Opus, used for orchestration-level decisions)
  - `"complex_logic"` → mid-tier model (e.g., Claude Sonnet, used for non-trivial implementation)
  - `"routine_coding"` → fast-tier model (e.g., Claude Haiku, used for boilerplate and ADT scaffolding)

**Behavior:**
- Construction takes a `mapping: dict[str, LLMClient]` parameter so tests can inject fakes.
- No hidden global state; no env-var reads at call time (env reads happen once at construction).

**Parity:**
- **Implementation Scope:** `src/adc_harness/router.py::DynamicModelRouter`
- **Tests:** `tests/test_router.py::test_route_returns_correct_client`, `tests/test_router.py::test_unknown_complexity_raises`

### [Tool: SandboxedEnvironment] <adc-harness-core-tool-02>
The single I/O boundary for all subprocess execution. Enforces the Paranoid I/O constraint.

**Interface:**
- `run(cmd: list[str], cwd: str, timeout_s: int = 120) -> SandboxResult` — Executes `cmd` in a PTY, returns a result dataclass `SandboxResult(exit_code: int, output: str, truncated: bool, killed_for_stdin: bool, duration_s: float)`.

**Behavior:**
1. Spawn child via `pty.openpty()` so the child sees a TTY and any read from `stdin` returns immediately closed (intercepted, not blocked).
2. Enforce `timeout_s` via `select.select` with deadline arithmetic; on expiry, send SIGTERM, then SIGKILL after a 2-second grace.
3. After capture, truncate combined output to the **last** 2000 characters. If truncation occurred, prepend `[…truncated N chars…]` to the returned string and set `truncated=True`.
4. NEVER pass through the parent's `stdin`. NEVER tee output to the parent terminal.
5. Scrub secret-shaped env names (`*_KEY`, `*_TOKEN`, `*_SECRET`, `*_PASSWORD`, plus an explicit known-bad list including `ANTHROPIC_API_KEY` and friends) from the child's env (Phase 8.5.1 Fix D). PATH, HOME, LANG/LC_*, UV_*, and `VIRTUAL_ENV` pass through.
6. **Workspace venv auto-activation (Phase 8.5.4):** when `<cwd>/.venv/bin/` exists, prepend it to PATH and set `VIRTUAL_ENV=<cwd>/.venv` in the child's env. This is the standard "activate the venv" semantic, applied as sandbox discipline so both worker tool calls and verifier `success_command` invocations see entrypoints (`python`, `pytest`) from the workspace venv before falling back to system PATH. `PYTHONHOME` is unset if present (defensive — PYTHONHOME defeats venv activation). When `.venv/bin/` is absent the env is unchanged. Keyed only on the well-known `.venv/bin/` directory layout shared by `python -m venv`, `uv venv`, and `virtualenv`; the harness layer remains Python-tooling-agnostic.

**Parity:**
- **Implementation Scope:** `src/adc_harness/sandbox.py::SandboxedEnvironment`, `src/adc_harness/sandbox.py::_activate_workspace_venv`
- **Tests:**
  - `tests/test_sandbox.py::test_stdin_request_is_killed`
  - `tests/test_sandbox.py::test_output_truncated_to_bottom_2000`
  - `tests/test_sandbox.py::test_timeout_terminates_child`
  - `tests/test_sandbox.py::test_exit_code_propagated`
  - `tests/test_sandbox.py::test_workspace_venv_activated_when_present`
  - `tests/test_sandbox.py::test_workspace_venv_skipped_when_absent`
  - `tests/test_sandbox.py::test_virtual_env_var_set_when_venv_present`
  - `tests/test_sandbox.py::test_activate_workspace_venv_unit`

### [Tool: WorkspaceManager] <adc-harness-core-tool-03>
The State Monad over the git working tree. Treats the filesystem as a Linear Type so failed evaluations cannot leak partial edits forward.

**Interface:**
- `snapshot() -> str` — Returns the current `HEAD` git SHA. Implemented as `git rev-parse HEAD` via `SandboxedEnvironment`.
- `rollback(sha: str) -> None` — Atomically restores the working tree: runs `git reset --hard <sha>` followed by `git clean -fd`. Raises `WorkspaceCorruptedError` if either step fails (this is a fatal harness condition; the orchestrator must abort).
- `commit(message: str) -> str` — Stages all changes and creates a commit; returns the new SHA. Used by the orchestrator after `ProofSuccess` to advance the linear-type cursor.

**Behavior:**
- Construction takes the absolute path to the repo root.
- All git invocations route through `SandboxedEnvironment` so they inherit timeout and stdin-killing protections.
- No file-watching, no inotify hooks — purely command-driven.

**Parity:**
- **Implementation Scope:** `src/adc_harness/state.py::WorkspaceManager`
- **Tests:**
  - `tests/test_state.py::test_snapshot_returns_head_sha`
  - `tests/test_state.py::test_rollback_restores_clean_tree`
  - `tests/test_state.py::test_rollback_clears_untracked_files`
  - `tests/test_state.py::test_commit_advances_head`

---

### [Algorithm: Snapshot Semantics] <adc-harness-core-algo-01>
`WorkspaceManager.snapshot()` returns a token-of-state — the current `HEAD` SHA. This token is the only legal input to a subsequent `rollback`.

```
snapshot() :=
  result = sandbox.run(["git", "rev-parse", "HEAD"], cwd=repo_root)
  if result.exit_code != 0:
    raise WorkspaceCorruptedError(result.output)
  return result.output.strip()
```

**Invariants:**
- `snapshot()` MUST be side-effect-free (no commits, no index writes).
- The returned SHA MUST be reachable from `HEAD` at the moment of the call.

**Parity:**
- **Implementation Scope:** `src/adc_harness/state.py::WorkspaceManager.snapshot`
- **Tests:** `tests/test_state.py::test_snapshot_is_pure`

### [Algorithm: Rollback Semantics] <adc-harness-core-algo-02>
`WorkspaceManager.rollback(sha)` is an atomic compound operation. Either both sub-steps succeed and the tree is exactly the state of `sha`, or the harness aborts.

```
rollback(sha) :=
  reset = sandbox.run(["git", "reset", "--hard", sha], cwd=repo_root)
  if reset.exit_code != 0:
    raise WorkspaceCorruptedError(f"git reset failed: {reset.output}")
  clean = sandbox.run(["git", "clean", "-fd"], cwd=repo_root)
  if clean.exit_code != 0:
    raise WorkspaceCorruptedError(f"git clean failed: {clean.output}")
```

**Invariants:**
- After `rollback(sha)` returns, `git status --porcelain` MUST be empty.
- After `rollback(sha)` returns, `git rev-parse HEAD` MUST equal `sha`.
- `rollback` MUST never partially apply; partial failure is a hard abort.

**Parity:**
- **Implementation Scope:** `src/adc_harness/state.py::WorkspaceManager.rollback`
- **Tests:** `tests/test_state.py::test_rollback_is_atomic`

### [Algorithm: Bottom-Truncation] <adc-harness-core-algo-03>
Output from any sandboxed command is reduced to the last 2000 characters. The bottom is preserved because compiler/test errors typically appear at the tail of output streams.

```
truncate_bottom(output: str, limit: int = 2000) -> tuple[str, bool]:
  if len(output) <= limit:
    return output, False
  dropped = len(output) - limit
  return f"[…truncated {dropped} chars…]\n" + output[-limit:], True
```

**Parity:**
- **Implementation Scope:** `src/adc_harness/sandbox.py::truncate_bottom`
- **Tests:** `tests/test_sandbox.py::test_truncate_bottom_keeps_tail`, `tests/test_sandbox.py::test_truncate_bottom_passthrough_under_limit`

---

### [TestScenario: ADTs Importable and Coproduct Closed] <adc-harness-core-test-01>
Validates step 01 success: the ADTs module loads and the Coproduct is well-formed.

**Acceptance Command:**
```
python -c 'from src.adc_harness.domain import ComputationResult; print("ADTs Valid")'
```

**Pass Criteria:** Exit code 0; stdout contains `ADTs Valid`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/domain.py`
- **Tests:** `tests/test_domain.py`

### [TestScenario: Sandbox Intercepts Hanging Stdin] <adc-harness-core-test-02>
Validates step 02 success. A child process that issues `input("password: ")` MUST NOT block the harness; the sandbox MUST kill it within `timeout_s`.

**Acceptance Command:**
```
pytest tests/test_sandbox.py
```

**Pass Criteria:**
- `test_stdin_request_is_killed` exits non-blocking within `2 * timeout_s`.
- `test_output_truncated_to_bottom_2000` confirms the last 2000 chars of a 100KB stream are preserved with the truncation marker prefix.

**Parity:**
- **Implementation Scope:** `src/adc_harness/sandbox.py`
- **Tests:** `tests/test_sandbox.py`

### [TestScenario: Workspace Linear-Type Discipline] <adc-harness-core-test-03>
Validates step 03 success. Snapshot/rollback round-trip restores a perfectly clean tree.

**Acceptance Command:**
```
pytest tests/test_state.py
```

**Pass Criteria:**
- After modifying tracked files and adding untracked files, `rollback(snapshot_sha)` produces an empty `git status --porcelain`.
- Calling `rollback` against a SHA that does not exist raises `WorkspaceCorruptedError`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/state.py`
- **Tests:** `tests/test_state.py`

### [TestScenario: Router Dispatches by Complexity] <adc-harness-core-test-04>
Validates the router selects the correct LLM client per complexity string.

**Acceptance Command:**
```
pytest tests/test_router.py
```

**Pass Criteria:**
- `route("planning")`, `route("complex_logic")`, `route("routine_coding")` each return their injected fake client.
- `route("unknown")` raises `ValueError`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/router.py`
- **Tests:** `tests/test_router.py`
