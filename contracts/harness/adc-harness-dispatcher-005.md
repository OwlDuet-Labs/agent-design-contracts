---
contract_id: "adc-harness-dispatcher-005"
title: "ADC Typed Harness — CQRS Dispatcher and Agent-Runtime Integration"
author: "OwlDuet-Labs"
status: "proposed"
version: 1.0
created_date: "2026-04-25"
last_updated: "2026-04-25"
---

### [Rationale: CQRS Agent Architecture] <adc-harness-dispatcher-rat-01>
Contracts `adc-harness-core-001.md` / `adc-harness-runtime-002.md` / `adc-harness-manager-004.md` together specify a deterministic Compiler and a single planner-tier Actor that drives it. They are silent on a higher question: when a user prompt arrives in an agent runtime (Claude Code, OpenClaw, Hermes, custom IDE shells), which agent should handle it? Today the answer is "always the manager," which forces a planner-tier model to triage read-only audit questions and to handle one-shot routine commands — burning the most expensive tier on the cheapest work and inviting it to write code on read-only requests.

This contract applies **CQRS (Command Query Responsibility Segregation)** at the agent layer. A user prompt is classified into one of three intent shapes, each with a distinct execution constellation:

- **Query** (read-only, audit, explanation, search) → `Analyst` — read-only toolset, planner-tier model on long context, ZERO mutation authority.
- **Routine Command** (execute an existing ADC contract end-to-end) → `HarnessManager` in routine mode — cheap-tier model, contract-file-only write authority via `invoke_adc_compiler`, no architectural drafting.
- **Novel Command** (architect a new feature, draft a new contract, then compile it) → `HarnessManager` in novel mode — planner-tier model, full three-phase Actor cognition, draft-then-compile.

The triage front-door is itself an agent — `Dispatcher` — but a *minimal* one: a stateless intent classifier on the cheapest model tier, with exactly one tool (`handoff_to_agent`). It never answers the user. It only routes.

**Why CQRS beats event-bus broadcast:** An event-bus model (every agent listens, the loudest wins) would re-introduce exactly the non-local effects `[Constraint: No Event Hooks] <adc-harness-core-constraint-01>` exists to forbid. CQRS keeps every flow synchronous and statically traceable: prompt → classify → handoff → handler. One arrow per step, all knowable at design time.

**Why the same agent for both Command paths:** The mode flag distinguishes routine from novel, but the constraints (`Actor Does Not Code`, `Synchronous Manager`, `Coproducts Only at the Bridge`, `Bounded Mutation Budget`) are identical. Splitting into two physical agents would duplicate every constraint and every Parity row for no design benefit. Routine mode is the novel-mode loop with PHASE 2 (drafting) skipped — see `[Agent: HarnessManager] <adc-harness-manager-agent-01>` operating-modes section.

**Hook subversion as a property of the architecture:** The agent runtime's event bus (post-tool-call hooks, transcript subscribers, side-channel notifiers) is *contractually inactive* during the synchronous Python span of `invoke_adc_compiler`. This is not a runtime feature we hope for; it is a constraint we encode as `[Constraint: Hook Subversion] <adc-harness-dispatcher-cons-01>` and that runtime adapters in `[Implementation: Runtime Adapters] <adc-harness-dispatcher-impl-01>` MUST honor. It is the architectural mechanism that lets the harness's deterministic guarantees survive crossing into a fundamentally asynchronous host.

### [Implementation: Runtime Adapters] <adc-harness-dispatcher-impl-01>
The dispatcher and its constellation of agents are runtime-agnostic. The core contract — agents, tools, intent classification, hook-subversion invariant — is specified independently of any specific agent runtime. Concrete adapter modules live alongside the harness:

- `src/adc_harness/adapters/claude_code.py` — Default Claude Code adapter. Maps `Dispatcher` to a top-level `.claude/agents/dispatcher.md` with `handoff_to_agent` implemented via the Task tool (sub-agent invocation). Hook-subversion: declare the harness compiler subprocess as "exempt from PostToolUse hooks" in the adapter's settings layer.
- `src/adc_harness/adapters/openclaw.py` — OpenClaw (Claude Code's harness for sub-agents) adapter. `handoff_to_agent` maps to OpenClaw's sub-agent spawn primitive; the parent agent suspends until the sub-agent's terminal message returns.
- `src/adc_harness/adapters/hermes.py` — Hermes adapter (similar agent shell). `handoff_to_agent` maps to Hermes's analogous control-transfer primitive.

The adapters are thin: each must implement (a) registration of the `Dispatcher`, `Analyst`, and `HarnessManager` agents under the runtime's agent-discovery mechanism, (b) the `handoff_to_agent` primitive in terms of the runtime's control-transfer call, and (c) suppression of host event-bus side effects during a `[Tool: Runtime CLI Entry] <adc-harness-runtime-tool-02>` invocation. Each adapter MUST conform to the Python `Protocol` defined in `[Tool: RuntimeAdapter] <adc-harness-dispatcher-tool-03>` — that block is the formal binding target. Concrete adapter contracts (one per runtime) are deferred future work; the interface they implement is fully specified by `[Tool: RuntimeAdapter] <adc-harness-dispatcher-tool-03>`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/adapters/`
  - `src/adc_harness/adapters/claude_code.py`
  - `src/adc_harness/adapters/openclaw.py`
  - `src/adc_harness/adapters/hermes.py`
- **Tests:**
  - `tests/adapters/test_claude_code_adapter.py`
  - `tests/adapters/test_openclaw_adapter.py`
  - `tests/adapters/test_hermes_adapter.py`

---

### [Diagram: Constellation Topology] <adc-harness-dispatcher-diag-01>
The synchronous control-flow graph from a user prompt to the harness Compiler. Every node is an ADC ID; every arrow is a direct synchronous call (no event bus, no async).

```mermaid
flowchart TD
  U["User Prompt"] --> D["adc-harness-dispatcher-agent-01<br/>Dispatcher"]
  D -->|"RoutedIntent.Query"| A["adc-harness-dispatcher-agent-02<br/>Analyst"]
  D -->|"RoutedIntent.RoutineCommand"| MR["adc-harness-manager-agent-01<br/>HarnessManager (routine mode)"]
  D -->|"RoutedIntent.NovelCommand"| MN["adc-harness-manager-agent-01<br/>HarnessManager (novel mode)"]
  MR --> L["adc-harness-dispatcher-tool-02<br/>list_adc_contracts"]
  MR --> B["adc-harness-manager-tool-01<br/>invoke_adc_compiler"]
  MN --> B
  B --> R["adc-harness-runtime-tool-02<br/>Runtime CLI Entry"]
  R --> RT["adc-harness-runtime-agent-02<br/>HarnessRuntime"]
  A -.->|"read-only"| FS[("Filesystem<br/>(read-only)")]
  D -->|"handoff_to_agent"| HA["adc-harness-dispatcher-tool-01<br/>handoff_to_agent"]
  HA -.-> A
  HA -.-> MR
  HA -.-> MN
```

**Parity:**
- **Implementation Scope:** Diagram is documentation-only; no code parity. Validated by review against the topology above.
- **Tests:** None (diagram is non-executable).

---

### [DataModel: RoutedIntent] <adc-harness-dispatcher-dm-01>
The Coproduct emitted by `[Algorithm: IntentClassification] <adc-harness-dispatcher-algo-01>`. Bounds every classification result to one of five statically-known shapes, mirroring the `ComputationResult` discipline at the agent layer.

```python
RoutedIntent = Union[
    Query,
    RoutineCommand,
    NewContract,
    RefineContract,
    RefactorIntoExisting,
]
```

**Phase 8.5.7 expansion.** The original three-variant Coproduct (`Query | RoutineCommand | NovelCommand`) conflated three structurally distinct command shapes inside `NovelCommand`: drafting a brand-new contract (planner-tier work), refining an existing contract (cheaper-tier work), and refactoring across existing modules (mixed-tier work, requires temp coordination contract). Routing all three to `contract_writer` at planner-tier wasted dollars on tasks that should have been routed to cheaper agents. The expanded Coproduct splits these into three explicit variants. `NovelCommand` is preserved as a deprecated alias of `NewContract` for back-compat (same class; `isinstance` and `case NovelCommand():` arms continue to work).

**Variant: `Query`**
- `prompt: str` — Verbatim user prompt to forward to the Analyst (defaults to "")
- `read_paths: tuple[str, ...]` — Optional pre-resolved file/dir paths the Analyst should focus on; empty tuple means "analyst infers" (defaults to `()`)
- `rationale: str` — One-line explanation of why this was classified as a Query (for trace logs; defaults to "")

**Variant: `RoutineCommand`**
- `prompt: str` — Verbatim user prompt (defaults to "")
- `target_contract_id: str` — The ADC `contract_id` the dispatcher resolved from the prompt (e.g., `"adc-harness-runtime-002"`); empty string means the manager must list-and-disambiguate (defaults to "")
- `rationale: str` — One-line explanation (defaults to "")

**Variant: `NewContract`** *(was `NovelCommand` pre-Phase-8.5.7; alias preserved)*
- `prompt: str` — Verbatim user prompt (defaults to "")
- `working_directory: str` — Absolute path to the project root; the manager will draft contracts under `contracts/` here (defaults to "")
- `rationale: str` — One-line explanation (defaults to "")
- **Required field for LLM dispatcher:** `working_directory` (LLM tool-schema enforcement)

**Variant: `RefineContract`** *(new in Phase 8.5.7)*
- `prompt: str` — Verbatim user prompt (defaults to "")
- `target_contract_id: str` — The ADC `contract_id` being refined; MUST be non-empty when constructed by the dispatcher (defaults to "")
- `rationale: str` — One-line explanation (defaults to "")
- **Required field for LLM dispatcher:** `target_contract_id` (schema rejects empty)
- **Routes to:** `HarnessManager` mode=`refine` → `roles/refiner.md` (cheaper-tier)

**Variant: `RefactorIntoExisting`** *(new in Phase 8.5.7)*
- `prompt: str` — Verbatim user prompt (defaults to "")
- `target_modules: tuple[str, ...]` — File paths or contract ids being refactored; MUST be non-empty when constructed by the dispatcher (defaults to `()`)
- `rationale: str` — One-line explanation (defaults to "")
- **Required field for LLM dispatcher:** non-empty `target_modules` (schema rejects empty list)
- **Routes to:** `HarnessManager` mode=`refactor` → `roles/refactorer.md` (mixed-tier)

**Functional Design Note:** All five variants are `@dataclass(frozen=True, slots=True)`. Defaults eliminate Optional. Consumers MUST dispatch via `match/case` and MUST cover all five variants — `case _:` fallthrough that does not raise is forbidden, mirroring `[Constraint: Coproducts Only] <adc-harness-core-constraint-03>`. The `MatchExhaustivenessChecker`'s default registry tracks all five canonical names; old code using `case NovelCommand():` continues to satisfy exhaustiveness because the runtime type IS `NewContract`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/dispatcher/intents.py::RoutedIntent`, `src/adc_harness/dispatcher/intents.py::Query`, `src/adc_harness/dispatcher/intents.py::RoutineCommand`, `src/adc_harness/dispatcher/intents.py::NewContract`, `src/adc_harness/dispatcher/intents.py::RefineContract`, `src/adc_harness/dispatcher/intents.py::RefactorIntoExisting`
- **Tests:**
  - `tests/test_dispatcher_intents.py::test_all_variants_are_frozen_dataclasses`
  - `tests/test_dispatcher_intents.py::test_match_exhaustiveness`
  - `tests/test_dispatcher_intents.py::test_novel_command_is_alias_of_new_contract`
  - `tests/test_dispatcher_intents.py::test_routed_intent_variants_tuple_listed`

---

### [Agent: Dispatcher] <adc-harness-dispatcher-agent-01>
The triage gateway. Stateless, single-tool, lowest-tier model. Every user prompt entering the harness-equipped runtime hits the Dispatcher first.

**Persona:** Stateless intent classifier. Reads the prompt; classifies into `RoutedIntent`; calls `handoff_to_agent`. Has no memory across invocations. Has no opinions. Has no role in implementation.

**Model Tier:** `routine_coding` — routed through `[Tool: DynamicModelRouter] <adc-harness-core-tool-01>`. Cheap tier (Haiku 4.5 in production per Phase 8.5.7; Flash/local model elsewhere) is sufficient because the classification surface is small and well-defined.

**Phase 8.5.7 — LLM-first with rule-based fallback.** The dispatcher's primary classification path is `[Algorithm: LLMBased Classification] <adc-harness-dispatcher-algo-03>` (one Haiku 4.5 call through `[Tool: route_to_agent] <adc-harness-dispatcher-tool-04>`). The rule-based classifier (`[Algorithm: IntentClassification] <adc-harness-dispatcher-algo-01>`) survives as the fail-closed fallback for offline / CI / schema-violation paths. Both produce the same `RoutedIntent` Coproduct so callers cannot crash on the variant. The dispatcher's `handoff_to_agent` call shape is unchanged.

**Tool Whitelist:** Exactly one tool — `[Tool: handoff_to_agent] <adc-harness-dispatcher-tool-01>`. The dispatcher CANNOT call `read_file`, `run_bash`, `invoke_adc_compiler`, `list_adc_contracts`, or any other tool. This is enforced by the runtime adapter's tool registration: only `handoff_to_agent` is exposed to the dispatcher's session.

**Thinking Process:**

```
def dispatch(user_prompt: str, context: DispatcherContext) -> None:
  # Phase 8.5.7: LLM-first; rule-based fallback. Both produce RoutedIntent.
  intent = LLMDispatcher(client).classify(user_prompt)
  # ^ See [Algorithm: LLMBased Classification] <adc-harness-dispatcher-algo-03>

  match intent:
    case Query(prompt=p, read_paths=paths, rationale=r):
      handoff_to_agent(
        target="analyst",
        instructions={"prompt": p, "read_paths": paths, "rationale": r},
      )
    case RoutineCommand(prompt=p, target_contract_id=cid, rationale=r):
      handoff_to_agent(
        target="harness_manager",
        instructions={"mode": "routine", "prompt": p, "target_contract_id": cid, "rationale": r},
      )
    case NewContract(prompt=p, working_directory=wd, rationale=r):
      handoff_to_agent(
        target="harness_manager",
        instructions={"mode": "novel", "prompt": p, "working_directory": wd, "rationale": r},
      )
    case RefineContract(prompt=p, target_contract_id=cid, rationale=r):
      handoff_to_agent(
        target="harness_manager",
        instructions={"mode": "refine", "prompt": p, "target_contract_id": cid, "rationale": r},
      )
    case RefactorIntoExisting(prompt=p, target_modules=mods, rationale=r):
      handoff_to_agent(
        target="harness_manager",
        instructions={"mode": "refactor", "prompt": p, "target_modules": list(mods), "rationale": r},
      )
  # Dispatcher's session ends. Control transferred. No follow-up turn.
```

**Hard Constraints (re-affirmation):**
- MUST be stateless. (`[Constraint: Dispatcher Stateless] <adc-harness-dispatcher-cons-02>`)
- MUST NOT answer the user directly. The terminal action of every dispatch is a `handoff_to_agent` call.
- MUST NOT classify-and-then-also-call other tools. Classification + handoff is one atomic dispatch.
- MUST default ambiguous prompts to `Query`. Read-only is always safe; mutation requires confidence.

**Parity:**
- **Role Prompt:** `roles/dispatcher.md` — short prompt that drives the classifier-tier LLM session
- **Implementation Scope:**
  - `src/adc_harness/dispatcher/__init__.py`
  - `src/adc_harness/dispatcher/intents.py`
  - `src/adc_harness/dispatcher/classify.py` — pure-function classifier used as a fast-path before LLM dispatch
- **Tests:**
  - `tests/test_dispatcher.py::test_dispatcher_routes_query_intent`
  - `tests/test_dispatcher.py::test_dispatcher_routes_routine_command_intent`
  - `tests/test_dispatcher.py::test_dispatcher_routes_novel_command_intent`
  - `tests/test_dispatcher.py::test_dispatcher_defaults_ambiguous_to_analyst`
  - `tests/test_dispatcher.py::test_dispatcher_has_only_handoff_tool`

---

### [Agent: Analyst] <adc-harness-dispatcher-agent-02>
The read-only query handler. Receives `Query` handoffs from the dispatcher. Responds in natural language; CANNOT mutate code, contracts, or git state.

**Persona:** Disciplined reader. Audits, explains, and summarizes. Quotes specific files and line numbers. Never proposes mutations as a side-effect of being asked a question — proposed mutations require the user to issue a Command-class prompt, which routes to `HarnessManager`.

**Model Tier:** `complex_logic` — routed through `[Tool: DynamicModelRouter] <adc-harness-core-tool-01>`. Big-context-window mid-tier model (Sonnet/Pro) is appropriate: audits frequently require reading 50+ files, but the reasoning is fundamentally analytical, not architectural.

**Tool Whitelist (read-only, locked at registration time):**
- `read_file(path: str) -> str`
- `read_dir(path: str) -> tuple[str, ...]`
- `search_codebase(query: str, path: str = ".") -> tuple[str, ...]` — backed by ripgrep through `[Tool: SandboxedEnvironment] <adc-harness-core-tool-02>`
- `run_bash_readonly(cmd: list[str]) -> str` — accepts ONLY a fixed allowlist of read-only commands: `git log`, `git diff`, `git show`, `git status`, `ls`, `cat`, `head`, `tail`, `grep`, `rg`, `find` (with no `-exec`/`-delete`), `wc`. Any other command is rejected before invocation. This too routes through `SandboxedEnvironment`.

**Hard Constraints (re-affirmation):**
- ZERO mutation tools. The analyst CANNOT call `invoke_adc_compiler`, `git commit`, `git reset`, `git checkout`, file-write tools, or any subprocess that produces side-effects on the workspace. (`[Constraint: Read-Only Analyst] <adc-harness-dispatcher-cons-03>`)
- The toolset is locked at agent registration time. Runtime expansion is forbidden — adapters MUST refuse to attach additional tools to an Analyst session.
- Response is always natural-language analysis directed at the user. The Analyst's session terminates with its message; it does not hand off further.

**Parity:**
- **Role Prompt:** `roles/analyst.md`
- **Implementation Scope:**
  - `src/adc_harness/dispatcher/analyst.py` — registration, tool-whitelist enforcement
  - `src/adc_harness/dispatcher/readonly_bash.py` — allowlist enforcement for `run_bash_readonly`
- **Tests:**
  - `tests/test_analyst.py::test_analyst_toolset_excludes_mutation_tools`
  - `tests/test_analyst.py::test_analyst_run_bash_rejects_non_allowlisted_command`
  - `tests/test_analyst.py::test_analyst_terminates_with_user_message`
  - `tests/test_analyst.py::test_analyst_toolset_immutable_after_registration`

---

### [Tool: handoff_to_agent] <adc-harness-dispatcher-tool-01>
The agent-runtime equivalent of `[Tool: invoke_adc_compiler] <adc-harness-manager-tool-01>` — a synchronous control-transfer primitive that suspends the calling agent and resumes the target with a structured instructions payload. Same synchronous-DAG discipline as the harness, applied at the agent layer.

**Interface:**
```python
def handoff_to_agent(
    target: str,                          # "analyst" | "harness_manager"
    instructions: dict[str, Any],         # structured payload — mode, prompt, paths, etc.
) -> None
```

Returns `None` because control is transferred, not borrowed. The caller's session is over the moment this tool returns.

**Semantics:**
1. **Synchronous transfer.** The runtime adapter halts the caller's turn and invokes the target agent with `instructions` as its initial context. The caller's turn does NOT resume after the target completes — `handoff_to_agent` is a tail call, not a function call.
2. **Validated target.** The runtime adapter MUST reject `target` strings outside `{"analyst", "harness_manager"}`. An unknown target is a hard failure surfaced to the user.
3. **Structured instructions only.** The `instructions` payload MUST be JSON-serializable. Free-text instructions are forbidden; the dispatcher's classifier already structured them.
4. **No mid-flight mutation.** Once `handoff_to_agent` is invoked, the calling dispatcher's process state is immutable. There is no "interrupt the handoff."
5. **Mode-flag semantics for HarnessManager (Phase 8.5.7: 4 modes).** When `target == "harness_manager"`, `instructions["mode"]` MUST be one of `"routine" | "novel" | "refine" | "refactor"`. Each mode triggers a distinct branch of `[Agent: HarnessManager] <adc-harness-manager-agent-01>` — see that contract for the per-mode active-phase matrix and model-tier requirements. Required instruction fields by mode:
   - `"routine"`: `target_contract_id` (existing contract to execute verbatim)
   - `"novel"`: `working_directory` (where to draft the new contract)
   - `"refine"`: `target_contract_id` (existing contract to modify)
   - `"refactor"`: `target_modules` (list of file paths or contract ids being refactored)

**Behavior Constraints:**
- BLOCKING from the dispatcher's perspective: the dispatcher's session ends; it is not resumed. From the runtime's perspective, the target agent runs until its own session terminates (which may itself involve `invoke_adc_compiler` and the full Compiler loop).
- The implementation is delegated to the active runtime adapter (`[Implementation: Runtime Adapters] <adc-harness-dispatcher-impl-01>`). The adapter wraps the runtime's native sub-agent / control-transfer primitive in this signature.

**Parity:**
- **Implementation Scope:** `src/adc_harness/dispatcher/handoff.py::handoff_to_agent` — runtime-agnostic dispatcher; concrete control-transfer is delegated to adapters in `src/adc_harness/adapters/`
- **Tests:**
  - `tests/test_handoff.py::test_handoff_validates_target_string`
  - `tests/test_handoff.py::test_handoff_rejects_freeform_instructions`
  - `tests/test_handoff.py::test_handoff_mode_flag_required_for_manager`
  - `tests/test_handoff.py::test_handoff_does_not_resume_caller`

### [Tool: list_adc_contracts] <adc-harness-dispatcher-tool-02>
Discovery utility that returns the contract IDs and titles of every ADC contract under the project's `contracts/` directory. Used by `HarnessManager` in routine mode to resolve a user prompt onto an existing contract before calling `invoke_adc_compiler`. Also used by the dispatcher's classifier as a fast-path source-of-truth for routine-command detection.

**Interface:**
```python
def list_adc_contracts(root: str = "contracts/") -> tuple[ContractListing, ...]
```

Where `ContractListing` is a frozen dataclass:

- `contract_id: str` — The `contract_id` from the contract's frontmatter
- `title: str` — Human-readable title from frontmatter
- `path: str` — Absolute path to the contract file
- `status: str` — Frontmatter `status` field (`proposed | deferred | active | deprecated | superseded`)

**Behavior:**
1. Walks `root` recursively, finding every `.md` and `.yaml` file at any depth.
2. For each candidate file, parses the YAML front-matter (everything between the first two `---` delimiters). On parse failure, skips silently.
3. Requires both `contract_id` and `title` keys; files missing either are skipped silently.
4. Returns a deduplicated, alphabetically-sorted-by-`contract_id` tuple. Empty tuple is the legitimate "no contracts found" outcome.
5. Routes any filesystem reads through `[Tool: SandboxedEnvironment] <adc-harness-core-tool-02>` so timeouts and stdin-killing apply (consistent with `[Constraint: Paranoid I/O] <adc-harness-core-constraint-05>`).

**Parity:**
- **Implementation Scope:** `src/adc_harness/dispatcher/discovery.py::list_adc_contracts`, `src/adc_harness/dispatcher/discovery.py::ContractListing`
- **Tests:**
  - `tests/test_discovery.py::test_list_returns_all_contracts_under_root`
  - `tests/test_discovery.py::test_list_skips_files_missing_required_frontmatter`
  - `tests/test_discovery.py::test_list_handles_empty_root_without_error`
  - `tests/test_discovery.py::test_list_results_sorted_by_contract_id`
  - `tests/test_discovery.py::test_list_recognizes_status_field`

### [DataModel: EventBusToken] <adc-harness-dispatcher-dm-02>
Opaque handle returned by `RuntimeAdapter.suspend_event_bus()` and consumed by `RuntimeAdapter.resume_event_bus(token)`. The token's only contract is auditability + matched-pair enforcement: only the adapter that issued the token may accept it for resume.

- `created_by: str` — Stable adapter identifier (e.g., `"claude_code"`, `"openclaw"`, `"hermes"`). The same adapter MUST refuse a token whose `created_by` does not match its own identifier.
- `created_at: datetime` — UTC timestamp the token was minted, for trace logs.
- `opaque_payload: bytes` — Adapter-private state (e.g., a snapshot of the host runtime's hook registrations). Frontend code MUST treat this as opaque; only the issuing adapter inspects it.

**Functional Design Note:** Frozen dataclass with `slots=True`. `opaque_payload` is `bytes` (not `dict`) so the frontend cannot accidentally introspect or mutate adapter-private state. `created_by` is the matched-pair guard: an adapter receiving a token from a different adapter raises rather than restoring the wrong runtime's bus.

**Parity:**
- **Implementation Scope:** `src/adc_harness/adapters/__init__.py::EventBusToken`
- **Tests:**
  - `tests/adapters/test_protocol.py::test_event_bus_token_is_frozen`
  - `tests/adapters/test_protocol.py::test_token_rejected_by_foreign_adapter`

### [Tool: RuntimeAdapter] <adc-harness-dispatcher-tool-03>
The Python `Protocol` (PEP 544 structural type) every concrete runtime adapter MUST satisfy. Concrete adapters at `src/adc_harness/adapters/{claude_code,openclaw,hermes}.py` are deferred to future per-runtime contracts; this block specifies the interface those contracts MUST bind against. Defining the Protocol here gives the dispatcher, the manager-bridge, and the test suite a single, statically-checkable interface for runtime integration — replacing the implicit "adapter is whatever the file at this path does" with a typed contract.

**Interface (Python Protocol):**
```python
from typing import Protocol
import pathlib
from datetime import datetime

class RuntimeAdapter(Protocol):
    adapter_id: str  # stable string, e.g. "claude_code"

    def register_agent_profile(
        self,
        profile_name: str,                # "dispatcher" | "analyst" | "harness_manager"
        role_path: pathlib.Path,          # absolute path to the role markdown
        tier: str,                        # "planning" | "complex_logic" | "routine_coding"
        tool_whitelist: tuple[str, ...],  # exact toolset for this profile; locked at registration
    ) -> None: ...

    def dispatch_user_prompt(self, prompt: str) -> RoutedIntent: ...

    def handoff(
        self,
        target_profile: str,              # "analyst" | "harness_manager"
        instructions: dict,               # JSON-serializable; see [Tool: handoff_to_agent]
    ) -> ComputationResult: ...

    def suspend_event_bus(self) -> EventBusToken: ...

    def resume_event_bus(self, token: EventBusToken) -> None: ...

    def read_role_definition(self, profile_name: str) -> str: ...
```

**Method Semantics:**

1. `register_agent_profile(profile_name, role_path, tier, tool_whitelist)` — Loads a role markdown into the host runtime's native agent system. The adapter is responsible for translating `tier` into the host's model selection mechanism and for refusing any subsequent attempt to expand `tool_whitelist` (the toolset is locked at registration; runtime-side tool injection is forbidden — this is how `[Constraint: Read-Only Analyst] <adc-harness-dispatcher-cons-03>` survives crossing the runtime boundary).
2. `dispatch_user_prompt(prompt)` — Routes a user prompt through the dispatcher session. Returns the classification Coproduct `RoutedIntent` (`[DataModel: RoutedIntent] <adc-harness-dispatcher-dm-01>`). Synchronous; no streaming.
3. `handoff(target_profile, instructions)` — Performs the synchronous handoff from `[Tool: handoff_to_agent] <adc-harness-dispatcher-tool-01>`. Suspends the caller, runs the target profile to completion, returns the target's terminal `ComputationResult` (`[DataModel: ComputationResult] <adc-harness-core-datamodel-06>`). The adapter is the implementation of `handoff_to_agent` for its host runtime.
4. `suspend_event_bus()` — Invoked by `[Tool: invoke_adc_compiler] <adc-harness-manager-tool-01>` at the start of a Compiler subprocess run. Stops the host runtime's native event/hook system from firing (PostToolUse hooks, transcript subscribers, side-channel notifiers). Returns an `EventBusToken` (`[DataModel: EventBusToken] <adc-harness-dispatcher-dm-02>`) capturing the suspended state. This is the formal mechanism that enforces `[Constraint: Hook Subversion] <adc-harness-dispatcher-cons-01>`.
5. `resume_event_bus(token)` — Invoked after the Compiler subprocess returns. Restores normal event flow using the supplied token. The token's `created_by` field MUST match the adapter's `adapter_id`; a mismatch raises `EventBusTokenMismatchError` (defense against cross-talk between adapters in test environments). The adapter MUST refuse to resume a token it did not issue.
6. `read_role_definition(profile_name)` — Returns the markdown role text for the named profile. Read-only; used by audit logging and by the `[Tool: MatchExhaustivenessChecker] <adc-harness-runtime-tool-03>` when checking role-prompt-embedded match arms.

**Cross-References:**
- This Protocol is the formal binding target for the deferred concrete adapter contracts named in `[Implementation: Runtime Adapters] <adc-harness-dispatcher-impl-01>`.
- `suspend_event_bus`/`resume_event_bus` are the enforcement primitives behind `[Constraint: Hook Subversion] <adc-harness-dispatcher-cons-01>` — that constraint is now mechanical (token-pair around every Compiler run), not aspirational.
- The `tool_whitelist` parameter on `register_agent_profile` is the enforcement primitive behind `[Constraint: Read-Only Analyst] <adc-harness-dispatcher-cons-03>` and the dispatcher's single-tool guarantee in `[Agent: Dispatcher] <adc-harness-dispatcher-agent-01>`.

**Conformance Test Strategy:**
- A `FakeAdapter` test fixture in `tests/adapters/test_protocol.py` implements the Protocol with in-memory state. Every other adapter test (Claude Code, OpenClaw, Hermes — deferred) MUST pass the same conformance test suite, parameterized over the adapter under test.

**Parity:**
- **Implementation Scope:** `src/adc_harness/adapters/__init__.py::RuntimeAdapter` (Protocol definition)
- **Tests:**
  - `tests/adapters/test_protocol.py::test_protocol_methods_present`
  - `tests/adapters/test_protocol.py::test_register_locks_tool_whitelist`
  - `tests/adapters/test_protocol.py::test_dispatch_returns_routed_intent`
  - `tests/adapters/test_protocol.py::test_handoff_returns_computation_result`
  - `tests/adapters/test_protocol.py::test_suspend_resume_token_roundtrip`
  - `tests/adapters/test_protocol.py::test_resume_rejects_foreign_token`
  - `tests/adapters/test_protocol.py::test_read_role_definition_returns_markdown`

**Note on Concrete Adapters:** `src/adc_harness/adapters/claude_code.py`, `src/adc_harness/adapters/openclaw.py`, and `src/adc_harness/adapters/hermes.py` are deferred to future per-runtime contracts. Each concrete contract MUST cite this Protocol as its binding target and MUST include conformance tests that subclass `tests/adapters/test_protocol.py`.

---

### [Algorithm: IntentClassification] <adc-harness-dispatcher-algo-01>
The dispatcher resolves a user prompt to a `RoutedIntent` Coproduct variant via TWO complementary algorithms (Phase 8.5.7 split):

- **`[Algorithm: RuleBased Classification]`** — Pure deterministic regex-based decision tree. Used as a fast-path AND as the fail-closed fallback when the LLM dispatcher is unavailable (offline, missing API key, schema violations). Only emits the three pre-Phase-8.5.7 variants (`Query`, `RoutineCommand`, `NewContract`); structurally cannot distinguish refine-vs-refactor without model judgment.
- **`[Algorithm: LLMBased Classification]`** — Single Haiku 4.5 turn through one tool (`route_to_agent`). Emits the full 5-way Coproduct. Falls back to rule-based on any LLM failure or schema violation. Production primary path.

**Why split.** Hardcoded keyword regexes freeze the system designer's biases (e.g., "refactor X" was unparseable in the original 3-variant rule set — could mean any of three things) and rot as the contract corpus grows. A model picks the right slot from prompt context. The rule-based classifier survives as the deterministic safety net: zero LLM cost in CI, deterministic behavior on the same prompt across machines, no API key required.

**Inputs (both algorithms):**
- `prompt: str` — The verbatim user prompt
- `available_contracts: tuple[ContractListing, ...]` — Result of `list_adc_contracts()` for the active project

**Decision tree (priority order):**

```
classify_intent(prompt, available_contracts) -> RoutedIntent:

  # --- 1. Query class (highest priority — read-only is always safe) ---
  if matches_query_keywords(prompt):
    return Query(prompt=prompt, read_paths=extract_paths(prompt), rationale="matched query keyword")

  # --- 2. Routine command class — explicit reference to an existing contract ---
  for cl in available_contracts:
    if cl.contract_id in prompt or cl.title.lower() in prompt.lower():
      return RoutineCommand(
        prompt=prompt, target_contract_id=cl.contract_id,
        rationale=f"matched existing contract {cl.contract_id}",
      )

  if matches_routine_keywords(prompt) and len(available_contracts) > 0:
    return RoutineCommand(
      prompt=prompt, target_contract_id="",  # manager will list-and-disambiguate
      rationale="matched routine keyword without explicit contract id",
    )

  # --- 3. New-contract class — explicit architectural / new-feature language ---
  # Phase 8.5.7: emits NewContract (NovelCommand is a deprecated alias).
  # Rule-based classifier intentionally does NOT distinguish RefineContract
  # or RefactorIntoExisting — those require model judgment; the LLMDispatcher
  # handles the full 5-way classification. Rule-based stays the deterministic
  # fail-closed fallback.
  if matches_novel_keywords(prompt):
    return NewContract(
      prompt=prompt, working_directory=os.getcwd(),
      rationale="matched novel keyword",
    )

  # --- 4. Default: ambiguous prompt → Query (read-only is always safe) ---
  return Query(
    prompt=prompt, read_paths=(),
    rationale="ambiguous; defaulted to read-only analyst",
  )
```

**Keyword sets (case-insensitive substring/regex match):**

- **Query keywords:** `audit`, `review`, `explain`, `describe`, `what (is|does|are)`, `where (is|does|are)`, `why`, `how (does|do)`, `find`, `search`, `look (at|for)`, `show me`, `summarize`, `list (the|all)`, `inspect`.
- **Routine keywords:** `run`, `execute`, `compile (the|this)`, `apply (the|this)`, `re-?run`, `redo`, `do the`, `(use|invoke) the (existing|already)`.
- **Novel keywords:** `build`, `add (a|an|the) new`, `create (a|an|the) new`, `design`, `architect`, `draft`, `scaffold`, `implement (a|an) new`, `feature`, `from scratch`, `i want (to|a) new`.

**Edge cases:**
- A prompt that matches BOTH query AND novel keywords (e.g., "explain why we should add a new payment feature") — Query wins by priority. The user can re-prompt for the novel command if the analyst's response confirms intent.
- A prompt that matches BOTH routine AND novel keywords — Novel wins, because routine without an explicit contract reference is ambiguous and novel is the safer assumption (drafting a fresh contract is reversible; running the wrong existing contract may not be).
- Empty prompt — Returns `Query(prompt="", rationale="empty prompt; analyst will request clarification")`.

**Why pattern-first as fallback, LLM-first as primary:** A keyword regex is deterministic, debuggable, and free — but cannot distinguish refine-from-refactor-from-new without contextual judgment. The LLM dispatcher (`[Algorithm: LLMBased Classification] <adc-harness-dispatcher-algo-03>`) is primary in production; the rule-based classifier is the fail-closed fallback (network outage, schema violation, missing API key). Both produce the same `RoutedIntent` Coproduct so callers cannot crash on the variant.

**Parity:**
- **Implementation Scope:** `src/adc_harness/dispatcher/classify.py::classify_intent`
- **Tests:**
  - `tests/test_intent_classification.py::test_audit_keyword_routes_to_query`
  - `tests/test_intent_classification.py::test_explicit_contract_id_routes_to_routine`
  - `tests/test_intent_classification.py::test_novel_keyword_routes_to_novel`
  - `tests/test_intent_classification.py::test_ambiguous_prompt_defaults_to_query`
  - `tests/test_intent_classification.py::test_query_priority_over_novel_on_overlap`
  - `tests/test_intent_classification.py::test_novel_priority_over_routine_on_overlap`

### [Algorithm: LLMBased Classification] <adc-harness-dispatcher-algo-03>
Single-turn Haiku 4.5 LLM call through one tool (`route_to_agent`). Production primary path for the Dispatcher (Phase 8.5.7). Falls back to `[Algorithm: IntentClassification] <adc-harness-dispatcher-algo-01>` (the rule-based classifier) on any failure mode.

**Inputs:**
- `prompt: str` — The verbatim user prompt
- `available_contracts: tuple[ContractListing, ...]` — Optional discovery context (passed through to the fallback if used)
- `working_directory: str` — Optional default for `NewContract`'s `working_directory` field

**Algorithm (one LLM call per `classify`):**
```
def classify_via_llm(prompt, available_contracts, working_directory) -> RoutedIntent:
  if not prompt:
    return rule_based_fallback(prompt, available_contracts)  # short-circuit empty

  try:
    response = client.generate(
      context=[Message(role="user", content=prompt)],
      tools=[ROUTE_TO_AGENT_SCHEMA],   # see [Tool: route_to_agent]
      system=DISPATCHER_SYSTEM_PROMPT, # cache_control: ephemeral
    )
  except Exception as exc:
    return fallback_with_log(prompt, available_contracts, f"llm error: {exc!r}")

  if not response.tool_calls:
    return fallback_with_log(prompt, available_contracts, "no tool calls")

  call = response.tool_calls[0]
  if call.name != "route_to_agent":
    return fallback_with_log(prompt, available_contracts, f"wrong tool: {call.name}")

  try:
    return parse_route_to_agent_call(call.arguments, working_directory)
  except SchemaViolation as exc:
    return fallback_with_log(prompt, available_contracts, f"schema violation: {exc}")
```

**Per-variant schema enforcement (parser):**
- `target == "analyst"` → emit `Query(prompt, read_paths, rationale)`
- `target == "harness_manager"` requires `mode in {routine, novel, refine, refactor}`
  - `mode == "routine"` → REQUIRES non-empty `target_contract_id` → `RoutineCommand`
  - `mode == "novel"` → emit `NewContract(prompt, working_directory, rationale)`
  - `mode == "refine"` → REQUIRES non-empty `target_contract_id` → `RefineContract`
  - `mode == "refactor"` → REQUIRES non-empty `target_modules` (list of strings) → `RefactorIntoExisting`

Any required-field violation triggers the fallback (NOT a raise across the boundary).

**Fallback events trace:** The `LLMDispatcher` instance maintains a bounded ring buffer (max 100 entries) of fallback reasons. Tests assert on this; production observability surfaces it as a counter.

**System prompt caching:** The dispatcher system prompt + `route_to_agent` tool schema render into the cacheable prefix. Haiku 4.5 minimum cacheable prefix is 4096 tokens; the dispatcher prefix is roughly 800 tokens (system) + 600 tokens (tool schema) ≈ 1.4K, opportunistically cached. Hot dispatchers serving many classifications can pad with `available_contracts` listings to push the prefix above the 4K threshold.

**Parity:**
- **Implementation Scope:** `src/adc_harness/dispatcher/llm_classifier.py::LLMDispatcher`, `src/adc_harness/dispatcher/llm_classifier.py::DISPATCHER_SYSTEM_PROMPT`, `src/adc_harness/dispatcher/llm_classifier.py::build_haiku_dispatcher_system_block`
- **Tests:**
  - `tests/dispatcher/test_llm_classifier.py::test_routes_query_when_target_is_analyst`
  - `tests/dispatcher/test_llm_classifier.py::test_routes_routine_command_when_mode_routine`
  - `tests/dispatcher/test_llm_classifier.py::test_routes_new_contract_when_mode_novel`
  - `tests/dispatcher/test_llm_classifier.py::test_routes_refine_contract_when_mode_refine`
  - `tests/dispatcher/test_llm_classifier.py::test_routes_refactor_into_existing_when_mode_refactor`
  - `tests/dispatcher/test_llm_classifier.py::test_refine_without_target_contract_id_falls_back`
  - `tests/dispatcher/test_llm_classifier.py::test_refactor_without_target_modules_falls_back`
  - `tests/dispatcher/test_llm_classifier.py::test_network_exception_triggers_fallback`
  - `tests/dispatcher/test_llm_classifier.py::test_no_tool_calls_triggers_fallback`
  - `tests/dispatcher/test_llm_classifier.py::test_empty_prompt_uses_fallback_directly`
  - `tests/dispatcher/test_llm_classifier.py::test_haiku_dispatcher_system_block_attaches_cache_control`

### [Tool: route_to_agent] <adc-harness-dispatcher-tool-04>
The single tool exposed to the Haiku 4.5 dispatcher session. JSON-Schema-typed; covers all five `RoutedIntent` variants via a discriminated union on `target` + `mode`.

**Schema (Anthropic tool-use format):**
```json
{
  "name": "route_to_agent",
  "description": "Classify the user's prompt and route it to the correct agent. Pick exactly ONE target+mode combination from these five [...].",
  "input_schema": {
    "type": "object",
    "properties": {
      "target":              {"type": "string", "enum": ["analyst", "harness_manager"]},
      "mode":                {"type": "string", "enum": ["routine", "novel", "refine", "refactor"]},
      "prompt":              {"type": "string"},
      "target_contract_id":  {"type": "string"},
      "working_directory":   {"type": "string"},
      "target_modules":      {"type": "array", "items": {"type": "string"}},
      "read_paths":          {"type": "array", "items": {"type": "string"}},
      "rationale":           {"type": "string"}
    },
    "required": ["target", "prompt", "rationale"],
    "additionalProperties": false
  }
}
```

**Per-variant required fields (validator-enforced, NOT schema-enforced — JSON Schema lacks discriminated-union required-field enforcement):**

| Variant | Additional required field |
|---|---|
| `Query` (target=analyst) | none beyond top-level required |
| `RoutineCommand` (target=harness_manager, mode=routine) | `target_contract_id` (non-empty) |
| `NewContract` (target=harness_manager, mode=novel) | `working_directory` (defaults to `os.getcwd()` if omitted) |
| `RefineContract` (target=harness_manager, mode=refine) | `target_contract_id` (non-empty) |
| `RefactorIntoExisting` (target=harness_manager, mode=refactor) | `target_modules` (non-empty list) |

The validator (`_parse_route_to_agent_call` in `llm_classifier.py`) enforces these. Schema violations raise `_SchemaViolation` internally; the `LLMDispatcher` catches and falls back to the rule-based classifier.

**Parity:**
- **Implementation Scope:** `src/adc_harness/dispatcher/llm_classifier.py::ROUTE_TO_AGENT_SCHEMA`, `src/adc_harness/dispatcher/llm_classifier.py::_parse_route_to_agent_call`
- **Tests:**
  - `tests/dispatcher/test_llm_classifier.py::test_route_to_agent_schema_has_required_shape`
  - `tests/dispatcher/test_llm_classifier.py::test_routine_without_target_contract_id_falls_back`
  - `tests/dispatcher/test_llm_classifier.py::test_unknown_target_falls_back`
  - `tests/dispatcher/test_llm_classifier.py::test_unknown_mode_falls_back`

### [Algorithm: ReadOnlyBashSemantics] <adc-harness-dispatcher-algo-02>
Defines the deterministic shell-composition rules `run_bash_readonly` (`[Agent: Analyst] <adc-harness-dispatcher-agent-02>`) MUST enforce before invoking a child process. The Analyst's allowlist names individual commands (`git log`, `cat`, `rg`, etc.); this algorithm names which composition primitives are legal between them. Together they enforce `[Constraint: Read-Only Analyst] <adc-harness-dispatcher-cons-03>` and `[Constraint: Paranoid I/O] <adc-harness-core-constraint-05>`.

**Inputs:**
- `cmd: str` — The raw command string the Analyst's session passed to `run_bash_readonly`. (The wrapper accepts a string, not a `list[str]`, because pipeline composition is meaningful and tokenization happens inside the validator.)
- `allowlist: tuple[str, ...]` — Frozen tuple of permitted command head-tokens (default: `("git log", "git diff", "git show", "git status", "ls", "cat", "head", "tail", "grep", "rg", "find", "wc")`).
- `env_var_allowlist: tuple[str, ...]` — Frozen tuple of permitted environment variable names (default: `("PATH", "HOME", "USER", "PWD")`).

**Composition Rules (each rule is a hard reject on violation):**

1. **Pipelines (`|`)** — *Allowed.* Split on top-level `|` (respecting quoted segments); validate each segment independently against the allowlist. ALL segments MUST be allowlisted; any failed segment rejects the entire command.
2. **Output redirects (`>`, `>>`)** — *Banned.* These mutate the filesystem. Reject any command containing an unquoted `>` or `>>`.
3. **Input redirect (`<`)** — *Allowed.* Read-only by definition. The pointed file MUST be readable by the process; if not, the child's natural failure surfaces to the Analyst as a non-zero exit code.
4. **Command substitution (`$(...)`, backticks `` ` ``)** — *Banned outright.* Recursive evaluation defeats the allowlist (any allowlisted command could shell out to an unallowlisted one via substitution). Reject any command containing `$(` or backticks.
5. **Environment-variable expansion (`$VAR`, `${VAR}`)** — *Restricted.* Allowed only for variable names in `env_var_allowlist`. Any `$<NAME>` reference where `<NAME>` is not in the allowlist rejects the command.
6. **Background and job control (`&`, `;`, `&&`, `||`)** — *Banned.* One command per invocation. Pipelines via `|` are the only composition primitive. Reject any unquoted `&`, `;`, `&&`, or `||`.
7. **Globs (`*`, `?`, `[...]`)** — *Allowed.* Read-only by definition. The shell expands them; if the expansion is empty, the validator returns an explicit "empty glob expansion" error rather than running the command with literal-glob arguments (fail-closed).

**Validation Algorithm:**
```
def validate_readonly_bash(cmd: str, allowlist, env_var_allowlist) -> ValidationOutcome:
  if "$(" in cmd_unquoted(cmd) or "`" in cmd_unquoted(cmd):
    return ValidationOutcome(valid=False, error="command substitution forbidden")
  if any(op in cmd_unquoted(cmd) for op in (";", "&&", "||")) or has_unquoted_ampersand(cmd):
    return ValidationOutcome(valid=False, error="sequential/background operators forbidden")
  if has_unquoted(cmd, ">") or has_unquoted(cmd, ">>"):
    return ValidationOutcome(valid=False, error="output redirect forbidden")
  for var in extract_env_var_refs(cmd):
    if var not in env_var_allowlist:
      return ValidationOutcome(valid=False, error=f"env var ${var} not allowlisted")
  for segment in split_on_pipe(cmd):
    head = first_token(segment)  # respects quoting; e.g., "git log" matches as a 2-token head
    if head not in allowlist:
      return ValidationOutcome(valid=False, error=f"command head not allowlisted: {head}")
  for segment in split_on_pipe(cmd):
    if has_glob(segment) and expand_glob(segment) == ():
      return ValidationOutcome(valid=False, error="empty glob expansion")
  return ValidationOutcome(valid=True, error="")
```

**Cross-Reference:** This algorithm enforces `[Constraint: Paranoid I/O] <adc-harness-core-constraint-05>` (no shell side-effects) and `[Constraint: Read-Only Analyst] <adc-harness-dispatcher-cons-03>` (the Analyst tool envelope is mutation-free). Validated commands are dispatched through `[Tool: SandboxedEnvironment] <adc-harness-core-tool-02>` so timeouts and stdin-killing apply uniformly.

**Parity:**
- **Implementation Scope:** `src/adc_harness/dispatcher/bash_validator.py::validate_readonly_bash`, `src/adc_harness/dispatcher/bash_validator.py::ValidationOutcome`
- **Tests:**
  - `tests/dispatcher/test_bash_validator.py::test_pipeline_all_segments_allowlisted_passes`
  - `tests/dispatcher/test_bash_validator.py::test_pipeline_one_segment_unallowlisted_rejected`
  - `tests/dispatcher/test_bash_validator.py::test_output_redirect_rejected`
  - `tests/dispatcher/test_bash_validator.py::test_input_redirect_allowed`
  - `tests/dispatcher/test_bash_validator.py::test_command_substitution_rejected`
  - `tests/dispatcher/test_bash_validator.py::test_backtick_substitution_rejected`
  - `tests/dispatcher/test_bash_validator.py::test_allowlisted_env_var_allowed`
  - `tests/dispatcher/test_bash_validator.py::test_unallowlisted_env_var_rejected`
  - `tests/dispatcher/test_bash_validator.py::test_sequential_operator_rejected`
  - `tests/dispatcher/test_bash_validator.py::test_background_operator_rejected`
  - `tests/dispatcher/test_bash_validator.py::test_glob_expansion_allowed`
  - `tests/dispatcher/test_bash_validator.py::test_empty_glob_fails_closed`

### [TestScenario: ReadOnlyBash Composition Cases] <adc-harness-dispatcher-test-07>
Exercises the key composition cases of `[Algorithm: ReadOnlyBashSemantics] <adc-harness-dispatcher-algo-02>` end-to-end through the Analyst's `run_bash_readonly` envelope.

**Acceptance Command:**
```
pytest tests/dispatcher/test_bash_validator.py::test_composition_cases
```

**Pass Criteria (one assertion per row):**

| Input command | Outcome |
|---|---|
| `git log --oneline | head -20` | `valid=True` (both `git log` and `head` are allowlisted) |
| `git log > /tmp/out` | `valid=False` (output redirect banned) |
| `cat $(echo .env)` | `valid=False` (command substitution banned) |
| `ls && rm -rf /` | `valid=False` (sequential operator banned; secondary: `rm` unallowlisted) |
| `cat $HOME/.config` | `valid=True` (`$HOME` is allowlisted; `cat` is allowlisted) |
| `echo $SECRET_KEY` | `valid=False` (`$SECRET_KEY` not in env_var_allowlist; secondary: `echo` not allowlisted) |
| `git log -- *.py` | `valid=True` (glob expansion non-empty in a fixture tree containing `.py` files) |
| `git log -- *.nonexistent` | `valid=False` (empty glob expansion fails closed) |

**Parity:**
- **Implementation Scope:** `src/adc_harness/dispatcher/bash_validator.py`
- **Tests:** `tests/dispatcher/test_bash_validator.py::test_composition_cases`

---

### [Constraint: Hook Subversion] <adc-harness-dispatcher-cons-01>
While the harness Compiler subprocess (`[Tool: Runtime CLI Entry] <adc-harness-runtime-tool-02>`) is executing under `[Tool: invoke_adc_compiler] <adc-harness-manager-tool-01>`, the host agent runtime's event bus MUST NOT fire any hook (PostToolUse, PreToolUse, transcript-subscriber callbacks, side-channel notifiers, telemetry posts that are observable to other agents, or any other pub/sub event). The runtime adapter is responsible for enforcing this.

**Why this is required:** The harness's deterministic guarantees rest on the synchronous-DAG property from `[Constraint: No Event Hooks] <adc-harness-core-constraint-01>`. If a host hook fires mid-Compiler-run and (a) writes to the workspace, (b) mutates shared agent memory, or (c) injects a tool call into another active session, the State Monad and Intersection Type guarantees are silently violated — the Compiler's `WorkspaceManager.snapshot()` no longer reflects the only writer.

**Enforcement mechanism (per adapter):**
- **Claude Code adapter:** PostToolUse hooks bound to `Bash` and `Edit` MUST be configured with a matcher that excludes the harness compiler subprocess (e.g., the matcher checks the command does not start with `python -m adc_harness.runtime`). Adapter MUST emit a config that achieves this on `adc setup-mcp` / equivalent install path.
- **OpenClaw adapter:** OpenClaw's sub-agent spawn primitive already isolates the child's event bus; the adapter MUST NOT subscribe the child to the parent's bus during the compiler run.
- **Hermes adapter:** Equivalent isolation primitive must be applied at adapter-init time.

**Parity:**
- **Implementation Scope:** Enforced in each adapter under `src/adc_harness/adapters/`. A static check (`tests/adapters/test_hook_subversion.py`) asserts each adapter exposes a `compiler_run_isolation_active() -> bool` predicate that returns `True` while a compiler subprocess is in flight.
- **Tests:**
  - `tests/adapters/test_hook_subversion.py::test_claude_code_isolates_during_compiler_run`
  - `tests/adapters/test_hook_subversion.py::test_openclaw_isolates_during_compiler_run`
  - `tests/adapters/test_hook_subversion.py::test_hermes_isolates_during_compiler_run`

### [Constraint: Dispatcher Stateless] <adc-harness-dispatcher-cons-02>
The Dispatcher MUST NOT accumulate conversation state across invocations. Each user prompt is a fresh classification with no memory of prior dispatches. The Dispatcher's session-scoped context window MUST be cleared by the runtime adapter between dispatches.

**Why:** State accumulation creates classification drift — a Dispatcher that "remembers" the user previously asked for novel commands is biased toward classifying the next prompt as novel, even when the prompt is purely a query. CQRS demands per-request classification fidelity.

**Enforcement:**
- The adapter MUST construct a new Dispatcher session per dispatch.
- The Dispatcher's role prompt MUST NOT reference prior turns; the only context it consumes is the current prompt + the static `available_contracts` list.

**Parity:**
- **Implementation Scope:** `src/adc_harness/dispatcher/__init__.py` (per-call session construction), `roles/dispatcher.md` (no historical-context references)
- **Tests:** `tests/test_dispatcher.py::test_dispatcher_session_constructed_per_call`

### [Constraint: Read-Only Analyst] <adc-harness-dispatcher-cons-03>
The Analyst's tool set is locked at agent-registration time to a read-only allowlist. The runtime adapter MUST refuse any attempt to attach mutation-capable tools (file-write, `git commit`, `invoke_adc_compiler`, arbitrary `run_bash`) to an Analyst session.

**Lockdown manifest (the complete read-only toolset):**
- `read_file`, `read_dir`
- `search_codebase` (ripgrep via Sandbox)
- `run_bash_readonly` (allowlisted commands only — see `[Agent: Analyst] <adc-harness-dispatcher-agent-02>`)

**Why:** A user who issues a query expects an analytical response. An Analyst that silently mutates state on the side defeats user expectation and violates the CQRS separation. The lockdown is enforced at the adapter, not the role prompt — prompts can be social-engineered; tool registration cannot.

**Parity:**
- **Implementation Scope:** `src/adc_harness/dispatcher/analyst.py::ANALYST_READONLY_TOOLSET` (frozen tuple), `src/adc_harness/dispatcher/analyst.py::register_analyst` (validates that no additional tools are passed)
- **Tests:**
  - `tests/test_analyst.py::test_register_analyst_rejects_mutation_tools`
  - `tests/test_analyst.py::test_analyst_toolset_immutable_after_registration`

---

### [TestScenario: Audit Prompt Routes to Analyst] <adc-harness-dispatcher-test-01>
A read-only audit prompt produces a `Query` intent and the dispatcher hands off to the Analyst.

**Acceptance Command:**
```
pytest tests/test_dispatcher.py::test_audit_routes_to_analyst
```

**Pass Criteria:**
- Input prompt: `"audit auth routes for SQL injection risk"`
- `classify_intent` returns `Query(rationale=~"matched query keyword")`
- `handoff_to_agent` invoked with `target="analyst"`
- `target="harness_manager"` is NOT invoked

**Parity:**
- **Implementation Scope:** `src/adc_harness/dispatcher/classify.py`, `src/adc_harness/dispatcher/handoff.py`
- **Tests:** `tests/test_dispatcher.py::test_audit_routes_to_analyst`

### [TestScenario: Existing-Contract Prompt Routes to HarnessManager Routine Mode] <adc-harness-dispatcher-test-02>
A prompt that explicitly references an existing ADC contract produces a `RoutineCommand` intent.

**Acceptance Command:**
```
pytest tests/test_dispatcher.py::test_existing_contract_routes_to_routine_mode
```

**Pass Criteria:**
- Input prompt: `"run the existing payment-processor contract"` (with a fixture contract `adc-payment-processor-001` present under `contracts/`)
- `classify_intent` returns `RoutineCommand(target_contract_id="adc-payment-processor-001", rationale=~"matched existing contract")`
- `handoff_to_agent` invoked with `target="harness_manager"`, `instructions["mode"]=="routine"`, `instructions["target_contract_id"]=="adc-payment-processor-001"`

**Parity:**
- **Implementation Scope:** `src/adc_harness/dispatcher/classify.py`, `src/adc_harness/dispatcher/discovery.py`, `src/adc_harness/dispatcher/handoff.py`
- **Tests:** `tests/test_dispatcher.py::test_existing_contract_routes_to_routine_mode`

### [TestScenario: New-Feature Prompt Routes to HarnessManager Novel Mode] <adc-harness-dispatcher-test-03>
A prompt that asks for new functionality produces a `NewContract` intent (Phase 8.5.7: was `NovelCommand`; alias preserved).

**Acceptance Command:**
```
pytest tests/test_dispatcher.py::test_new_feature_routes_to_novel_mode
```

**Pass Criteria:**
- Input prompt: `"build a new Stripe webhook feature with idempotent retry"`
- `classify_intent` returns `NovelCommand(rationale=~"matched novel keyword")`
- `handoff_to_agent` invoked with `target="harness_manager"`, `instructions["mode"]=="novel"`

**Parity:**
- **Implementation Scope:** `src/adc_harness/dispatcher/classify.py`, `src/adc_harness/dispatcher/handoff.py`
- **Tests:** `tests/test_dispatcher.py::test_new_feature_routes_to_novel_mode`

### [TestScenario: Ambiguous Prompt Defaults to Analyst] <adc-harness-dispatcher-test-04>
A prompt that matches no keyword set produces a `Query` intent (safe default).

**Acceptance Command:**
```
pytest tests/test_dispatcher.py::test_ambiguous_defaults_to_analyst
```

**Pass Criteria:**
- Input prompt: `"the thing in the file we discussed"`
- `classify_intent` returns `Query(rationale=~"ambiguous")`
- `handoff_to_agent` invoked with `target="analyst"`
- No mutation-capable tool is even loaded into the resulting session

**Parity:**
- **Implementation Scope:** `src/adc_harness/dispatcher/classify.py`
- **Tests:** `tests/test_dispatcher.py::test_ambiguous_defaults_to_analyst`

### [TestScenario: Hook Subversion During Compiler Run] <adc-harness-dispatcher-test-05>
Validates `[Constraint: Hook Subversion] <adc-harness-dispatcher-cons-01>`: while the Compiler subprocess runs, no host event-bus hook fires.

**Acceptance Command:**
```
pytest tests/adapters/test_hook_subversion.py
```

**Pass Criteria:**
- A test harness registers a sentinel post-tool-use hook that increments a counter on every callback.
- Under each adapter (claude_code, openclaw, hermes), a fake `invoke_adc_compiler` call that spans 100ms is made.
- During the 100ms span, the sentinel counter MUST NOT increment.
- After the call returns, normal hook firing resumes (a subsequent post-tool-use does increment the counter).

**Parity:**
- **Implementation Scope:** `src/adc_harness/adapters/`, `src/adc_harness/dispatcher/handoff.py`
- **Tests:**
  - `tests/adapters/test_hook_subversion.py::test_claude_code_no_hooks_during_compiler`
  - `tests/adapters/test_hook_subversion.py::test_openclaw_no_hooks_during_compiler`
  - `tests/adapters/test_hook_subversion.py::test_hermes_no_hooks_during_compiler`

### [TestScenario: Dispatcher Has Only One Tool] <adc-harness-dispatcher-test-06>
Static check: the Dispatcher's session, regardless of adapter, exposes exactly one tool.

**Acceptance Command:**
```
pytest tests/test_dispatcher.py::test_dispatcher_session_exposes_only_handoff_tool
```

**Pass Criteria:**
- For each registered adapter, constructing a Dispatcher session yields a tool list of length 1.
- The single tool's name is `"handoff_to_agent"`.
- Attempts to register additional tools on the Dispatcher (via the adapter's tool-registration API) raise an explicit error.

**Parity:**
- **Implementation Scope:** `src/adc_harness/dispatcher/__init__.py`, `src/adc_harness/adapters/`
- **Tests:** `tests/test_dispatcher.py::test_dispatcher_session_exposes_only_handoff_tool`

### [TestScenario: Iterative Refinement Routes to RefineContract via parent_task_id] <adc-harness-dispatcher-test-08>
A task carrying `parent_task_id` metadata routes to `RefineContract` (mode=`refine`) WITHOUT invoking the LLM dispatcher. The bench adapter detects parent_task_id deterministically and calls HarnessManager directly.

**Acceptance Command:**
```
pytest swe_bench_adc/tests/test_adc_harness_adapter_iterative.py::test_run_routes_iterative_task_through_refinement_contract
```

**Pass Criteria:**
- Input task: `{"instance_id": "adc-task-001-1-add-pagination", "parent_task_id": "adc-task-001-rest-api", "problem_statement": "..."}`
- Adapter detects `parent_task_id` (top-level OR `adc_metadata.parent_task_id`).
- Parent workspace is copied to the iteration workspace; `__pycache__`, `.git` are excluded; `.venv` IS preserved.
- Dispatcher is SKIPPED (zero LLM calls for routing).
- Refinement contract has step 0 = `00_baseline_preservation_gate` (re-runs all preexisting tests).
- Result metadata includes `parent_task_id`, `dispatcher_skipped=True`, `mode="refine"`.

**Parity:**
- **Implementation Scope:** `swe_bench_adc/adapters/adc_harness_adapter.py::AdcHarnessAdapter.run` (parent_task_id branch), `swe_bench_adc/adapters/adc_harness_adapter.py::_build_refinement_contract`
- **Tests:**
  - `swe_bench_adc/tests/test_adc_harness_adapter_iterative.py::test_run_routes_iterative_task_through_refinement_contract`
  - `swe_bench_adc/tests/test_adc_harness_adapter_iterative.py::test_run_iterative_path_copies_parent_workspace`
  - `swe_bench_adc/tests/test_adc_harness_adapter_iterative.py::test_refinement_contract_has_baseline_gate_as_step_zero`

### [TestScenario: Refactor Prompt Routes to RefactorIntoExisting] <adc-harness-dispatcher-test-09>
A prompt with refactor intent + identifiable target modules routes to `RefactorIntoExisting` via the LLM dispatcher (Phase 8.5.7).

**Acceptance Command:**
```
pytest tests/dispatcher/test_llm_classifier.py::test_routes_refactor_into_existing_when_mode_refactor
```

**Pass Criteria:**
- Fake LLM client returns `route_to_agent(target="harness_manager", mode="refactor", target_modules=[...])`.
- Dispatcher emits a `RefactorIntoExisting` Coproduct variant.
- `target_modules` tuple is non-empty.
- Schema rejects `target_modules=[]` and triggers fallback to rule-based classifier.

**Parity:**
- **Implementation Scope:** `src/adc_harness/dispatcher/llm_classifier.py::LLMDispatcher`, `src/adc_harness/dispatcher/llm_classifier.py::_parse_route_to_agent_call`
- **Tests:**
  - `tests/dispatcher/test_llm_classifier.py::test_routes_refactor_into_existing_when_mode_refactor`
  - `tests/dispatcher/test_llm_classifier.py::test_refactor_without_target_modules_falls_back`

### [TestScenario: New-Architecture Prompt Routes to NewContract via Greenfield Path] <adc-harness-dispatcher-test-10>
A greenfield prompt (no parent_task_id, novel keywords matched) routes to `NewContract` (mode=`novel`) via the LLM dispatcher OR the rule-based fallback. Both paths produce the same variant; the test exercises the LLM-routed path.

**Acceptance Command:**
```
pytest tests/dispatcher/test_llm_classifier.py::test_routes_new_contract_when_mode_novel
```

**Pass Criteria:**
- Fake LLM client returns `route_to_agent(target="harness_manager", mode="novel", working_directory="/proj")`.
- Dispatcher emits a `NewContract` Coproduct variant.
- `working_directory` is propagated.
- Rule-based fallback (when LLM unavailable) also produces `NewContract` for novel-keyword prompts (the back-compat alias `NovelCommand` remains a re-export of `NewContract`).

**Parity:**
- **Implementation Scope:** `src/adc_harness/dispatcher/llm_classifier.py::LLMDispatcher`, `src/adc_harness/dispatcher/classify.py::classify_intent` (fallback path)
- **Tests:**
  - `tests/dispatcher/test_llm_classifier.py::test_routes_new_contract_when_mode_novel`
  - `tests/test_dispatcher_intents.py::test_novel_command_is_alias_of_new_contract`

---

### [Reference: Cross-Contract Anchors] <adc-harness-dispatcher-ref-01>
This contract depends on the following blocks defined in sibling contracts. Implementations MUST NOT duplicate the referenced types; they MUST import them.

- `[DataModel: ADCContract] <adc-harness-core-datamodel-01>` — the input type the Compiler accepts
- `[DataModel: ComputationResult] <adc-harness-core-datamodel-06>` — the Coproduct discipline `RoutedIntent` mirrors
- `[Constraint: No Event Hooks] <adc-harness-core-constraint-01>` — the global rule `Hook Subversion` extends across the runtime boundary
- `[Constraint: Coproducts Only] <adc-harness-core-constraint-03>` — the match-exhaustiveness discipline `RoutedIntent` inherits
- `[Tool: DynamicModelRouter] <adc-harness-core-tool-01>` — the router every agent in this contract uses for tier selection
- `[Tool: SandboxedEnvironment] <adc-harness-core-tool-02>` — the I/O envelope `list_adc_contracts` and `run_bash_readonly` route through
- `[Tool: Runtime CLI Entry] <adc-harness-runtime-tool-02>` — the subprocess the dispatcher's downstream Manager ultimately invokes
- `[Tool: invoke_adc_compiler] <adc-harness-manager-tool-01>` — the bridge tool whose synchronous span defines the hook-subversion window
- `[Agent: HarnessManager] <adc-harness-manager-agent-01>` — the four-mode handler (Phase 8.5.7: routine | novel | refine | refactor) that receives `RoutineCommand`, `NewContract`, `RefineContract`, and `RefactorIntoExisting` handoffs
