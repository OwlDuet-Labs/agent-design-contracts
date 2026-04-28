---
contract_id: refactor-9-scbench-impl
title: "Temporary Refactor: Phase 9 — SCBench Agent Plugin Implementation"
author: "ADC Refactorer Agent"
type: refactor
status: completed
target_contracts:
  - "adc-harness-scbench-009"
created_date: "2026-04-25"
completion_criteria:
  - "Stage 1: SCBench cloned to /Volumes/X10/owl/adc/slop-code-bench, `slop-code --help` works"
  - "Stage 1: Spot-check items 1, 2, 3 verified against actual SCBench source"
  - "Stage 2: src/adc_harness/scbench/ implemented per contract Parity sections"
  - "Stage 2: tests/scbench/ added (≥15 new tests), zero regressions vs 600 baseline"
  - "Stage 2: MatchExhaustivenessChecker registry extended with CheckpointOutcome"
  - "Stage 3: live smoke on file_backup (4 ckpts, Easy) under $10 cap, OR Stage 3 BLOCKED with zero spend if Docker/integration breaks"
---

## [Rationale: Why This Refactoring] <refactor-9-scbench-impl-rationale-01>

Phase 9 implements the SCBench Agent plugin per `contracts/harness/adc-harness-scbench-009.md`. The contract was authored before SCBench's real source had been read end-to-end, so three sentinel items were flagged for verification against actual SCBench source before implementation. This refactor records the resolution of each spot, the final architectural decisions, and the implementation/test plan.

## [Spot 1 Resolution: arXiv ID] <refactor-9-scbench-impl-spot-01>

**Contract claim (`adc-harness-scbench-ref-01`):** "arXiv:2603.24755" with a "citation hygiene flag" warning the ID is future-dated relative to arXiv's numbering scheme.

**Verification:** `/tmp/slop-code-bench-inspect/README.md` line 9 cites the same `arXiv:2603.24755` URL. The SCBench team uses this number on their own README.

**Resolution:** This is the canonical SCBench citation as published by upstream. The "future-dated" concern is technically correct (arXiv numbers don't reach 2603 until ~2126) but is a problem upstream owns, not this contract. The verifiable canonical citation that does NOT trip the flag is the **Zenodo DOI** (also from README line 7):

```
Zenodo DOI: 10.5281/zenodo.19257129  (badge ID 1118434028)
```

**Decision:** Implementation cites both ("arXiv:2603.24755 [as published by upstream]; Zenodo DOI 10.5281/zenodo.19257129"). Adc-labs does not propagate the citation hygiene flag — flagging the upstream's own citation in our trace would be noise.

## [Spot 2 Resolution: Session attribute name] <refactor-9-scbench-impl-spot-02>

**Contract claim (`adc-harness-scbench-cons-01`, `adc-harness-scbench-agent-01::setup`):** the plugin reads its workspace path from `session.workspace_path`.

**Verification:** Grep over `/tmp/slop-code-bench-inspect/src/slop_code/agent_runner/agents/miniswe.py` for `session.`:
```
581: self._env = self.build_environment(session.working_dir, session.spec)
582: for command in session.spec.setup.commands:
```

Grep over `/tmp/slop-code-bench-inspect/src/slop_code/execution/session.py`:
```
206:    @property
207:    def working_dir(self) -> Path:
208:        return self.workspace.working_dir
```

**Resolution:** The actual attribute is **`session.working_dir`** (a `pathlib.Path`), backed by `session.workspace.working_dir`. There is NO `session.workspace_path` attribute on `Session`. The contract's name is wrong.

**Decision:** Implementation uses `session.working_dir`. The contract block `adc-harness-scbench-agent-01::setup` says:
```python
self._workspace_path = pathlib.Path(session.workspace_path).resolve()
```
The implementation will use:
```python
self._workspace_path = pathlib.Path(session.working_dir).resolve()
```

The variable name `_workspace_path` (internal to `AdcHarnessAgent`) stays — only the source attribute changes. This is a one-line correction and does not require a contract revision (the contract's intent is clearly "the SCBench-managed workspace"; the wire-name was a placeholder).

A test under `tests/scbench/test_agent_lifecycle.py` constructs a fake `Session` exposing both `working_dir` and `spec` attributes per the real ABC.

## [Spot 3 Resolution: Plugin discovery mechanism] <refactor-9-scbench-impl-spot-03>

**Contract claim (`adc-harness-scbench-impl-02`):** entry-point discovery via `[project.entry-points."slop_code.agents"]` is offered as option (a), with options (b) `--plugin` flag and (c) PYTHONPATH wrapper as alternates. The contract says "verify against SCBench's source before final".

**Verification:** Read `/tmp/slop-code-bench-inspect/src/slop_code/agent_runner/registry.py` end-to-end. The registry has TWO functions: `register_agent_config` (called via `__init_subclass__` on `AgentConfigBase`) and `register_agent` (called manually at module level). It uses two simple `dict` mappings (`_CONFIG_REGISTRY`, `_AGENT_REGISTRY`). NO `pkg_resources`, NO `importlib.metadata.entry_points`, NO `--plugin` flag, NO discovery loop.

Read `/tmp/slop-code-bench-inspect/src/slop_code/agent_runner/agents/__init__.py`. Every built-in agent is hardcoded:
```python
from slop_code.agent_runner.agents.claude_code import ClaudeCodeAgent
from slop_code.agent_runner.agents.codex import CodexAgent
# ...
```

This `__init__.py` is what triggers the side-effect imports that populate the registries. Without that hardcoded import line, the agent's module never loads, `register_agent` is never called, and `slop-code run --agent adc_harness` raises `KeyError: 'Unknown agent type: adc_harness'`.

**Resolution:** SCBench requires either:
1. **Fork SCBench** and add `from slop_code.agent_runner.agents.adc_harness import AdcHarnessAgent` to its `__init__.py`. Highest fidelity; permanent solution.
2. **Inject our module via `PYTHONPATH` + a wrapper script** that imports `adc_harness.scbench` BEFORE invoking `slop-code`. This causes our `register_agent("adc_harness", ...)` to fire BEFORE SCBench's `__init__.py` completes its `_build_agent_config_type()` call. Tested working at runtime via `python -c "import adc_harness.scbench; from slop_code.agent_runner import ..."`.
3. **Monkey-patch SCBench's `agents/__init__.py` at install time.** Brittle.

**Decision:** Stage 2 implements approach (2) — wrapper script `scripts/run_scbench_with_adc.sh` that imports our module before launching `slop-code`. This avoids forking SCBench during Phase 9. If the wrapper proves fragile in Stage 3, fallback to fork.

The wrapper looks like:
```bash
#!/usr/bin/env bash
set -euo pipefail
# Pre-import our agent so registries are populated before SCBench's __init__.py.
exec uv run --with-editable /Volumes/X10/owl/adc/adc-labs python -c "
import adc_harness.scbench  # populates _AGENT_REGISTRY and _CONFIG_REGISTRY
from slop_code.entrypoints.cli import app
app()
" "$@"
```

Stage 2 will also document a SCBench-fork pathway as the upstream-PR target for Phase 10, NOT Phase 9.

**Caveat for Stage 3:** The wrapper bypasses `slop-code` entry-point shim. If the `slop-code` CLI's hydra config-loading depends on import order beyond the registry, the wrapper will fail at parse time. Stage 3 tests this empirically; if it breaks, falls back to a small SCBench fork (5 LOC change to `agents/__init__.py`).

## [SCBench Install State] <refactor-9-scbench-impl-install-01>

- `git clone --depth 1 https://github.com/SprocketLab/slop-code-bench.git /Volumes/X10/owl/adc/slop-code-bench` — done.
- `cd /Volumes/X10/owl/adc/slop-code-bench && uv sync` — done; 100s; clean.
- `uv run slop-code --help` — works; lists `run`, `eval`, `problems`, etc.
- `uv run slop-code problems ls` — works; returns ~50 problems.
- **Smallest 4-checkpoint Easy problem: `file_backup`** (4 chk, Easy). Smoke target.
- `docker ps` — **FAILS** (Docker daemon not running). Stage 3 BLOCKED until Docker is up; Stages 1+2 unaffected.

## [Stage 2 Implementation Plan] <refactor-9-scbench-impl-stage-02>

### Files created in adc-labs:
- `src/adc_harness/scbench/__init__.py` — re-exports `AdcHarnessAgent`, `ScbenchAgentConfig`, `CheckpointSuccess`, `CheckpointFailure`, `CheckpointBudgetCapped`. Triggers `register_agent("adc_harness", ...)` at module-import time when SCBench is installed; otherwise the import fails with a clean `ImportError("install with [scbench] extra")`.
- `src/adc_harness/scbench/agent.py` — `AdcHarnessAgent` lifecycle.
- `src/adc_harness/scbench/config.py` — `ScbenchAgentConfig` Pydantic-derived class.
- `src/adc_harness/scbench/outcomes.py` — `CheckpointOutcome` Coproduct (3 variants).
- `src/adc_harness/scbench/translation.py` — `translate_checkpoint_to_contract`.
- `src/adc_harness/scbench/usage.py` — `trace_summary_to_token_usage`, `apply_outcome_to_usage_tracker`.
- `src/adc_harness/scbench/artifacts.py` — `serialize_boundary_artifacts`, `_truncate_summary_text_fields`.
- `scripts/run_scbench_with_adc.sh` — wrapper per Spot 3 decision.

### Tests created (target: 15-25 new tests):
- `tests/scbench/__init__.py`
- `tests/scbench/conftest.py` — fake `Session`, fake `guarded_invoke`, scripted `_ScbenchModel`/`_ScbenchCredential` shims.
- `tests/scbench/test_outcomes.py` — Coproduct shape, frozen, slots, exhaustiveness registry hit (5 tests).
- `tests/scbench/test_translation.py` — 2-step vs 3-step, baseline gate `expected_outputs`, complexity, global rules, truncation, success_command (6-7 tests).
- `tests/scbench/test_usage.py` — TokenUsage field mapping, `reasoning=0`, cost from summary, steps=turn_count, exhaustive match, partial-cost on failure (6 tests).
- `tests/scbench/test_artifacts.py` — three files emitted, trace verbatim, contract verbatim, summary well-formed, free-text truncation, numeric verbatim, missing-trace empty-dest (7 tests).
- `tests/scbench/test_agent.py` — lifecycle smoke, ProofSuccess→Success, BudgetCap→CapppedVariant, panic-distinct-from-cap, workspace persistence across checkpoints, exhaustive run-match (5-6 tests).
- `tests/scbench/test_static.py` — `MatchExhaustivenessChecker` over `agent.py` + `usage.py`, no `docker` import (3 tests).

### MatchExhaustivenessChecker registry extension:
Add to `src/adc_harness/_test_utils/match_check.py::DEFAULT_VARIANT_REGISTRY`:
```python
"CheckpointOutcome": (
    "CheckpointSuccess",
    "CheckpointFailure",
    "CheckpointBudgetCapped",
),
```

### SCBench import strategy:
**try/except wrapper.** SCBench is installed at a different filesystem location (`/Volumes/X10/owl/adc/slop-code-bench/.venv/`) under `uv` not `pip`. adc-labs's `.venv/bin/python` does not have `slop_code` on path. Therefore:

```python
# src/adc_harness/scbench/agent.py
try:
    from slop_code.agent_runner.agent import Agent, AgentConfigBase
    from slop_code.agent_runner.registry import register_agent
    from slop_code.agent_runner.models import (
        AgentCostLimits, ModelDefinition, ProviderCredential,
        ThinkingPreset, APIPricing, TokenUsage, UsageTracker,
    )
    SCBENCH_AVAILABLE = True
except ImportError:
    SCBENCH_AVAILABLE = False
    # Define minimal Protocol/stub types so adc-labs's tests can import the
    # module without SCBench installed. Tests that instantiate AdcHarnessAgent
    # use the Protocol surface; tests that exercise the registration require
    # SCBench and skip when SCBENCH_AVAILABLE is False.
    Agent = object  # type: ignore
    # ... etc
```

This keeps adc-labs's test suite green WITHOUT requiring SCBench in adc-labs's `.venv`. Stage 3 runs from SCBench's `.venv` where adc-labs is installed via `uv add --editable /Volumes/X10/owl/adc/adc-labs`.

## [Stage 3 Pre-flight Plan] <refactor-9-scbench-impl-stage-03>

Pre-flight checks before any spend:
1. `cd /Volumes/X10/owl/adc/slop-code-bench && uv run slop-code --help` — already verified.
2. `docker ps` — currently FAILS. **Stage 3 BLOCKED until user starts Docker Desktop.** Stage 1+2 proceed independently.
3. `uv run slop-code problems ls` — verified, `file_backup` is the smoke target (4 checkpoints, Easy).
4. Print `file_backup`'s problem spec for cost estimation.
5. Cost estimate: 4 ckpts × $1.50 (avg) = **$6** expected; $10 cap.

If Docker can be brought up, smoke command is:
```bash
cd /Volumes/X10/owl/adc/slop-code-bench
export ANTHROPIC_API_KEY="$ANTHROPIC_ITERATE_BENCH_API_KEY"
uv add --editable /Volumes/X10/owl/adc/adc-labs  # install our package into SCBench's venv
uv run python -c "import adc_harness.scbench"  # verify registration fires
uv run slop-code run \
  --agent adc_harness \
  --model anthropic/sonnet-4.6 \
  --environment configs/environments/docker-python3.12-uv.yaml \
  --prompt configs/prompts/just-solve.jinja \
  --problem file_backup \
  thinking=none \
  version=0.1.0 \
  2>&1 | tee /Volumes/X10/owl/adc/adc-labs/.adc/sweep-9/scbench-smoke.log
```

Decision rule per the original directive:
- Smoke clean → recommend Phase 9b 5-problem comparison.
- Smoke crashes → STOP and report; integration may need a SCBench fork.
- Cost exceeds estimate → STOP; don't proceed to comparison.

## [Stage 3 Live Smoke Result] <refactor-9-scbench-impl-stage-03-result>

**Setup actions performed:**
- Cloned SCBench at `/Volumes/X10/owl/adc/slop-code-bench`.
- `uv sync` clean.
- `uv add --editable /Volumes/X10/owl/adc/adc-labs` to install our plugin into SCBench's venv.
- Created `configs/agents/adc_harness.yaml` in SCBench's tree.
- Added 5-line side-effect import to `src/slop_code/agent_runner/agents/__init__.py` (this is the "fork" approach; the alternate wrapper script approach also exists at `scripts/run_scbench_with_adc.sh`).
- Started Docker Desktop (came up in 6s).

**Pre-flight verification:**
- `slop-code --help` works (verified Stage 1).
- `_AGENT_REGISTRY` contains `adc_harness` after side-effect import (verified).
- `_CONFIG_REGISTRY` contains `adc_harness` after side-effect import (verified).
- `ScbenchAgentConfig` instantiates under real Pydantic AgentConfigBase (verified).

**Smoke command (live):**
```
cd /Volumes/X10/owl/adc/slop-code-bench
ANTHROPIC_API_KEY=$ANTHROPIC_ITERATE_BENCH_API_KEY uv run slop-code run \
  --agent adc_harness --model anthropic/sonnet-4.6 \
  --environment local-py --prompt just-solve --problem file_backup \
  --no-evaluate --no-live-progress version=0.1.0 thinking=none
```

(Used `local-py` env not `docker-python3.12-uv` — see footnote for rationale.)

**Result:**
- Wall: 10 min 33 sec (19:52:02 → 20:02:35).
- All 4 checkpoints completed without crashes; SCBench reported "All 1 problems completed successfully!".
- Total LLM cost (summed from trace JSONLs): **$0.9462**.
- Per-checkpoint costs: $0.13 / $0.14 / $0.13 / $0.55.
- All 4 checkpoints' outcome: `CheckpointFailure(harness_outcome_kind="escalation")` — escalated on the `00_baseline_preservation_gate` block due to thrashing detector firing after 3 turns of read-only exploration. Implement step never reached.

**Plumbing assessment:**
- Agent registration: WORKS.
- Contract YAML translation: WORKS (one cosmetic issue — intent field gets bottom-truncated mid-word; should pre-cap shorter).
- `guarded_invoke` subprocess spawn: WORKS.
- Real LLM calls execute via `AnthropicClient`: WORKS.
- Trace JSONL writes: WORKS.
- Artifact serialization (`trace.jsonl`, `contract.yaml`, `summary.json`): WORKS.
- SCBench's `Session.working_dir` consumption: WORKS.

**Known issues surfaced (NOT blockers, candidates for Phase 9b):**

1. **Workflow misfit on baseline gate.** Harness worker explores the workspace via `ls`/`cat` rather than directly running `success_command`. With three read-only turns the thrashing detector escalates. The Phase 8.5.8c "pre-turn shortcut" intends to test `success_command` BEFORE the LLM loop and shortcut to ProofSuccess if it passes — but the freshly-initialized SCBench workspace has no tests, so pytest fails, which means the pre-turn shortcut doesn't fire and the LLM gets called. The LLM then explores (not unreasonable — it's checking what's there) and trips thrashing.

   Fix: either (a) translate the baseline gate as `expected_outputs=()` so it's a no-op when the workspace is empty, (b) make the baseline gate optional (skip if `existing_py_files == ()`), or (c) drop the baseline gate entirely for SCBench mode and rely on the implement step's `success_command` to verify post-implementation.

2. **Cost mapping bug.** `apply_outcome_to_usage_tracker` reads cost from `_partial_cost_from_usage()` for `CheckpointFailure` and `CheckpointBudgetCapped` variants, which falls back to 0 because `_ShimTokenUsage` does not carry `cost_usd`. The real cost ($0.95) was visible in the trace JSONL but SCBench's `UsageTracker.cost` saw $0. Fix: for failure variants, also pull cost from the per-checkpoint `TraceSummary` (which is computed in agent.py:`_summarize_run` but not threaded into the failure outcome variants in v1).

3. **Summary.json metrics gap.** `_summary_payload_for_outcome` populates the `metrics` sub-dict only for `CheckpointSuccess`. Failure variants get all-zero metrics. Fix: thread the trace summary through `CheckpointFailure` and `CheckpointBudgetCapped` constructors so artifacts capture partial work.

**Footnote on env choice (`local-py` vs `docker-python3.12-uv`).** Used `local-py` for the smoke because the harness's `success_command` runs in our subprocess (parent-process), not inside Docker. With `docker-python3.12-uv`, SCBench would expect agent commands to run inside the container against the bind-mounted workspace; our harness sidesteps that by running pytest directly on the host, which is simpler and more transparent for the smoke. Phase 9b should test under Docker to match published SCBench leaderboard configs.

## [Recommendation for Phase 9b] <refactor-9-scbench-impl-phase-9b>

**GREEN to proceed**, with three fixes landed first:
1. Strip the baseline gate from translation OR make it conditional on `existing_py_files != ()`.
2. Thread `trace_summary` into `CheckpointFailure` / `CheckpointBudgetCapped` so cost surfaces correctly.
3. Tighten the intent-field truncation so YAML payloads don't truncate mid-word.

After fixes, run a 5-problem comparison sweep (file_backup, code_search, l2m, env_manager, file_merger — the cheapest-looking Easy/Medium problems). Per-checkpoint cost will likely DROP after the workflow fix lands because the implement step will actually run instead of all budget being burned on baseline-gate exploration.

Estimated 5-problem sweep budget: 5 × ~$3 = $15 with cap $25. (Per-checkpoint costs will rise once the implement step actually runs — but the workflow time will also be more productive.)

## Completion Status (updated as work proceeds)

- Stage 1 — DONE (spot 1, 2, 3 verified; SCBench cloned + installable).
- Stage 2 — DONE (62 new tests, zero regressions: 600 → 662 passing).
- Stage 3 — DONE (live smoke at $0.95 of $10 cap; integration plumbing GREEN; harness workflow fit issues surfaced for Phase 9b).
