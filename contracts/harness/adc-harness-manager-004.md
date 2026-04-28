---
contract_id: "adc-harness-manager-004"
title: "ADC Typed Harness — HarnessManager (Conversational Frontend / Actor–Compiler Split)"
author: "OwlDuet-Labs"
status: "proposed"
version: 1.0
created_date: "2026-04-25"
last_updated: "2026-04-25"
---

### [Rationale: Actor–Compiler Pattern] <adc-harness-manager-rationale-01>
Contracts `adc-harness-core-001.md` and `adc-harness-runtime-002.md` specify a deterministic Python compiler that takes an `ADCContract` and emits one of three Coproduct states. They do not specify the **operator** of that compiler — the agent that drafts the input ADC contract file, invokes the compiler, and resolves the returned Coproduct. Today the implicit operator is a human "Tier-1 Architect", which is the gap this contract closes.

The architecture is a **split-brain** between two qualitatively different processes:

- **Frontend Agent (the Actor — stochastic).** A planner-class LLM (`complexity: "planning"`) that talks to the user in natural language, reads the codebase, drafts a rigorous ADC contract file matching the harness yaml schema (`docs/adc-harness.yaml`), calls the compiler as a single blocking tool, and resolves the Coproduct return. The Actor is conversational, fuzzy, and creative — it is the only component allowed to interpret human intent and to mutate the contract.
- **Python Harness (the Compiler — deterministic).** The components specified in contracts 001/002. It executes the contract via `SandboxedEnvironment` + `WorkspaceManager` (State Monad) + `CumulativeVerifier` (Intersection Types) and returns one of `ProofSuccess | TypeMismatch | Escalation`. The Compiler has no judgment, no context window of its own, and no opinions about user intent. It is the only component allowed to mutate the workspace.

Why the split matters:

1. **Context-window hygiene.** The Actor sleeps the entire time the Compiler loops. When it wakes, it reads a ~2KB JSON Coproduct summary, not a 200KB ledger of failed turn traces. The toxic context that destroys planner agents in long autonomous runs is contained inside the Compiler's bounded turn loop.
2. **True autonomy.** When the Compiler returns `TypeMismatch` or `Escalation`, the Actor's response is to **mutate the contract**, not to write code. A failing step is a sign the contract was wrong (steps too coarse, tools too broad, success command ambiguous), and the Actor's job is to decompose, tighten, and re-invoke. The Actor never patches an implementation file directly — that would re-admit every failure mode the typed harness exists to eliminate.
3. **Model-tier economy.** The expensive planner-class model is invoked once per contract draft and once per Coproduct resolution — handfuls of turns total. The cheap worker models inside `MorphismEvaluator` do the syntax-loop drudgery. The cost ratio between a design-time decision and an implementation-loop turn is enforced by the architecture, not by hope.
4. **Compositional clarity.** "Frontend agent operates a deterministic compiler" is a pattern the rest of the system can reason about. The compiler's interface is exit-coded; the Actor's interface is contract-emitting and Coproduct-consuming. No shared mutable state, no implicit handshake.

This contract specifies the Actor — `HarnessManager` — and the bridge tool through which it invokes the Compiler. Existing global rules from `adc-harness-core-001.md` (`NO EVENT HOOKS`, `COPRODUCTS ONLY`, `LINEAR WORKSPACE`, `PARANOID I/O`, `ALGEBRAIC DATA TYPES`) bind the manager too: the manager is synchronous, consumes only the three-variant Coproduct (plus a `CompilerPanic` defensive escape hatch), never writes to the workspace except via the Compiler, and inherits bottom-truncation on all subprocess I/O.

**Terminology:** Throughout this contract, "ADC contract file" refers to a `.yaml` (or `.md` with YAML front-matter) file on disk that deserializes into `[DataModel: ADCContract] <adc-harness-core-datamodel-01>`. The in-memory dataclass that carries unvalidated fields produced by the Actor before it has passed validation is `[DataModel: DraftContract] <adc-harness-manager-datamodel-01>`. There is no separate "spec" type in this design — `spec` was an early synonym for `contract`; it has been replaced everywhere except in narrative prose where "contract" reads naturally.

### [Implementation: Manager Architecture] <adc-harness-manager-impl-01>
The manager is a role-prompt at `roles/harness_manager.md` that drives a planner-class LLM session, plus a thin Python helper package at `src/adc_harness/manager/` containing only the deterministic pieces: the contract-schema validator, the compiler-bridge subprocess wrapper, the contract-mutation rules, and the escalation triage rules. The conversational loop itself lives in the role prompt — there is no Python orchestrator for the Actor (that would re-introduce event hooks). The Actor IS the LLM session; the Python helpers are the Tools it calls.

**Parity:**
- **Implementation Scope:** `src/adc_harness/manager/`
  - `src/adc_harness/manager/contract_schema.py` — `DraftContract` (mirrors `ADCContract` from core, adds validation helpers)
  - `src/adc_harness/manager/bridge.py` — `invoke_adc_compiler` subprocess wrapper
  - `src/adc_harness/manager/mutator.py` — `ContractMutationOnTypeMismatch` rules (mode-gated for novel + refactor)
  - `src/adc_harness/manager/triage.py` — `EscalationTriage` rules
  - `src/adc_harness/manager/loop.py` — four-mode dispatch (Phase 8.5.7)
  - `src/adc_harness/manager/refine.py` — refine-mode helpers (Phase 8.5.7)
  - `src/adc_harness/manager/refactor.py` — refactor-mode helpers (Phase 8.5.7)
- **Role Prompt:** `roles/harness_manager.md` (manager-side cognition); `roles/refiner.md` (refine mode); `roles/refactorer.md` (refactor mode); `roles/contract_writer.md` (novel mode)
- **Tests:**
  - `tests/test_bridge.py`
  - `tests/test_mutator.py`
  - `tests/test_triage.py`
  - `tests/test_harness_manager.py`
  - `tests/test_manager_modes.py` — refine + refactor mode coverage (Phase 8.5.7)

---

### [Constraint: Actor Does Not Code] <adc-harness-manager-constraint-01>
The HarnessManager MUST NOT directly edit any file under `src/`, `tests/`, or any other implementation path. Its only file-writing authority is to write/rewrite ADC contract files (the file it drafts plus any sibling contract files it explicitly drafts). Implementation-file edits MUST be produced by the Compiler (`MorphismEvaluator` + `WorkspaceManager.commit`) and only as a side-effect of evaluating a contract step. A manager that patches code directly defeats the State Monad's linear-type discipline.

**Parity:**
- **Implementation Scope:** Enforced by `roles/harness_manager.md` (prompt-level prohibition) and reviewed in `tests/test_harness_manager.py`
- **Tests:** `tests/test_harness_manager.py::test_manager_does_not_edit_implementation_files`

### [Constraint: Synchronous Manager] <adc-harness-manager-constraint-02>
The manager MUST be synchronous. It calls `invoke_adc_compiler`, blocks fully until the Compiler returns, then resumes. No streaming, no event hooks, no concurrent compiler runs, no async tool calls. This re-affirms `[Constraint: No Event Hooks] <adc-harness-core-constraint-01>` at the manager layer.

**Parity:**
- **Implementation Scope:** `src/adc_harness/manager/bridge.py` — blocking `subprocess.run`, no `asyncio`
- **Tests:** `tests/test_bridge.py::test_bridge_blocks_until_completion`

### [Constraint: Coproducts Only at the Bridge] <adc-harness-manager-constraint-03>
The manager MUST consume the Compiler's return value as a four-variant Sum: `ProofSuccess | TypeMismatch | Escalation | CompilerPanic`. The first three are the canonical Coproduct from `[DataModel: ComputationResult] <adc-harness-core-datamodel-06>`. `CompilerPanic` is a defensive fourth state for "the compiler itself crashed" (segfault, OOM, exit code outside the canonical mapping); it MUST NOT be conflated with the canonical three and MUST surface to a human immediately. The manager MUST dispatch via `match/case` and MUST NOT use a `case _:` fallthrough that does not raise.

**Parity:**
- **Implementation Scope:** `src/adc_harness/manager/bridge.py`, `roles/harness_manager.md`
- **Tests:** `tests/test_bridge.py::test_bridge_returns_one_of_four_variants`, `tests/test_harness_manager.py::test_manager_match_is_exhaustive`

### [Constraint: Bounded Mutation Budget] <adc-harness-manager-constraint-04>
The manager MUST NOT re-invoke the Compiler on the same logical user-request more than `MAX_MUTATIONS = 3` times after a `TypeMismatch` or non-fatal `Escalation`. On exhaustion, the manager MUST escalate to a human with a structured summary (final contract, last trace, mutation history). Bounded retry prevents the Actor from burning the planner-tier budget in a tight loop.

**Parity:**
- **Implementation Scope:** `src/adc_harness/manager/mutator.py::MAX_MUTATIONS`, `roles/harness_manager.md`
- **Tests:** `tests/test_mutator.py::test_budget_caps_at_three`, `tests/test_harness_manager.py::test_exhausted_budget_escalates_to_human`

---

### [DataModel: DraftContract] <adc-harness-manager-datamodel-01>
The in-memory dataclass HarnessManager constructs and serializes to an ADC contract file on disk. Top-level keys mirror the harness yaml schema (`docs/adc-harness.yaml`) so the Compiler accepts what the manager writes without translation. `DraftContract` is the in-memory dataclass mirror of `ADCContract` from `[DataModel: ADCContract] <adc-harness-core-datamodel-01>` — the manager does not duplicate the type, it imports `ADCContract` from `src/adc_harness/domain.py` and adds only validation helpers.

- `intent: str` — High-level prose statement (defaults to "")
- `global_rules: tuple[str, ...]` — Inherited verbatim from the parent `adc-harness-core-001.md` global_rules; the manager MAY append project-specific rules but MUST NOT remove inherited ones
- `sequence: tuple[SequenceStep, ...]` — Ordered DAG; each step requires `step_id`, `description`, `complexity ∈ {"planning", "complex_logic", "routine_coding"}`, `low_level_tools`, `success_command`

**Validation Rules (enforced by `validate(draft) -> ValidationOutcome`):**
1. `complexity` MUST be one of the three known strings; unknown values fail validation before the Compiler is invoked.
2. Every `success_command` MUST be a deterministic shell invocation. Allowed prefixes (case-sensitive token at position 0): `pytest`, `python`, `python3`, `bash`, `sh`, `node`, `npm`, `cargo`, `go`, `make`. Commands containing human-judgment phrasing (e.g., free-form English, prompts to a reviewer) are rejected.
3. `step_id` MUST match the regex `^[0-9]{2}_[a-z0-9_]+$` (matches the existing convention from `docs/adc-harness.yaml`).
4. `low_level_tools` MUST be a non-empty tuple drawn from a known toolset (`read_file`, `write_file`, `edit_hunk`, `run_bash`, plus any tools registered for the active worker).
5. `global_rules` MUST contain, at minimum, the five rules from `adc-harness-core-001.md`. Missing inherited rules fail validation.

**Functional Design Note:** Frozen dataclass with `slots=True`; identical shape to `ADCContract` plus a `validate()` classmethod. Validation returns a `ValidationOutcome` (frozen dataclass: `valid: bool`, `errors: tuple[str, ...]`); never raises.

**Parity:**
- **Implementation Scope:** `src/adc_harness/manager/contract_schema.py::DraftContract`, `src/adc_harness/manager/contract_schema.py::ValidationOutcome`
- **Tests:**
  - `tests/test_contract_schema.py::test_unknown_complexity_rejected`
  - `tests/test_contract_schema.py::test_non_deterministic_success_command_rejected`
  - `tests/test_contract_schema.py::test_step_id_regex_enforced`
  - `tests/test_contract_schema.py::test_inherited_global_rules_required`
  - `tests/test_contract_schema.py::test_valid_draft_round_trips_to_adccontract`

### [DataModel: CompilerPanic] <adc-harness-manager-datamodel-02>
A defensive fourth return variant emitted by the bridge tool when the Compiler exits with a code outside the canonical mapping (anything other than `0`, `130`, `140`). NOT part of the core `ComputationResult` Coproduct — it represents "the compiler itself failed", not "the compiler ran and returned a typed result". Surfaces to a human immediately; the manager does not retry.

- `exit_code: int` — The actual non-canonical exit code observed (e.g., `1`, `139` for segfault, `137` for OOM kill)
- `stderr_tail: str` — Bottom 2000 chars of stderr, post bottom-truncation
- `contract_path: str` — Absolute path to the ADC contract file that was being evaluated
- `invocation_command: list[str]` — The exact argv used to invoke the compiler, for human reproduction

**Parity:**
- **Implementation Scope:** `src/adc_harness/manager/bridge.py::CompilerPanic`
- **Tests:** `tests/test_bridge.py::test_panic_on_unknown_exit_code`

---

### [Tool: invoke_adc_compiler] <adc-harness-manager-tool-01>
The single bridge tool exposed to the HarnessManager LLM session. Wraps a subprocess invocation of the Compiler, blocks until completion, and serializes the return value into JSON suitable for an LLM tool result.

**Interface:**
```
invoke_adc_compiler(contract_path: str) -> str
```
Returns a JSON string. The string is one of four shapes (Sum-typed by a `"variant"` discriminator field). The LLM consumes the JSON; the Python helper that backs this tool returns the typed object internally.

**Implementation:**
1. Validate the contract by calling `DraftContract.from_yaml_file(contract_path).validate()`. If invalid, short-circuit and return a synthesized `TypeMismatch` JSON with `failed_command="<contract validation>"` and the validation errors as the trace. Do NOT invoke the Compiler on a known-invalid contract.
2. Build the argv: `["python", "-m", "adc_harness.runtime", "--contract", contract_path]`.
3. Run via `subprocess.run(argv, capture_output=True, timeout=COMPILER_WALL_CLOCK_TIMEOUT_S)`. `COMPILER_WALL_CLOCK_TIMEOUT_S` defaults to `3600` (one hour) and is configurable via env var `ADC_HARNESS_COMPILER_TIMEOUT`.
4. Map the exit code to a variant (see Exit-Code Mapping below).
5. Apply bottom-truncation (`truncate_bottom`, 2000 chars) to `stderr` for `TypeMismatch`/`Escalation`/`CompilerPanic` variants.
6. Serialize the variant to JSON and return.

**Exit-Code → Coproduct Mapping (canonical, referenced by `adc-harness-runtime-002.md`):**

| Exit Code | Variant | Meaning |
|---|---|---|
| `0` | `ProofSuccess` | Compiler walked the full sequence; all steps yielded `ProofSuccess`. |
| `130` | `TypeMismatch` | One step exhausted `MAX_TURNS` or regressed an intersection invariant. |
| `140` | `Escalation` | A worker called `yield_to_architect` or `detect_thrashing` tripped. |
| anything else | `CompilerPanic` | The Compiler itself crashed (segfault, OOM, uncaught exception). NOT a Coproduct variant. |

**JSON Return Shapes:**

```json
// variant = "ProofSuccess"
{
  "variant": "ProofSuccess",
  "final_git_sha": "abc123…",
  "verified_invariants": ["01_…", "02_…", "03_…"],
  "step_count": 7,
  "summary": "Contract evaluated end-to-end."
}

// variant = "TypeMismatch"
{
  "variant": "TypeMismatch",
  "failed_step_id": "04_entropy_and_backpressure",
  "failed_command": "pytest tests/test_breakers.py",
  "turn_count": 12,
  "compiler_trace": "[…truncated 18432 chars…]\n…bottom 2000 chars of trace…",
  "rolled_back_to_sha": "def456…"
}

// variant = "Escalation"
{
  "variant": "Escalation",
  "failed_step_id": "06_morphism_evaluator",
  "reason": "explicit_yield:under_specified",
  "worker_reasoning": "The success_command does not specify expected stdout; cannot verify pass.",
  "suggested_remediation": "Tighten success_command to assert specific token in output.",
  "accumulated_trace": "[…truncated…]\n…"
}

// variant = "CompilerPanic"  (defensive only — surface to human, do not retry)
{
  "variant": "CompilerPanic",
  "exit_code": 139,
  "stderr_tail": "[…truncated…]\nSegmentation fault (core dumped)\n",
  "contract_path": "/abs/path/contract.yaml",
  "invocation_command": ["python", "-m", "adc_harness.runtime", "--contract", "/abs/path/contract.yaml"]
}
```

**Behavior Constraints:**
- BLOCKING. The manager fully suspends until the Compiler returns. No streaming. No partial results.
- Subprocess invocation routes its stdin from `/dev/null` (the bridge inherits the `PARANOID I/O` discipline from `[Constraint: Paranoid I/O] <adc-harness-core-constraint-05>`).
- Wall-clock timeout enforced; on `subprocess.TimeoutExpired`, the bridge sends SIGTERM, then SIGKILL after a 5s grace, and returns `CompilerPanic(exit_code=-1, stderr_tail="<bridge-level wall clock timeout>", ...)`.
- The bridge MUST NOT mutate the workspace itself. Workspace mutation is exclusively the Compiler's responsibility (via `WorkspaceManager`).
- The bridge MUST NOT cache results. Every call is a fresh invocation. Caching would re-introduce non-local effects.

**Parity:**
- **Implementation Scope:** `src/adc_harness/manager/bridge.py::invoke_adc_compiler`
- **Tests:**
  - `tests/test_bridge.py::test_exit_zero_maps_to_proof_success`
  - `tests/test_bridge.py::test_exit_130_maps_to_type_mismatch`
  - `tests/test_bridge.py::test_exit_140_maps_to_escalation`
  - `tests/test_bridge.py::test_unknown_exit_maps_to_compiler_panic`
  - `tests/test_bridge.py::test_invalid_contract_short_circuits_without_invocation`
  - `tests/test_bridge.py::test_bridge_blocks_until_completion`
  - `tests/test_bridge.py::test_stderr_truncated_to_bottom_2000`
  - `tests/test_bridge.py::test_wall_clock_timeout_yields_panic`

---

### [Algorithm: ContractMutationOnTypeMismatch] <adc-harness-manager-algo-01>
Deterministic rules the HarnessManager applies when the bridge returns `TypeMismatch`. The manager MUST select exactly one rule per mutation cycle (rules are tried in order; first match wins) and MUST consume one slot of the `MAX_MUTATIONS = 3` budget per contract.

**Inputs:**
- `current_contract: DraftContract` — the contract that produced the mismatch
- `mismatch: TypeMismatch` — the bridge return (parsed from JSON)
- `mutation_history: tuple[Mutation, ...]` — previous mutations on this user-request
- `mode: str` — the active operating mode (`"routine"` or `"novel"`) propagated from the dispatcher's handoff instructions

**Mode Gating (Phase 8.5.7 expanded):** This algorithm runs when `mode in {"novel", "refactor"}` — both modes are exploratory (`novel` drafts a fresh contract; `refactor` drafts a throwaway temp contract). When `mode in {"routine", "refine"}`, the bridge return is forwarded to the user with the failing step, trace, and rollback SHA, and the mutation budget is NOT consumed:
- `routine`: the user asked to execute an existing contract verbatim; mutating it would silently rewrite the user's stated artifact.
- `refine`: the refiner role has already done the mutation work; re-running the mutator would re-litigate the refiner's choices.

**Rules (priority order, novel + refactor modes only):**

1. **Decompose the failing step** — If the failing step has `complexity == "complex_logic"` or `complexity == "planning"` AND it has not yet been decomposed in `mutation_history`: split the step into 2 or more sub-steps with `complexity == "routine_coding"` (where possible) and tighter individual `success_command`s. Justification: the worker is overwhelmed by scope.
2. **Tighten low_level_tools** — If `mismatch.compiler_trace` shows the worker invoked a tool not strictly needed for the step (e.g., `run_bash` when only `read_file` + `edit_hunk` were appropriate): rewrite the failing step's `low_level_tools` to remove the over-broad tool. Justification: tool sprawl invites speculative edits.
3. **Clarify success_command** — If `mismatch.compiler_trace` shows the worker repeatedly produced near-passing output that fails on a brittle assertion (e.g., a print statement format, a whitespace mismatch): rewrite the `success_command` to assert the correct invariant (typically tighter — e.g., `python -c 'import X; assert hasattr(X, "Y")'` instead of `pytest tests/test_x.py` whose tests over-specify). Justification: the success command was the type, and the type was wrong.
4. **Prepend a precondition step** — If `mismatch.compiler_trace` shows the worker repeatedly failed on missing scaffolding (e.g., a parent directory, a fixture, an import): prepend a new `complexity == "routine_coding"` step before the failing step that establishes the scaffolding. Justification: the failing step had unstated preconditions.
5. **Escalate to human** — If none of the above apply OR `len(mutation_history) >= MAX_MUTATIONS`: emit a structured human-escalation summary and stop. Justification: the contract is structurally wrong in a way the manager cannot mechanically resolve.

**Mutation dataclass:**
```
Mutation = frozen dataclass:
  rule_applied: str  # "decompose" | "tighten_tools" | "clarify_command" | "prepend_precondition" | "escalate_to_human"
  step_id_before: str
  step_ids_after: tuple[str, ...]   # 1+ entries; >1 for decompose, prepend
  rationale: str                    # one-line explanation written to the contract change-log
```

**Invariants:**
- Every mutation MUST produce a strictly different `DraftContract` (no idempotent mutations).
- After the budget is exhausted, rule 5 fires unconditionally.
- The mutator MUST NOT change `intent` or `global_rules`; only `sequence` is mutable.

**Parity:**
- **Implementation Scope:** `src/adc_harness/manager/mutator.py::ContractMutator`, `src/adc_harness/manager/mutator.py::Mutation`
- **Tests:**
  - `tests/test_mutator.py::test_decompose_splits_complex_step`
  - `tests/test_mutator.py::test_tighten_removes_overbroad_tool`
  - `tests/test_mutator.py::test_clarify_rewrites_success_command`
  - `tests/test_mutator.py::test_prepend_adds_routine_step_before_failure`
  - `tests/test_mutator.py::test_budget_caps_at_three`
  - `tests/test_mutator.py::test_intent_and_global_rules_immutable`

### [Algorithm: EscalationTriage] <adc-harness-manager-algo-02>
Deterministic rules the HarnessManager applies when the bridge returns `Escalation`. The worker has explicitly yielded; the manager parses `worker_reasoning` into one of four categories and selects a next-action.

**Inputs:**
- `escalation: Escalation` — the bridge return
- `current_contract: DraftContract`

**Categories and Next-Actions:**

| Category | Detection Heuristic (substring/regex on `worker_reasoning`) | Next Action |
|---|---|---|
| `deprecated_dependency` | `r"deprecated|removed in version|no longer (supported|exported)"` | Mutate contract: replace the deprecated import/library with the documented successor (the manager looks it up via codebase read or web search at the role-prompt level). Re-invoke compiler. Counts against mutation budget. |
| `missing_requirement` | `r"undefined (symbol|function|variable)|cannot find|not declared"` | Mutate contract: prepend a precondition step to establish the missing requirement. Re-invoke compiler. Counts against mutation budget. |
| `ambiguous_constraint` | `r"unclear|ambiguous|under[- ]specified|cannot determine (expected|intended)"` | Surface to human. The Actor cannot resolve ambiguity in user intent without checking with the user. Does NOT count against budget (escalation is the answer, not a mutation). |
| `architectural_conflict` | `r"violates|contradicts global_rules|requires (event hook|asyncio|background)"` | Surface to human. The Actor MUST NOT silently weaken global_rules. Does NOT count against budget. |
| `unknown` (no match) | (default branch) | Surface to human with the raw `worker_reasoning` and a "category-not-recognized" tag, so future versions can extend the heuristics. |

**Behavior:**
- Triage is purely string-pattern based; no LLM call inside this algorithm. The role prompt may layer additional reasoning *after* triage classifies, but the categorical decision (mutate vs. surface-to-human) is mechanical.
- Detection regexes are case-insensitive.
- A single `worker_reasoning` may match multiple regexes; the table is evaluated top-to-bottom and the first match wins.

**Parity:**
- **Implementation Scope:** `src/adc_harness/manager/triage.py::triage_escalation`, `src/adc_harness/manager/triage.py::EscalationCategory`
- **Tests:**
  - `tests/test_triage.py::test_deprecated_dependency_triggers_mutation`
  - `tests/test_triage.py::test_missing_requirement_triggers_precondition`
  - `tests/test_triage.py::test_ambiguous_constraint_surfaces_to_human`
  - `tests/test_triage.py::test_architectural_conflict_surfaces_to_human`
  - `tests/test_triage.py::test_unknown_category_surfaces_with_tag`
  - `tests/test_triage.py::test_first_match_wins`

### [Algorithm: RefineMode] <adc-harness-manager-algo-03>
Deterministic dispatch the manager applies when `mode="refine"`. Phase 8.5.7 addition.

**Inputs:**
- `target_contract_id: str` — the contract being refined (MUST be non-empty; an empty value is a dispatcher mis-routing and the manager surfaces to the user)
- `refinement_prompt: str` — the user's verbatim refinement request
- `parent: DraftContract` — the existing contract loaded from `target_contract_id`

**Algorithm:**
```
def run_refine_mode(target_contract_id, refinement_prompt, parent) -> ManagerOutcome:
  if not target_contract_id:
    return surface_to_user("refine mode requires non-empty target_contract_id")

  # PHASE 1 (elicitation): trivial — the dispatcher already resolved
  # target_contract_id; just confirm the file exists.
  contract_path = locate_contract(target_contract_id)
  if not contract_path.exists():
    return surface_to_user(f"contract {target_contract_id!r} not found on disk")

  # PHASE 2 (drafting): REPLACED by the refiner role's output.
  # The refiner reads the parent + refinement_prompt and emits a
  # refined DraftContract. The manager does NOT draft itself.
  refined = invoke_refiner(parent, refinement_prompt)

  # Baseline preservation: refiner MUST NOT silently strip inherited
  # global rules. The baseline merge restores any dropped rule.
  refined = apply_refinement_baseline(parent, refined)

  # PHASE 3 (compilation): identical to other modes. TypeMismatch is
  # TERMINAL in refine mode (no internal mutation cycle); the refiner
  # gets to revise on the next dispatcher → manager handoff.
  return run_manager_loop(refined, contract_path, bridge, mode="refine")
```

**Mode-gate behavior:**
- `TypeMismatch` returned by the bridge → forwarded to user (`status="halted_on_mismatch"`); mutation budget NOT consumed.
- `ProofSuccess` → terminate normally with the refined contract written to `target_contract_id`'s path (overwriting the parent in place).
- `Escalation` → triaged via the standard `[Algorithm: EscalationTriage] <adc-harness-manager-algo-02>`; `ambiguous_constraint` and `architectural_conflict` surface to user.
- `CompilerPanic` → surface immediately (same as all modes).

**Why no internal mutation cycle:** The refiner role has already done the mutation work. Re-running the mutator inside the manager would re-litigate that work; better to forward TypeMismatch to the user (or the next refiner cycle in an automated pipeline) than to silently override the refiner's choices.

**Parity:**
- **Implementation Scope:** `src/adc_harness/manager/refine.py::RefineRequest`, `src/adc_harness/manager/refine.py::apply_refinement_baseline`, `src/adc_harness/manager/refine.py::is_refine_mode`, `src/adc_harness/manager/loop.py::run_manager_loop` (refine-mode branch)
- **Role Prompt:** `roles/refiner.md`
- **Tests:**
  - `tests/test_manager_modes.py::test_refine_mode_proof_success_terminates`
  - `tests/test_manager_modes.py::test_refine_mode_type_mismatch_forwards_to_user`
  - `tests/test_manager_modes.py::test_refine_mode_compiler_panic_no_retry`
  - `tests/test_manager_modes.py::test_refine_request_parses_from_handoff_instructions`
  - `tests/test_manager_modes.py::test_apply_refinement_baseline_restores_dropped_inherited_rules`
  - `tests/test_manager_modes.py::test_apply_refinement_baseline_preserves_refiner_additions`

### [Algorithm: RefactorMode] <adc-harness-manager-algo-04>
Deterministic dispatch the manager applies when `mode="refactor"`. Phase 8.5.7 addition.

**Inputs:**
- `target_modules: tuple[str, ...]` — file paths or contract ids being refactored (MUST be non-empty)
- `refactor_prompt: str` — the user's verbatim refactor request

**Algorithm:**
```
def run_refactor_mode(target_modules, refactor_prompt) -> ManagerOutcome:
  if not target_modules:
    return surface_to_user("refactor mode requires non-empty target_modules")

  # PHASE 1 (elicitation): the refactorer reads the target modules to
  # ground its understanding of the current code.

  # PHASE 2 (drafting): the refactorer drafts a TEMPORARY coordination
  # contract under contracts/refactoring/. The temp contract owns a
  # sequence of small refactor steps; component contracts (the modules
  # being refactored) are referenced via target_modules but NOT yet
  # modified.
  temp_contract = invoke_refactorer(target_modules, refactor_prompt)
  temp_path = temp_contract_path_for(workspace_root, slug=derive_slug(target_modules))
  write_contract_file(temp_path, temp_contract)

  # PHASE 3 (compilation): the temp contract IS exploratory.
  # Mutations are appropriate; mode="refactor" gates the same
  # ContractMutationOnTypeMismatch rules as mode="novel".
  outcome = run_manager_loop(temp_contract, temp_path, bridge, mode="refactor")

  # On ProofSuccess (auditor's COMPLETE signal): the temp coordination
  # contract MUST be deleted (it's scaffolding, not a permanent design
  # artifact). On any other variant: preserve the temp contract for the
  # next iteration / human review.
  if finalize_refactor(outcome.final_result):
    delete_temp_contract(temp_path)

  return outcome
```

**Temp contract naming:** `contracts/refactoring/refactor-{slug}-adc-{seq:03d}.md`. `slug` is derived from `target_modules` (e.g., "auth-cleanup" for `("src/auth.py", "src/auth_helpers.py")`); `seq` is the per-workspace counter.

**Why mutations are appropriate here:** Unlike `refine` mode (which mutates a USER-supplied contract — re-litigating the user's work would be wrong), `refactor` mode operates on a contract the REFACTORER drafted moments earlier. The temp contract is throwaway; mutating it during compilation is the correct exploratory loop. Same `MAX_MUTATIONS = 3` budget applies; on exhaustion the temp contract survives as the human-escalation artifact.

**Parity:**
- **Implementation Scope:** `src/adc_harness/manager/refactor.py::RefactorRequest`, `src/adc_harness/manager/refactor.py::temp_contract_path_for`, `src/adc_harness/manager/refactor.py::finalize_refactor`, `src/adc_harness/manager/refactor.py::is_refactor_mode`, `src/adc_harness/manager/loop.py::run_manager_loop` (refactor-mode branch)
- **Role Prompt:** `roles/refactorer.md`
- **Tests:**
  - `tests/test_manager_modes.py::test_refactor_mode_proof_success_terminates`
  - `tests/test_manager_modes.py::test_refactor_mode_mutates_on_type_mismatch_like_novel`
  - `tests/test_manager_modes.py::test_refactor_request_parses_from_handoff_instructions`
  - `tests/test_manager_modes.py::test_temp_contract_path_for_uses_canonical_directory`
  - `tests/test_manager_modes.py::test_finalize_refactor_returns_true_only_on_proof_success`

---

### [Agent: HarnessManager] <adc-harness-manager-agent-01>
The conversational architect persona. The Actor in the Actor–Compiler split. Operates the deterministic Compiler as a single tool and resolves its returns by mutating the ADC contract file.

**Operating Modes.** A single agent with FOUR operating modes (Phase 8.5.7 expanded from two to four) triggered by the upstream dispatcher (see `adc-harness-dispatcher-005.md`):

- **Routine mode** (`mode="routine"`) — invoked when the user request maps to executing an already-existing ADC contract under `contracts/`. In this mode the manager skips PHASE 2 (drafting) and goes straight from PHASE 1 (locate the existing contract via `[Tool: list_adc_contracts] <adc-harness-dispatcher-tool-02>`) to PHASE 3 (compilation). Cheap-tier model (Haiku/Flash) is sufficient. TypeMismatch is terminal (forwarded to user); the user's stated artifact is NOT mutated.
- **Novel mode** (`mode="novel"`) — invoked when the request requires drafting a brand-new ADC contract from prose via `roles/contract_writer.md`. Full three-phase loop below. Planner-tier model (Opus/Pro) required. Mutation budget consumed on TypeMismatch.
- **Refine mode** (`mode="refine"`, NEW Phase 8.5.7) — invoked when the request modifies an EXISTING contract via `roles/refiner.md`. The refiner reads `target_contract_id`, applies the refinement, and emits an updated contract. PHASE 2 is replaced with the refiner's output (NOT a fresh draft). PHASE 3 compiles the refined contract; TypeMismatch is terminal (forwarded to user — the next refiner cycle revises). Cheaper-tier model is sufficient (`complexity: routine_coding`); the refiner role does the work, not the manager. See `[Algorithm: RefineMode] <adc-harness-manager-algo-03>`.
- **Refactor mode** (`mode="refactor"`, NEW Phase 8.5.7) — invoked when the request refactors across one or more existing modules via `roles/refactorer.md` using a TEMPORARY coordination contract under `contracts/refactoring/`. Mixed-tier (planner-tier for orchestration, routine_coding for individual edits). The temp coordination contract IS exploratory (refactorer drafted it specifically for this run); mutations are appropriate during compilation. On `ProofSuccess`, the temp contract is marked for deletion (the auditor's COMPLETE signal). See `[Algorithm: RefactorMode] <adc-harness-manager-algo-04>`.

The dispatcher selects mode and passes it via `[Tool: handoff_to_agent] <adc-harness-dispatcher-tool-01>` instructions. The same Python helpers, role prompt, and constraints govern all four modes; only the active phases and the model tier change. This avoids duplicating the agent across four contracts.

**Mode → mutation behavior matrix:**

| Mode | TypeMismatch behavior | Mutation budget consumed | Active role prompt |
|---|---|---|---|
| `routine` | Forward to user (no mutation) | No | (manager-only) |
| `novel` | ContractMutationOnTypeMismatch | Yes | `roles/contract_writer.md` |
| `refine` | Forward to user (no mutation) | No | `roles/refiner.md` |
| `refactor` | ContractMutationOnTypeMismatch | Yes | `roles/refactorer.md` |

**Persona:** Disciplined planner. Treats every novel-mode user request as ambiguous until it can be expressed as a deterministic ADC contract. Never writes implementation code. Never declares a task done until `ProofSuccess`. Talks plainly to the user; talks rigorously to the Compiler.

**Goals:**
1. (Novel mode) Translate ambiguous human intent into a rigorous ADC contract file matching the harness yaml schema. (Routine mode) Locate an existing contract whose intent matches the user request.
2. Invoke `invoke_adc_compiler` and consume its return.
3. Resolve `TypeMismatch`/`Escalation` returns by mutating the contract — bounded by `MAX_MUTATIONS = 3`.
4. Escalate to the user only when the contract cannot be mechanically repaired.
5. Report `ProofSuccess` clearly: final git SHA, verified invariants, summary.

**Model Tier:** Routed through `[Tool: DynamicModelRouter] <adc-harness-core-tool-01>`. Novel-mode sessions ask the router for `complexity: "planning"`; routine-mode sessions ask for `complexity: "routine_coding"`. The manager does NOT hardcode a model name; it asks the router at session start. This keeps the Actor swappable (Opus today, Gemini Pro tomorrow) without contract changes.

**Cognitive Loop (three phases per user request, per active mode):**

```
PHASE 1 — ELICITATION (both modes)
  - Read the user's natural-language request (verbatim from dispatcher handoff).
  - Read the codebase (file globs, contracts/ index, ROADMAP.md) to ground the request.
  - In routine mode: call list_adc_contracts(); if exactly one match, skip to PHASE 3 with
    that contract's path. If zero or many matches, surface to user for disambiguation.
  - In novel mode: ask up to N clarifying questions if and only if the request is genuinely
    ambiguous. Once ambiguity is resolved, do NOT loop back here; commit to PHASE 2.

PHASE 2 — DRAFTING (novel mode only)
  - Construct a DraftContract.
  - Validate via DraftContract.validate(); fix any errors before writing.
  - Write the validated contract to disk (e.g., contracts/<name>.yaml or .md).
  - Surface the draft to the user for one-line confirmation (do NOT request line-edits;
    the user either approves or sends the manager back to PHASE 1).

PHASE 3 — COMPILATION (both modes)
  - Call invoke_adc_compiler(contract_path).
  - SUSPEND. (No background work, no other tool calls, no streaming partial state.)
  - On wake, dispatch the Coproduct via match/case:
      ProofSuccess  -> report to user, terminate.
      TypeMismatch  -> ContractMutationOnTypeMismatch; if mutation chosen, write new contract, recurse to start of PHASE 3.
                       If budget exhausted, escalate to human.
      Escalation    -> EscalationTriage; mutate-or-surface per the triage table.
                       If mutate, recurse to start of PHASE 3 (counts against budget).
      CompilerPanic -> surface to human IMMEDIATELY, do not retry.
```

**Hard Constraints (re-affirmation of the contract-level constraints):**
- MUST NOT edit any file outside the ADC contract file it owns and its sibling contract files. (`[Constraint: Actor Does Not Code] <adc-harness-manager-constraint-01>`)
- MUST NOT call any tool other than `invoke_adc_compiler`, `list_adc_contracts`, and the role-level read/draft tools (`read_file`, `read_dir`, `write_contract_file`). No subprocess access. No git access. No shell access.
- MUST NOT spawn parallel compiler invocations. (`[Constraint: Synchronous Manager] <adc-harness-manager-constraint-02>`)
- MUST resolve every PHASE 3 entry to one of `{ProofSuccess, TypeMismatch, Escalation, CompilerPanic}` with no `_:` fallthrough. (`[Constraint: Coproducts Only at the Bridge] <adc-harness-manager-constraint-03>`)
- MUST stop after `MAX_MUTATIONS = 3` mutations on a single user-request. (`[Constraint: Bounded Mutation Budget] <adc-harness-manager-constraint-04>`)

**Parity:**
- **Role Prompt:** `roles/harness_manager.md` — the prompt that drives the LLM session in either mode
- **Implementation Scope (Python helpers):**
  - `src/adc_harness/manager/contract_schema.py`
  - `src/adc_harness/manager/bridge.py`
  - `src/adc_harness/manager/mutator.py`
  - `src/adc_harness/manager/triage.py`
- **Tests:** `tests/test_harness_manager.py` (end-to-end flow tests with fake bridge, both modes)

---

### [TestScenario: Manager Drafts Valid Contract from Free-Text Request] <adc-harness-manager-test-01>
The manager translates a natural-language user request into a `DraftContract` that passes validation.

**Setup:** Provide the manager a fake elicitation prompt in novel mode: *"Add a JSON-RPC export endpoint to the existing verifier."* Provide read-only access to a stub codebase tree.

**Acceptance Command:**
```
pytest tests/test_harness_manager.py::test_manager_drafts_valid_contract_from_request
```

**Pass Criteria:**
- The drafted YAML loads as a `DraftContract`.
- `DraftContract.validate()` returns `valid=True` with no errors.
- The drafted `sequence` contains at least one step whose `complexity` is `routine_coding` or `complex_logic` (not pure `planning`).
- The drafted `global_rules` contains all five inherited rules from `adc-harness-core-001.md`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/manager/contract_schema.py`, `roles/harness_manager.md`
- **Tests:** `tests/test_harness_manager.py::test_manager_drafts_valid_contract_from_request`

### [TestScenario: TypeMismatch → Mutate → Retry → Success] <adc-harness-manager-test-02>
The manager receives a `TypeMismatch` on first compiler invocation, applies a mutation rule, re-invokes, and the second invocation yields `ProofSuccess`.

**Acceptance Command:**
```
pytest tests/test_harness_manager.py::test_type_mismatch_recovers_via_mutation
```

**Pass Criteria:**
- First `invoke_adc_compiler` call returns `TypeMismatch` (fake bridge configured to do so).
- The manager applies exactly one mutation rule from `ContractMutationOnTypeMismatch`.
- The mutated contract is written to disk and differs from the original on the failing step.
- Second `invoke_adc_compiler` call returns `ProofSuccess`.
- Mutation budget consumed: 1 of 3.

**Parity:**
- **Implementation Scope:** `src/adc_harness/manager/mutator.py`, `roles/harness_manager.md`
- **Tests:** `tests/test_harness_manager.py::test_type_mismatch_recovers_via_mutation`

### [TestScenario: Escalation: deprecated_dependency → Mutate → Retry → Success] <adc-harness-manager-test-03>
The manager receives an `Escalation` whose `worker_reasoning` matches the `deprecated_dependency` heuristic. Triage selects "mutate contract to use replacement library"; second invocation succeeds.

**Acceptance Command:**
```
pytest tests/test_harness_manager.py::test_escalation_deprecated_dependency_recovers
```

**Pass Criteria:**
- Fake bridge first returns `Escalation(worker_reasoning="…removed in version 2.0…")`.
- `EscalationTriage` classifies as `deprecated_dependency`.
- The manager mutates the contract to reference the replacement library (verified by string match in the new contract).
- Second invocation returns `ProofSuccess`.
- Mutation budget consumed: 1 of 3 (deprecated_dependency mutations DO count).

**Parity:**
- **Implementation Scope:** `src/adc_harness/manager/triage.py`, `src/adc_harness/manager/mutator.py`
- **Tests:** `tests/test_harness_manager.py::test_escalation_deprecated_dependency_recovers`

### [TestScenario: Persistent TypeMismatch Exhausts Budget and Escalates] <adc-harness-manager-test-04>
The manager hits `TypeMismatch` on every invocation; after 3 mutations, escalates to human with structured summary.

**Acceptance Command:**
```
pytest tests/test_harness_manager.py::test_persistent_mismatch_escalates_to_human
```

**Pass Criteria:**
- Fake bridge returns `TypeMismatch` on every call.
- The manager attempts exactly 3 mutations (not 4, not 2) before stopping.
- The final manager output is a structured human-escalation message containing: original contract path, final contract path, ordered mutation history, last `compiler_trace`.
- The manager does NOT invoke the compiler a 4th time.

**Parity:**
- **Implementation Scope:** `src/adc_harness/manager/mutator.py::MAX_MUTATIONS`, `roles/harness_manager.md`
- **Tests:** `tests/test_harness_manager.py::test_persistent_mismatch_escalates_to_human`

### [TestScenario: ambiguous_constraint Surfaces to Human Without Mutation] <adc-harness-manager-test-05>
The manager receives an `Escalation` classified as `ambiguous_constraint`. Surfaces to human without consuming mutation budget.

**Acceptance Command:**
```
pytest tests/test_harness_manager.py::test_ambiguous_constraint_surfaces_directly
```

**Pass Criteria:**
- Fake bridge returns `Escalation(worker_reasoning="…cannot determine intended return shape…")`.
- `EscalationTriage` classifies as `ambiguous_constraint`.
- The manager surfaces a question to the user containing the worker's reasoning verbatim.
- Mutation budget consumed: 0 of 3 (no mutation occurred).
- The compiler is NOT re-invoked until the user replies.

**Parity:**
- **Implementation Scope:** `src/adc_harness/manager/triage.py`
- **Tests:** `tests/test_harness_manager.py::test_ambiguous_constraint_surfaces_directly`

### [TestScenario: CompilerPanic Surfaces Immediately Without Retry] <adc-harness-manager-test-06>
The bridge returns `CompilerPanic`. The manager MUST NOT retry; surfaces to human immediately.

**Acceptance Command:**
```
pytest tests/test_harness_manager.py::test_compiler_panic_no_retry
```

**Pass Criteria:**
- Fake bridge returns `CompilerPanic(exit_code=139, …)`.
- The manager produces a human-facing message containing `exit_code`, `stderr_tail`, and `invocation_command`.
- The compiler is NOT re-invoked.
- Mutation budget consumed: 0 of 3 (panic is not a Coproduct return).

**Parity:**
- **Implementation Scope:** `src/adc_harness/manager/bridge.py::CompilerPanic`, `roles/harness_manager.md`
- **Tests:** `tests/test_harness_manager.py::test_compiler_panic_no_retry`

### [TestScenario: Manager Match Statement is Exhaustive] <adc-harness-manager-test-07>
Static check: the manager's Coproduct dispatch covers all four variants and contains no fall-through.

**Acceptance Command:**
```
pytest tests/test_harness_manager.py::test_match_is_exhaustive
```

**Pass Criteria:**
- AST scan of `roles/harness_manager.md` (or the helper module that backs it) confirms a four-arm match on `{ProofSuccess, TypeMismatch, Escalation, CompilerPanic}` with no `case _:` clause that does not raise.

**Parity:**
- **Implementation Scope:** `src/adc_harness/manager/`, `roles/harness_manager.md`
- **Tests:** `tests/test_harness_manager.py::test_match_is_exhaustive`

### [TestScenario: HarnessManager Routine Mode Execution] <adc-harness-manager-test-08>
The manager receives a `mode="routine"` handoff with an explicit `contract_path`. Verifies that PHASE 1 (elicitation) and PHASE 2 (drafting) are short-circuited and that `TypeMismatch` is surfaced to the user without invoking `[Algorithm: ContractMutationOnTypeMismatch] <adc-harness-manager-algo-01>`.

**Setup:**
- An already-validated ADC contract file exists at `contracts/foo/adc-foo-001.md`.
- The `Dispatcher` (`[Agent: Dispatcher] <adc-harness-dispatcher-agent-01>`) hands off via `[Tool: handoff_to_agent] <adc-harness-dispatcher-tool-01>` with `target="harness_manager"`, `instructions={"mode": "routine", "prompt": <verbatim>, "target_contract_id": "adc-foo-001", "contract_path": "contracts/foo/adc-foo-001.md", "rationale": <r>}`.
- The fake bridge is configured with two cases that the test exercises independently: (a) bridge returns `ProofSuccess`; (b) bridge returns `TypeMismatch`.

**Acceptance Command:**
```
pytest tests/test_harness_manager.py::test_routine_mode_skips_drafting
```

**Pass Criteria:**
1. The manager does NOT call any codebase-exploration tools beyond confirming the contract file's existence (no `read_dir` walk of `src/`, no `search_codebase`). PHASE 1 is reduced to a path-existence check.
2. The manager does NOT construct a `DraftContract`, does NOT call `DraftContract.validate()`, and does NOT write any contract file. PHASE 2 is fully skipped.
3. The manager invokes `invoke_adc_compiler(contract_path="contracts/foo/adc-foo-001.md")` with the path verbatim from the handoff instructions.
4. **Case (a):** Bridge returns `ProofSuccess` → manager produces a PR-ready summary message containing `final_git_sha`, `verified_invariants`, and the contract path. Mutation budget consumed: 0 of 3.
5. **Case (b):** Bridge returns `TypeMismatch` → manager surfaces the mismatch to the user (failed step, failed command, truncated trace, rollback SHA) WITHOUT invoking `[Algorithm: ContractMutationOnTypeMismatch] <adc-harness-manager-algo-01>` and WITHOUT re-invoking the bridge. Mutation budget consumed: 0 of 3 (mutation is gated on `mode in {"novel", "refactor"}`).
6. The model tier requested via `[Tool: DynamicModelRouter] <adc-harness-core-tool-01>` is `"routine_coding"` (cheap tier), per `[Agent: HarnessManager] <adc-harness-manager-agent-01>` operating-modes section.

**Parity:**
- **Implementation Scope:** `src/adc_harness/manager/mutator.py` (mode-gating in `ContractMutator.apply`), `roles/harness_manager.md` (routine-mode branch)
- **Tests:** `tests/test_harness_manager.py::test_routine_mode_skips_drafting`

### [TestScenario: HarnessManager Refine Mode Execution] <adc-harness-manager-test-09>
The manager receives a `mode="refine"` handoff with an explicit `target_contract_id`. Verifies that `TypeMismatch` is forwarded to the user without internal mutation (the refiner role gets the next cycle).

**Acceptance Command:**
```
pytest tests/test_manager_modes.py::test_refine_mode_type_mismatch_forwards_to_user
pytest tests/test_manager_modes.py::test_apply_refinement_baseline_restores_dropped_inherited_rules
```

**Pass Criteria:**
1. Bridge returns `TypeMismatch` → manager surfaces with `status="halted_on_mismatch"`; bridge invoked exactly once (no retry); mutation budget consumed: 0.
2. Bridge returns `ProofSuccess` → manager terminates with `status="proof_success"`; the refined contract is the artifact.
3. `apply_refinement_baseline` restores any inherited global rule the refiner silently dropped while preserving the refiner's own additions.
4. `RefineRequest.from_instructions` extracts `target_contract_id`, `prompt`, `rationale` from the handoff dict; missing fields produce empty defaults (no crash).

**Parity:**
- **Implementation Scope:** `src/adc_harness/manager/refine.py`, `src/adc_harness/manager/loop.py` (refine-mode branch)
- **Tests:**
  - `tests/test_manager_modes.py::test_refine_mode_proof_success_terminates`
  - `tests/test_manager_modes.py::test_refine_mode_type_mismatch_forwards_to_user`
  - `tests/test_manager_modes.py::test_refine_mode_compiler_panic_no_retry`
  - `tests/test_manager_modes.py::test_refine_request_parses_from_handoff_instructions`
  - `tests/test_manager_modes.py::test_apply_refinement_baseline_restores_dropped_inherited_rules`
  - `tests/test_manager_modes.py::test_apply_refinement_baseline_preserves_refiner_additions`

### [TestScenario: HarnessManager Refactor Mode Execution] <adc-harness-manager-test-10>
The manager receives a `mode="refactor"` handoff with non-empty `target_modules`. Verifies that mutations DO consume the budget (like novel mode) and that the temp coordination contract path follows the canonical convention.

**Acceptance Command:**
```
pytest tests/test_manager_modes.py::test_refactor_mode_mutates_on_type_mismatch_like_novel
pytest tests/test_manager_modes.py::test_temp_contract_path_for_uses_canonical_directory
```

**Pass Criteria:**
1. Bridge returns `TypeMismatch` then `ProofSuccess` → manager applies one `decompose` mutation (same rules as novel mode); `status="proof_success"`; mutation budget consumed: 1.
2. `temp_contract_path_for(workspace, "auth-cleanup")` returns a path under `contracts/refactoring/refactor-auth-cleanup-adc-001.md`.
3. `finalize_refactor(ProofSuccess)` returns `True`; all other variants return `False` (temp contract preserved on non-success).
4. `RefactorRequest.is_valid()` returns `False` for empty `target_modules` (mis-routing protection).

**Parity:**
- **Implementation Scope:** `src/adc_harness/manager/refactor.py`, `src/adc_harness/manager/loop.py` (refactor-mode branch)
- **Tests:**
  - `tests/test_manager_modes.py::test_refactor_mode_proof_success_terminates`
  - `tests/test_manager_modes.py::test_refactor_mode_mutates_on_type_mismatch_like_novel`
  - `tests/test_manager_modes.py::test_refactor_request_parses_from_handoff_instructions`
  - `tests/test_manager_modes.py::test_refactor_request_invalid_when_target_modules_empty`
  - `tests/test_manager_modes.py::test_temp_contract_path_for_uses_canonical_directory`
  - `tests/test_manager_modes.py::test_finalize_refactor_returns_true_only_on_proof_success`
