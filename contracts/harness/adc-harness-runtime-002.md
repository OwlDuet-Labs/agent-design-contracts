---
contract_id: "adc-harness-runtime-002"
title: "ADC Typed Harness — Runtime, Verifier, and Orchestrator"
author: "OwlDuet-Labs"
status: "proposed"
version: 1.0
created_date: "2026-04-25"
last_updated: "2026-04-25"
---

### [Rationale: Runtime Composition Rationale] <adc-harness-runtime-rationale-01>
Given the foundations specified in `adc-harness-core-001.md` (ADTs, sandbox, state monad, model router), this contract specifies the **runtime layer** that composes them into a deterministic execution engine.

The runtime layer answers four questions left open by the foundations:

1. **When is a worker stuck?** — The `detect_thrashing` algorithm measures Levenshtein similarity over the last three error traces. A worker that produces three near-identical failures has degenerated into a fixed point and MUST be promoted to `Escalation` rather than burning further turns.
2. **When is a step actually done?** — A `success_command` exit-zero is necessary but not sufficient. The `CumulativeVerifier` enforces Intersection Types: a step is "done" only when its own command AND every previously-recorded success command still pass. This rejects regressions that would otherwise propagate forward silently.
3. **How does an LLM evaluate one block?** — `MorphismEvaluator.evaluate_morphism(block)` is a recurrent loop bounded by the Coproduct. Each turn it Bottom-Anchors the global rules, dispatches the LLM, executes any tool calls through the sandbox, and resolves to one of three terminal states.
4. **How does the system as a whole make progress?** — `HarnessRuntime` walks the `ADCContract.sequence` as a linear DAG: snapshot → evaluate → match. `ProofSuccess` extends the invariant ledger; `TypeMismatch` triggers atomic rollback and re-injects the trace; `Escalation` halts and bubbles up to the runtime's caller (the `HarnessManager` agent specified in `adc-harness-manager-004.md`, which operates this Compiler as a single tool).

The composition gives a deterministic runtime: every leaf of the orchestration tree resolves to one of three statically-known states, and every state has a statically-known handler. There are no unhandled cases, no ambient state, and no failure modes outside the Coproduct.

**Process-Boundary Note:** When `HarnessRuntime.run` is invoked as a subprocess (the standard pattern for the `HarnessManager` Actor–Compiler split), it MUST exit with one of three canonical codes mapping 1:1 to the Coproduct:
- `0` → `ProofSuccess`
- `130` → `TypeMismatch`
- `140` → `Escalation`

Any other exit code is interpreted by the manager bridge as `CompilerPanic` (the Compiler itself crashed; not a typed result). This canonical mapping is specified in detail in `[Tool: invoke_adc_compiler] <adc-harness-manager-tool-01>` and MUST be the only exit-code surface the runtime emits.

### [Implementation: Runtime Architecture] <adc-harness-runtime-impl-01>
The runtime is implemented as four pure modules under `src/adc_harness/`, each consuming the foundations from contract 001 and exposing a narrow interface.

**Parity:**
- **Implementation Scope:** `src/adc_harness/`
  - `src/adc_harness/circuit_breakers.py` — thrashing detector + yield_to_architect tool schema (step 04)
  - `src/adc_harness/verifier.py` — CumulativeVerifier (step 05)
  - `src/adc_harness/worker.py` — MorphismEvaluator (step 06)
  - `src/adc_harness/runtime.py` — HarnessRuntime orchestrator (step 07)
- **Tests:**
  - `tests/test_breakers.py`
  - `tests/test_verifier.py`
  - `tests/test_worker.py`
  - `tests/test_runtime.py`

---

### [Algorithm: detect_thrashing] <adc-harness-runtime-algo-01>
Trajectory entropy detector. Returns `True` when the worker has produced three near-identical error traces in a row **AND** the worker's workspace content has not meaningfully changed across the last two turns (per the MinHash content-divergence signal) **AND** no write to the workspace has happened in the last three turns. This is the actual fixed-point degeneration that warrants `Escalation`.

**Phase 8.5.2–8.5.3 evolution.** The detector evolved from single-signal (error similarity only) → two-signal AND (errors + binary workspace stagnation, Phase 8.5.2) → three-signal AND with binary workspace stagnation + write-idleness (Phase 8.5.3). Each iteration tightened the false-positive surface but the *binary* workspace-hash signal remained the load-bearing stagnation measure, and that's what Phase 8.5.6 replaces.

**Phase 8.5.6 content-divergence signal — MinHash supersedes binary stagnation (rationale).** The Phase 8.5 v7 sweep surfaced **Bug 5**: the binary workspace-hash signal misfires on legitimate read-only diagnostic turns mid-block. Concrete fingerprint from `.adc/sweep-8-5/04-task-002/trace/.../run-*.jsonl` block `02_extend_with_core_logic`:

- turn 1: `workspace_unchanged turns_since_write=2` (Claude inspects step 1 outputs)
- turn 2: writes the required step 2 files
- turn 3-4: `workspace_unchanged turns_since_write=1, 2` (Claude diffs and verifies what was written)
- turn 5: `workspace_unchanged turns_since_write=3` → `thrashing_detected similarity=1.0` ← FALSE POSITIVE

Claude was making real forward progress: inspecting → writing → verifying → writing. The breaker fired anyway because the binary stagnation signal coincidentally aligned with the other two on a turn after a real write.

The fundamental issue: **binary `workspace_unchanged` ∧ error similarity does not measure whether Claude is exploring vs spinning.** A workspace can change every turn (Claude rewrites the same file 5 times with cosmetic shuffles = real thrashing) and the binary signal misses it. Or workspace can be unchanged (Claude is verifying what was written = productive) and the binary signal misfires.

**The MinHash signal.** Replace the binary stagnation signal with a content-divergence measurement. Walk all `.py` files under the workspace (excluding `.venv/`, `.git/`, `.adc/`, `__pycache__/`, etc.), line-shingle them, and compute a MinHash signature per turn. The pairwise Jaccard between consecutive turns' signatures lives in `[0.0, 1.0]`:
- `1.0` → byte-equivalent line content (Claude is producing the same implementation; real thrashing if sustained)
- `0.0` → totally disjoint content (Claude rewrote everything; obviously productive)
- intermediate (e.g. `0.6`) → Claude rewrote ~40% of the lines (productive iteration)

The new third signal becomes "the last 2 turn-over-turn Jaccards are both ≥ `MINHASH_JACCARD_THRESHOLD` (0.9)" — meaning Claude is producing essentially the same content as the prior turn for two turns in a row.

**Inputs:**
- `recent_errors: tuple[str, ...]` — Most recent error traces; only the last 3 are inspected.
- `recent_workspace_hashes: tuple[str, ...] | None` — Legacy binary workspace-hash signal (Phase 8.5.2). When `recent_minhash_jaccards` is supplied (the production path), this argument is **ignored** — the MinHash signal supersedes it. Retained in the signature for backwards compatibility with callers that haven't migrated to MinHash.
- `turns_since_last_write: int` (default `0`) — Phase 8.5.3 write-idleness signal. The number of consecutive turns since the worker last produced a write to the workspace.
- `recent_minhash_jaccards: tuple[float, ...] | None` (Phase 8.5.6, default `None`) — Pairwise MinHash Jaccard scores between consecutive turns. `recent_minhash_jaccards[-1]` is the Jaccard between the current turn's workspace and the prior turn's. When `None`, the algorithm falls back to the Phase 8.5.3 binary three-signal behavior — preserving backwards compatibility.

**Algorithm:**
```
def detect_thrashing(
    recent_errors: tuple[str, ...],
    recent_workspace_hashes: tuple[str, ...] | None = None,
    turns_since_last_write: int = 0,
    recent_minhash_jaccards: tuple[float, ...] | None = None,
) -> bool:
  if len(recent_errors) < 3:
    return False
  last3_errors = recent_errors[-3:]
  sim_ab = ratio(last3_errors[0], last3_errors[1])
  sim_bc = ratio(last3_errors[1], last3_errors[2])
  error_signal = sim_ab > 0.85 and sim_bc > 0.85
  if not error_signal:
    return False
  # Phase 8.5.6 path: MinHash content-divergence supersedes binary stagnation.
  if recent_minhash_jaccards is not None:
    if len(recent_minhash_jaccards) < 2:
      return False
    last_two = recent_minhash_jaccards[-2:]
    if any(j < 0.9 for j in last_two):
      return False
    if turns_since_last_write < 3:
      return False
    return True
  # Backwards-compat ladder (Phase 8.5.3 and earlier — see source for detail).
  ...
```

Where `ratio(a, b) = 1 - levenshtein(a, b) / max(len(a), len(b))`.

**Thresholds:**
- `THRASHING_THRESHOLD = 0.85` — error-similarity threshold. Empirically real progress changes at least ~15% of the trace text (line numbers, error positions, message wording).
- `MINHASH_JACCARD_THRESHOLD = 0.9` — content-divergence threshold. Jaccard ≥ 0.9 means 90%+ of the line shingles overlap with the prior turn — Claude is producing essentially the same code. Below this threshold there is meaningful content novelty turn-over-turn.

**MinHash mechanism.** `compute_workspace_minhash(workspace, num_perm=128)` (in `state.py`) walks all `.py` files under the workspace (sorted, excluding `.venv/`, `.git/`, `.adc/`, `__pycache__/`, `node_modules/`, `.pytest_cache/`, `.mypy_cache/`, `.ruff_cache/`, `venv/`, `env/`). For each file: read text (best-effort UTF-8; binary/decode errors skipped), split into lines, strip whitespace, drop empty lines, encode each surviving line as bytes, update the MinHash. `num_perm=128` is the datasketch default (~0.07 Jaccard estimation error). Empty workspaces return an empty MinHash whose self-Jaccard is 1.0; this is "no Python content" which the detector handles via the other signals.

**`turns_since_last_write` bookkeeping** (in `MorphismEvaluator._evaluate`): captured pre-block as the baseline workspace hash. Each turn after the post-state hash is computed: if non-empty current and prior hashes differ → reset counter to 0 (write happened); if equal → increment (no write); if either hash is empty → leave counter unchanged (observability gap, conservative).

**MinHash bookkeeping** (in `MorphismEvaluator._evaluate`, Phase 8.5.6): the pre-block baseline MinHash is computed before the loop. Each turn after tool dispatch + verification, the post-state MinHash is computed and the Jaccard against the prior turn's MinHash is appended to `recent_minhash_jaccards`. Detector failure (any exception from `MinHash.jaccard`) yields `0.0` (treated as "no overlap" → conservatively does NOT contribute to stagnation).

**Why MinHash supersedes rather than ANDs with binary stagnation.** Logically, requiring BOTH (binary workspace unchanged AND high MinHash Jaccard) is strictly stricter. But binary workspace unchanged false-fires on productive verification (the v7 Bug 5 fingerprint), and adding it as a required gate would re-introduce that false-fire in cases where Claude has the workspace bytes stable across diagnostic turns. The MinHash signal alone, combined with write-idleness, is the right cut.

**Edge Cases:**
- Fewer than 3 errors → `False` (insufficient evidence).
- Fewer than 2 Jaccards in `recent_minhash_jaccards` when supplied → `False` (insufficient cross-turn data).
- Any of the last 2 Jaccards < 0.9 → `False` (Claude is producing different content).
- `turns_since_last_write < 3` → `False` (verification loop, not thrashing).
- Empty error strings → treated as identical (ratio = 1.0); 3 empty errors in a row implies the success_command silently succeeded and was misclassified — caller MUST audit.
- `recent_minhash_jaccards is None` → fall back to Phase 8.5.3 binary three-signal behavior.

**Companion event.** `MorphismEvaluator` emits a `WorkspaceUnchanged` `TraceEvent` (see `adc-harness-tracing-007.md` `[DataModel: TraceEvent]`) whenever consecutive turns produce identical workspace hashes. The event carries `turns_since_write` AND `minhash_jaccard` so a benchmark consumer can see all three signals independent of the breaker firing — useful when the MinHash Jaccard is low (Claude is iterating) but the binary hash happens to match (verification cycle).

**Parity:**
- **Implementation Scope:** `src/adc_harness/circuit_breakers.py::detect_thrashing`, `src/adc_harness/state.py::compute_workspace_hash`, `src/adc_harness/state.py::compute_workspace_minhash`, `src/adc_harness/worker.py` (loop wiring + `turns_since_last_write` + MinHash bookkeeping + `WorkspaceUnchanged` emission)
- **Tests:**
  - `tests/test_breakers.py::test_thrashing_detected_on_identical_errors`
  - `tests/test_breakers.py::test_no_thrashing_below_threshold`
  - `tests/test_breakers.py::test_no_thrashing_under_three_samples`
  - `tests/test_breakers.py::test_detect_thrashing_requires_both_signals`
  - `tests/test_breakers.py::test_thrashing_false_when_workspace_changes_even_if_errors_similar`
  - `tests/test_breakers.py::test_thrashing_true_when_both_signals_fire`
  - `tests/test_breakers.py::test_thrashing_backwards_compat_when_hashes_none`
  - `tests/test_breakers.py::test_thrashing_does_not_fire_when_recent_write_exists`
  - `tests/test_breakers.py::test_thrashing_fires_only_after_three_turns_without_write`
  - `tests/test_breakers.py::test_thrashing_backwards_compat_when_turns_since_write_default`
  - `tests/test_breakers.py::test_minhash_threshold_is_documented`
  - `tests/test_breakers.py::test_thrashing_does_not_fire_when_minhash_jaccard_low`
  - `tests/test_breakers.py::test_thrashing_fires_when_all_three_signals_align_with_minhash`
  - `tests/test_breakers.py::test_thrashing_holds_back_on_diagnostic_turns_with_jaccard_one_under_three_writes`
  - `tests/test_breakers.py::test_thrashing_backwards_compat_when_no_minhash_provided`
  - `tests/test_breakers.py::test_thrashing_minhash_path_requires_two_jaccards`
  - `tests/test_state.py::test_compute_workspace_hash_changes_on_file_write`
  - `tests/test_state.py::test_compute_workspace_hash_stable_when_unchanged`
  - `tests/test_state.py::test_compute_workspace_minhash_empty_returns_empty`
  - `tests/test_state.py::test_compute_workspace_minhash_identical_files_jaccard_one`
  - `tests/test_state.py::test_compute_workspace_minhash_disjoint_files_jaccard_zero`
  - `tests/test_state.py::test_compute_workspace_minhash_excludes_venv_and_git`
  - `tests/test_state.py::test_compute_workspace_minhash_partial_overlap_intermediate_jaccard`
  - `tests/test_worker.py::test_evaluator_passes_workspace_hashes_to_thrashing_detector`
  - `tests/test_worker.py::test_worker_tracks_turns_since_write_per_block`
  - `tests/test_worker.py::test_turns_since_write_resets_on_workspace_change`
  - `tests/test_worker.py::test_turns_since_write_increments_on_unchanged_workspace`
  - `tests/test_worker.py::test_worker_passes_minhash_jaccards_to_thrashing_detector`
  - `tests/test_worker.py::test_worker_tracks_minhash_jaccards_across_turns`
  - `tests/test_worker.py::test_worker_emits_minhash_jaccard_on_workspace_unchanged_event`

### [Tool: yield_to_architect] <adc-harness-runtime-tool-01>
A tool exposed to the LLM worker that lets it explicitly emit the `Escalation` Coproduct variant. When the model recognizes the task is under-specified or out-of-scope, calling this tool is the typed alternative to looping on bad attempts. The tool name retains the legacy `_to_architect` suffix; the actual recipient of the escalation is the `HarnessManager` agent (see `adc-harness-manager-004.md`), which triages the reason and either mutates the contract or surfaces to a human.

**JSON Schema:**
```json
{
  "name": "yield_to_architect",
  "description": "Halt the current step and surface a structured explanation to the HarnessManager. Use when the task is under-specified, contradicts a constraint, or requires human judgment.",
  "input_schema": {
    "type": "object",
    "properties": {
      "reason": {
        "type": "string",
        "enum": ["under_specified", "constraint_conflict", "out_of_scope", "needs_human_review"]
      },
      "detail": {
        "type": "string",
        "description": "Free-form explanation of why progress is not possible. Will be included in the accumulated_trace bubbled up."
      },
      "suggested_remediation": {
        "type": "string",
        "description": "Optional concrete suggestion for the Architect (e.g., 'tighten the success_command to specify expected stdout')."
      }
    },
    "required": ["reason", "detail"]
  }
}
```

**Behavior:** When the worker calls this tool, `MorphismEvaluator` MUST immediately exit its loop and return `Escalation(step_id=..., reason=f"explicit_yield:{reason}", accumulated_trace=detail + ...)`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/circuit_breakers.py::YIELD_TO_ARCHITECT_SCHEMA`, `src/adc_harness/worker.py` (handler dispatch)
- **Tests:** `tests/test_breakers.py::test_yield_schema_validates`, `tests/test_worker.py::test_explicit_yield_returns_escalation`

---

### [Algorithm: CumulativeVerifier] <adc-harness-runtime-algo-02>
Implements Intersection Types over the harness execution. Maintains a ledger of all success commands that have previously passed; verifying step *N* runs (a) a per-step file-presence pre-check, then (b) `step.success_command`, then (c) re-runs *every* prior ledger command. A failure at any layer promotes the result to a failed `VerifierOutcome`.

**State:**
- `ledger: list[tuple[str, str]]` — Ordered list of `(step_id, success_command)` tuples for all steps verified so far.

**Inputs:**
- `step: SequenceStep` — the step being verified.
- `step_started_at: float` — wall-clock timestamp (`time.time()`) captured by the orchestrator immediately before the worker begins the step. Used as the freshness threshold for the file-presence check. **Must be wall-clock**, not `time.monotonic()`, because filesystem `st_mtime` is wall-clock and the comparison `mtime > step_started_at` is otherwise a category error (the two clocks have unrelated origins). Defaults to `0.0` so old call sites without the timestamp degrade to "any pre-existing file is fresh enough" (preserving backwards compatibility for tests that do not pass the field).

**Operations (Intersection-Type discipline; ALL three layers must pass):**
```
def verify(step: SequenceStep, step_started_at: float = 0.0) -> VerifierOutcome:
  # 0. Per-step file-presence pre-check (cheap, deterministic, no subprocess).
  #    Skipped when expected_outputs is empty (backwards compatible).
  if step.expected_outputs:
    missing_or_stale = []
    for rel_path in step.expected_outputs:
      abs_path = (Path(repo_root) / rel_path).resolve()
      if not abs_path.exists():
        missing_or_stale.append(f"missing: {rel_path}")
        continue
      if abs_path.stat().st_mtime <= step_started_at:
        missing_or_stale.append(f"stale (mtime <= step_started_at): {rel_path}")
    if missing_or_stale:
      return VerifierOutcome(
          passed=False,
          failed_step_id=step.step_id,
          trace="expected_outputs check failed:\n" + "\n".join(missing_or_stale),
      )
  # 1. Local invariant — the step's own success_command.
  local = sandbox.run(shlex.split(step.success_command), cwd=repo_root)
  if local.exit_code != 0:
    return VerifierOutcome(passed=False, failed_step_id=step.step_id, trace=local.output)
  # 2. Intersection: every prior invariant must STILL hold.
  for prior_id, prior_cmd in self.ledger:
    prior = sandbox.run(shlex.split(prior_cmd), cwd=repo_root)
    if prior.exit_code != 0:
      return VerifierOutcome(passed=False, failed_step_id=prior_id, trace=prior.output)
  # 3. Extend ledger only after full intersection passes.
  self.ledger.append((step.step_id, step.success_command))
  return VerifierOutcome(passed=True, failed_step_id="", trace="")
```

**Why intersection ordering matters:**
- File-presence FIRST: cheapest deterministic gate; rejects "the step did no work" trivially. This is the structural guard against the Phase 8.3 loophole where a broad `success_command` (e.g., `pytest tests/ -q`) trivially passed on artifacts created by earlier steps without the current step doing anything.
- Local command short-circuits the common case (the new step's behavior is what's broken).
- Re-running priors catches the rarer-but-deadlier case: the new step's diff broke an old invariant.
- Ledger extension happens *after* full intersection passes, so a regression cannot pollute future verifications.

**Backwards Compatibility:** When `step.expected_outputs == ()`, layer 0 is a no-op and the algorithm reduces exactly to the v1 behavior. All pre-Phase-8.4 contracts (and tests calling `verify(step)` without `step_started_at`) continue to work unchanged.

**Parity:**
- **Implementation Scope:** `src/adc_harness/verifier.py::CumulativeVerifier`
- **Tests:**
  - `tests/test_verifier.py::test_verify_passes_when_all_invariants_hold`
  - `tests/test_verifier.py::test_verify_fails_on_local_command`
  - `tests/test_verifier.py::test_verify_fails_when_prior_invariant_regresses`
  - `tests/test_verifier.py::test_ledger_not_extended_on_failure`
  - `tests/test_verifier.py::test_presence_check_passes_when_outputs_exist_and_fresh`
  - `tests/test_verifier.py::test_presence_check_fails_when_output_missing`
  - `tests/test_verifier.py::test_presence_check_fails_when_output_stale`
  - `tests/test_verifier.py::test_presence_check_skipped_when_expected_outputs_empty`
  - `tests/test_verifier.py::test_intersection_still_runs_after_presence_passes`

### [DataModel: VerifierOutcome] <adc-harness-runtime-datamodel-01>
Result type returned by `CumulativeVerifier.verify`.

- `passed: bool` — `True` iff local + all prior invariants pass
- `failed_step_id: str` — Identifier of the step whose invariant failed (defaults to `""`)
- `trace: str` — Truncated execution trace from the failing command (defaults to `""`)

**Functional Design Note:** Frozen dataclass; `failed_step_id` and `trace` are empty strings (not Optional) when `passed=True`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/verifier.py::VerifierOutcome`
- **Tests:** `tests/test_verifier.py::test_outcome_is_frozen`

---

### [Agent: MorphismEvaluator] <adc-harness-runtime-agent-01>
The agent that turns one `SequenceStep` into a `ComputationResult`. A morphism in the type-theoretic sense: it maps one block (input type) to one inhabitant (output proof).

**Persona:** Disciplined implementer. Operates one step at a time. Never speculates beyond the current block. Treats `global_rules` as inviolable.

**Thinking Process:**

```
def evaluate_morphism(block: SequenceStep, contract: ADCContract) -> ComputationResult:
  client = router.route(block.complexity)
  context = build_initial_context(block, contract)
  recent_errors: list[str] = []

  # Phase 8.5.4: per-step override wins; default 20.
  effective_max_turns = block.max_turns if block.max_turns > 0 else MAX_TURNS

  # Phase 8.5.8c: pre-turn verifier short-circuit. A step whose declared
  # expected_outputs ALL exist on disk before any LLM turn runs is a
  # candidate for immediate resolution: if the verifier passes (with
  # freshness check disabled — pre-turn we cannot demand mtime > now),
  # return ProofSuccess in zero turns. This is the refinement
  # baseline-preservation-gate case (parent workspace pre-populates the
  # files; gate's job is just to confirm the parent's tests still pass).
  # Without this short-circuit the worker spends LLM turns on a satisfied
  # gate, then thrashes (model issues redundant ls / verify commands until
  # the breaker fires). Steps with no expected_outputs are NOT eligible —
  # this is opt-in via the existing Phase 8.4 expected_outputs contract.
  if eligible_for_pre_turn_shortcut(block, repo_root):
    pre = verifier.verify(block, step_started_at=0.0)
    if pre.passed:
      sha = workspace.commit(f"adc-harness: {block.step_id}")
      return ProofSuccess(
        git_sha=sha, step_id=block.step_id,
        summary="pre_turn_verifier_passed",
      )

  for turn in range(effective_max_turns):
    # Bottom-Anchoring: pop and re-append global_rules so they sit in the recency window
    context = bottom_anchor_global_rules(context, contract.global_rules)

    response = client.generate(context, tools=[YIELD_TO_ARCHITECT_SCHEMA, *block.low_level_tools])

    # Coproduct dispatch on the model's tool calls
    for call in response.tool_calls:
      if call.name == "yield_to_architect":
        return Escalation(
          step_id=block.step_id,
          reason=f"explicit_yield:{call.input['reason']}",
          accumulated_trace=concat_traces(recent_errors, call.input["detail"]),
        )
      result = sandbox.run(call.to_command(), cwd=repo_root)
      context.append(format_tool_result(call, result))
      if result.exit_code != 0:
        recent_errors.append(result.output)

    # Verify against intersection ledger
    outcome = verifier.verify(block)
    if outcome.passed:
      sha = workspace.commit(f"adc-harness: {block.step_id}")
      return ProofSuccess(git_sha=sha, step_id=block.step_id, summary=response.summary)

    recent_errors.append(outcome.trace)
    if detect_thrashing(tuple(recent_errors)):
      return Escalation(
        step_id=block.step_id,
        reason="thrashing_detected",
        accumulated_trace=concat_traces(recent_errors[-3:], ""),
      )

    context.append(format_failure_for_next_turn(outcome))

  # Exhausted effective_max_turns without resolution: typed mismatch, not an exception
  return TypeMismatch(
    step_id=block.step_id,
    trace=concat_traces(recent_errors[-3:], ""),
    failed_command=block.success_command,
    turn_count=effective_max_turns,
  )
```

**Invariants:**
- The function MUST return a value of type `ComputationResult`. It MUST NOT raise across this boundary; internal exceptions MUST be caught and converted to `TypeMismatch` or `Escalation`.
- `bottom_anchor_global_rules` MUST be called every turn — never cached, never skipped.
- The loop is bounded by `effective_max_turns = block.max_turns or self.max_turns` (Phase 8.5.4). The class-level default is `MAX_TURNS = 20` (was 12 prior to Phase 8.5.4 — the v5 sweep showed productive coding work consistently needing 14-18 turns). Exhaustion is a typed mismatch, not an infinite loop. The three-signal thrashing detector (`detect_thrashing`) is the bound that matters for runaway loops; `MAX_TURNS` is a backstop for productive-but-slow runs.
- Per-step override: `SequenceStep.max_turns > 0` wins over the worker's class-level default. `0` (the SequenceStep default) means "use the worker default". Mirrors the `max_tokens` per-step pattern.
- **Loop termination on verifier pass (Phase 8.5.8c):** Two distinct exit paths now resolve a step to `ProofSuccess`:
  1. **Pre-turn short-circuit:** If `eligible_for_pre_turn_shortcut(block, repo_root)` is True (i.e. `block.expected_outputs` is non-empty AND every declared output already exists on disk) AND the verifier passes with `step_started_at=0.0` (freshness check disabled — pre-turn cannot demand mtime > now), return `ProofSuccess` in **zero LLM turns**, with `summary="pre_turn_verifier_passed"`. This handles the refinement baseline-preservation-gate case.
  2. **In-loop verifier pass:** After every turn's tool dispatch, the verifier runs with the captured `self.step_started_at` (freshness enforced). A `passed=True` outcome IMMEDIATELY resolves to `ProofSuccess` — the loop does NOT continue to the next turn after a pass. (This invariant was always true in the implementation but was previously implicit in the contract; making it explicit so any future refactor preserves it.)
  - Eligibility for the pre-turn short-circuit is opt-in via `expected_outputs`. Steps with no declared outputs continue to dispatch the LLM normally on turn 0 (preserves greenfield test-fake behavior with `success_command="true"` etc.).

**Parity:**
- **Implementation Scope:** `src/adc_harness/worker.py::MorphismEvaluator.evaluate_morphism`
- **Tests:**
  - `tests/test_worker.py::test_evaluate_returns_proof_success_on_pass`
  - `tests/test_worker.py::test_evaluate_returns_type_mismatch_on_max_turns`
  - `tests/test_worker.py::test_evaluate_returns_escalation_on_thrashing`
  - `tests/test_worker.py::test_explicit_yield_returns_escalation`
  - `tests/test_worker.py::test_global_rules_re_anchored_each_turn`
  - `tests/test_worker.py::test_default_max_turns_is_20`
  - `tests/test_worker.py::test_max_turns_per_step_override`
  - `tests/test_worker.py::test_evaluator_resolves_proof_success_immediately_on_pre_turn_verifier_pass` (Phase 8.5.8c)
  - `tests/test_worker.py::test_evaluator_does_not_short_circuit_when_expected_output_missing` (Phase 8.5.8c)
  - `tests/test_worker.py::test_evaluator_does_not_short_circuit_when_step_has_no_expected_outputs` (Phase 8.5.8c)
  - `tests/test_worker.py::test_eligible_for_pre_turn_shortcut_predicate` (Phase 8.5.8c)
  - `tests/test_worker.py::test_evaluator_short_circuit_extends_verifier_ledger` (Phase 8.5.8c)

### [Algorithm: Bottom-Anchoring of Global Rules] <adc-harness-runtime-algo-03>
Long contexts attenuate early constraints. Bottom-Anchoring guarantees the inviolable `global_rules` block sits inside the model's recency window every turn, regardless of how many tool-result messages have accumulated.

```
def bottom_anchor_global_rules(context: list[Message], rules: tuple[str, ...]) -> list[Message]:
  rules_message = Message(role="system", content=format_global_rules_block(rules))
  # Drop any prior copy of the rules message
  filtered = [m for m in context if not is_global_rules_message(m)]
  # Re-append at the tail
  filtered.append(rules_message)
  return filtered
```

**Invariants:**
- Exactly one global-rules message MUST exist in the returned context.
- It MUST be the last message in the context.

**Parity:**
- **Implementation Scope:** `src/adc_harness/worker.py::bottom_anchor_global_rules`
- **Tests:** `tests/test_worker.py::test_bottom_anchor_idempotent`, `tests/test_worker.py::test_bottom_anchor_places_rules_last`

---

### [Agent: HarnessRuntime] <adc-harness-runtime-agent-02>
The top-level orchestrator. Walks the `ADCContract.sequence` as a synchronous DAG, dispatching each block to `MorphismEvaluator` and consuming the returned `ComputationResult` via `match/case`.

**Persona:** Stateful but disciplined. Owns the `WorkspaceManager` and `CumulativeVerifier` for the duration of one contract execution. Never proceeds past a `TypeMismatch` without first restoring linear-type discipline (rollback). Never proceeds past an `Escalation` at all.

**Thinking Process:**

```
def run(contract: ADCContract) -> RuntimeReport:
  results: list[ComputationResult] = []

  for block in contract.sequence:
    snapshot_sha = workspace.snapshot()
    result = worker.evaluate_morphism(block, contract)

    match result:
      case ProofSuccess(git_sha=sha, step_id=sid):
        # Linear cursor advances; intersection ledger already extended by verifier
        results.append(result)
        log_proof(sid, sha)

      case TypeMismatch(step_id=sid, trace=trace, failed_command=cmd, turn_count=tc):
        # Atomic restoration of the linear type
        workspace.rollback(snapshot_sha)
        results.append(result)
        log_mismatch(sid, trace, cmd, tc)
        # Halt the contract; mismatch on a sequence step is non-recoverable here
        return RuntimeReport(status="halted_on_mismatch", results=tuple(results))

      case Escalation(step_id=sid, reason=reason, accumulated_trace=trace):
        # Halt and bubble to the runtime's caller (HarnessManager when invoked
        # as a subprocess). Process exits with code 140 — see contract 004.
        workspace.rollback(snapshot_sha)
        results.append(result)
        log_escalation(sid, reason, trace)
        return RuntimeReport(status="escalated", results=tuple(results))

  return RuntimeReport(status="complete", results=tuple(results))
```

**Invariants:**
- Every iteration MUST begin with `workspace.snapshot()` and MUST end either with a successful commit (handled inside `MorphismEvaluator` after `ProofSuccess`) or with `workspace.rollback(snapshot_sha)` (on `TypeMismatch` or `Escalation`).
- The `match` MUST cover all three Coproduct variants. There is no `case _:` fallthrough.
- The orchestrator MUST NOT continue past `Escalation`; the trace bubbles up unmodified.
- The orchestrator MUST NOT continue past `TypeMismatch` in v1 (future versions may permit retry policies; v1 is strictly halt-on-failure).

**Parity:**
- **Implementation Scope:** `src/adc_harness/runtime.py::HarnessRuntime.run`
- **Tests:**
  - `tests/test_runtime.py::test_proof_success_advances_sequence`
  - `tests/test_runtime.py::test_type_mismatch_triggers_rollback_and_halts`
  - `tests/test_runtime.py::test_escalation_halts_and_bubbles_trace`
  - `tests/test_runtime.py::test_match_is_exhaustive`
  - `tests/test_runtime.py::test_snapshot_taken_per_iteration`

### [DataModel: RuntimeReport] <adc-harness-runtime-datamodel-02>
Final output of `HarnessRuntime.run`.

- `status: str` — One of `"complete"`, `"halted_on_mismatch"`, `"escalated"`
- `results: tuple[ComputationResult, ...]` — Ordered tuple of per-step Coproduct outcomes
- `final_sha: str` — Git SHA at termination (defaults to `""` if rolled back to pre-run state)

**Parity:**
- **Implementation Scope:** `src/adc_harness/runtime.py::RuntimeReport`
- **Tests:** `tests/test_runtime.py::test_report_records_all_outcomes`

---

### [TestScenario: Circuit-Breakers Functional] <adc-harness-runtime-test-01>
Validates step 04 success.

**Acceptance Command:**
```
pytest tests/test_breakers.py
```

**Pass Criteria:**
- `detect_thrashing` returns `True` for three traces with pairwise similarity > 0.85.
- `detect_thrashing` returns `False` when fewer than 3 traces are present.
- `YIELD_TO_ARCHITECT_SCHEMA` validates a well-formed input and rejects missing `reason`/`detail`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/circuit_breakers.py`
- **Tests:** `tests/test_breakers.py`

### [TestScenario: Intersection Verifier Functional] <adc-harness-runtime-test-02>
Validates step 05 success.

**Acceptance Command:**
```
pytest tests/test_verifier.py
```

**Pass Criteria:**
- A step whose local command passes AND whose prior ledger commands all still pass produces `VerifierOutcome(passed=True)` and extends the ledger.
- A step whose local command fails produces `VerifierOutcome(passed=False, failed_step_id=<this>)` and does NOT extend the ledger.
- A step whose local command passes but a prior invariant regresses produces `VerifierOutcome(passed=False, failed_step_id=<prior>)` and does NOT extend the ledger.

**Parity:**
- **Implementation Scope:** `src/adc_harness/verifier.py`
- **Tests:** `tests/test_verifier.py`

### [TestScenario: Morphism Evaluator Resolves to Coproduct] <adc-harness-runtime-test-03>
Validates step 06 success.

**Acceptance Command:**
```
pytest tests/test_worker.py
```

**Pass Criteria:**
- Given a fake LLM client that produces a passing implementation on turn 1, `evaluate_morphism` returns `ProofSuccess`.
- Given a fake client that loops on identical errors, `evaluate_morphism` returns `Escalation(reason="thrashing_detected")` within 3 turns.
- Given a fake client that exhausts `effective_max_turns` without success, `evaluate_morphism` returns `TypeMismatch(turn_count=effective_max_turns)`.
- Given a fake client that calls `yield_to_architect`, `evaluate_morphism` returns `Escalation(reason="explicit_yield:...")`.
- The global-rules message appears exactly once and is the last message in the assembled context on every turn.

**Parity:**
- **Implementation Scope:** `src/adc_harness/worker.py`
- **Tests:** `tests/test_worker.py`

### [Tool: Runtime CLI Entry] <adc-harness-runtime-tool-02>
The subprocess entry point for the harness Compiler. Exposes `python -m adc_harness.runtime` for invocation by the `HarnessManager` bridge specified in `[Tool: invoke_adc_compiler] <adc-harness-manager-tool-01>`.

**Interface:**
- Argv: `python -m adc_harness.runtime --contract <contract_path>` where `<contract_path>` is an absolute path to an ADC contract file (the YAML form per `docs/adc-harness.yaml`, or any file the loader can deserialize into `[DataModel: ADCContract] <adc-harness-core-datamodel-01>`).
- Stdin: closed (`/dev/null`) — the bridge supplies no interactive input.
- Stdout: a single JSON envelope `{"status": "...", "final_sha": "...", "results": [...]}` mirroring `RuntimeReport`. Bottom-truncated to 8KB.
- Stderr: free-form diagnostic text. Bottom-truncated to 2KB by the bridge on capture.
- Exit code: one of three canonical values:
  - `0` — `RuntimeReport.status == "complete"` (every step yielded `ProofSuccess`)
  - `130` — `RuntimeReport.status == "halted_on_mismatch"` (one step yielded `TypeMismatch`)
  - `140` — `RuntimeReport.status == "escalated"` (one step yielded `Escalation`)

**Behavior Constraints:**
- The CLI MUST NOT exit with any code outside `{0, 130, 140}` under normal operation. Internal exceptions that escape `HarnessRuntime.run` MUST be caught at the CLI boundary and re-raised only after writing a diagnostic to stderr; the resulting non-canonical exit code is a `CompilerPanic` from the manager's perspective and is the correct signal for the bug-class "Compiler crashed."
- The CLI MUST load the contract via `ADCContract.from_yaml(contract_path)` and MUST construct `HarnessRuntime` with default `WorkspaceManager`/`SandboxedEnvironment`/`CumulativeVerifier` instances rooted at the current working directory.
- The CLI MUST NOT read environment variables for behavior beyond what is already documented in `[Tool: DynamicModelRouter] <adc-harness-core-tool-01>`. New env-var-driven behavior would re-introduce ambient state.

**Parity:**
- **Implementation Scope:** `src/adc_harness/runtime.py::cli_main`, `src/adc_harness/__main__.py` (delegating shim)
- **Tests:**
  - `tests/test_runtime.py::test_cli_exit_zero_on_complete`
  - `tests/test_runtime.py::test_cli_exit_130_on_mismatch`
  - `tests/test_runtime.py::test_cli_exit_140_on_escalation`
  - `tests/test_runtime.py::test_cli_emits_runtime_report_json_to_stdout`

### [TestScenario: Per-Step File Presence] <adc-harness-runtime-test-05>
Validates the per-step file-presence pre-check that closes the Phase 8.3 "no-op step" loophole.

**Acceptance Command:**
```
pytest tests/test_verifier.py
```

**Pass Criteria:**
- A step with non-empty `expected_outputs` whose declared paths exist AND whose `mtime > step_started_at` passes the pre-check; the algorithm proceeds to the local `success_command`.
- A step whose declared output is MISSING returns `VerifierOutcome(passed=False, failed_step_id=<this>)` with a trace listing the missing path. The local `success_command` is NOT invoked (cheap pre-check short-circuits).
- A step whose declared output exists but has `mtime <= step_started_at` (i.e. a pre-existing stale artifact) returns `VerifierOutcome(passed=False, failed_step_id=<this>)` with a trace identifying the stale path.
- A step with `expected_outputs=()` (the empty default) skips the pre-check entirely; the algorithm runs unchanged from its v1 form (backwards compatibility).
- After the pre-check passes, the existing intersection-type loop (local + all prior commands) runs as before — both layers must pass for `passed=True`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/verifier.py::CumulativeVerifier.verify`
- **Tests:** `tests/test_verifier.py` (presence-check tests added in Phase 8.4)

### [TestScenario: Runtime Orchestrator Sequential and Atomic] <adc-harness-runtime-test-04>
Validates step 07 success.

**Acceptance Command:**
```
pytest tests/test_runtime.py
```

**Pass Criteria:**
- A 3-step contract where every step yields `ProofSuccess` produces `RuntimeReport(status="complete")` with three results in order.
- A contract whose middle step yields `TypeMismatch` triggers `workspace.rollback` to the iteration's snapshot SHA and returns `status="halted_on_mismatch"`; subsequent steps are NOT executed.
- A contract whose first step yields `Escalation` returns `status="escalated"` with `accumulated_trace` preserved.
- The match statement on `ComputationResult` is exhaustive — a static check (via `[Tool: MatchExhaustivenessChecker] <adc-harness-runtime-tool-03>`) confirms no `case _:` exists in `runtime.py`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/runtime.py`
- **Tests:** `tests/test_runtime.py`

---

### [DataModel: ExhaustivenessViolation] <adc-harness-runtime-datamodel-03>
A single violation record produced by `[Tool: MatchExhaustivenessChecker] <adc-harness-runtime-tool-03>`. Identifies one `match` statement whose arms fail to cover every Coproduct variant of the named sum type.

- `file_path: pathlib.Path` — Absolute path to the source file containing the offending `match` statement
- `lineno: int` — 1-based line number of the `match` keyword
- `missing_variants: tuple[str, ...]` — Names of Coproduct variants that have no `case` arm AND no `case _:` wildcard
- `match_subject: str` — The textual subject of the `match` (e.g., `"result"`, `"self.compute()"`)

**Functional Design Note:** Frozen dataclass with `slots=True`. Tuple (not list) for `missing_variants` to preserve immutability. Empty tuple is impossible by construction — a violation with zero missing variants is not a violation and MUST NOT be emitted.

**Parity:**
- **Implementation Scope:** `src/adc_harness/_test_utils/match_check.py::ExhaustivenessViolation`
- **Tests:** `tests/_test_utils/test_match_check.py::test_violation_is_frozen`

### [Tool: MatchExhaustivenessChecker] <adc-harness-runtime-tool-03>
Static AST walker that scans Python source for `match` statements whose subject is annotated as a named Coproduct (`ComputationResult` by default) and asserts every Coproduct variant appears as a `case` arm OR a `case _:` wildcard exists. Used by `tests/test_runtime.py::test_match_is_exhaustive` and analogous tests in `tests/test_worker.py` / `tests/test_harness_manager.py` to enforce `[Constraint: Coproducts Only] <adc-harness-core-constraint-03>`.

**Interface:**
- `check_match_exhaustiveness(source_path: pathlib.Path, sum_type: str = "ComputationResult") -> list[ExhaustivenessViolation]` — Walks the AST of the file at `source_path`; returns a list of `ExhaustivenessViolation` (empty list iff every relevant `match` is exhaustive).

**Behavior:**
1. Parse the file via `ast.parse(source_path.read_text())`.
2. Walk every `ast.Match` node. Identify the subject's type via the nearest enclosing annotated assignment, function parameter annotation, or return-type annotation. If the resolved type is not `sum_type`, skip (the match is over a different type and outside the checker's mandate).
3. Look up the variants of `sum_type` from the harness domain module: `ProofSuccess`, `TypeMismatch`, `Escalation` for `ComputationResult`. (For other sum types, the checker accepts a `variant_registry: dict[str, tuple[str, ...]]` constructor argument — defaults are the known harness Coproducts: `ComputationResult`, `RoutedIntent`.)
4. For each `match` over the named sum type: collect the names of variants appearing as `case <Variant>(...)` patterns. If a `case _:` wildcard exists AND its body raises (any `ast.Raise` in the body), treat the match as exhaustive (the wildcard is a defensive guard, not a fall-through). If the wildcard does NOT raise, treat the wildcard as forbidden by `[Constraint: Coproducts Only]` and emit a violation listing all variants of the sum type as `missing_variants` (the wildcard absorbs them silently).
5. If neither full coverage nor a raising wildcard is present, emit `ExhaustivenessViolation(file_path, lineno, missing_variants=tuple(uncovered), match_subject=ast.unparse(subject))`.

**Determinism:**
- The checker is pure: same input file → same violation list. No I/O beyond reading `source_path`. No network. No subprocess. No cached state across calls.
- The checker MUST NOT execute any code from `source_path`; it operates exclusively on the parsed AST.

**Used by:**
- `tests/test_runtime.py::test_match_is_exhaustive` — asserts `runtime.py` is clean.
- `tests/test_worker.py::test_match_is_exhaustive_in_worker` — asserts `worker.py` is clean.
- `tests/test_harness_manager.py::test_match_is_exhaustive` — asserts the manager's bridge dispatch covers all four variants of the manager-side Sum (`ProofSuccess | TypeMismatch | Escalation | CompilerPanic`); registered with `variant_registry={"ManagerComputationResult": ("ProofSuccess", "TypeMismatch", "Escalation", "CompilerPanic")}`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/_test_utils/match_check.py::check_match_exhaustiveness`
- **Tests:**
  - `tests/_test_utils/test_match_check.py::test_returns_empty_on_full_coverage`
  - `tests/_test_utils/test_match_check.py::test_returns_violation_on_missing_variant`
  - `tests/_test_utils/test_match_check.py::test_raising_wildcard_treated_as_exhaustive`
  - `tests/_test_utils/test_match_check.py::test_non_raising_wildcard_treated_as_violation`
  - `tests/_test_utils/test_match_check.py::test_skips_match_over_unrelated_type`
