---
contract_id: "adc-harness-budget-008"
title: "ADC Typed Harness — Budget Watcher (Cost Kill-Switch)"
author: "OwlDuet-Labs"
status: "proposed"
version: 1.0
created_date: "2026-04-25"
last_updated: "2026-04-25"
---

### [Rationale: Cost Kill-Switch for Live Runs] <adc-harness-budget-rat-01>
The harness from contracts 001–007 resolves every block on a Coproduct
(`ProofSuccess | TypeMismatch | Escalation`), bounds turn count via
`MAX_TURNS`, and short-circuits on thrashing via `[Algorithm: detect_thrashing]
<adc-harness-runtime-algo-01>`. Those mechanisms protect against per-block
runaway, but they do not bound the **dollar** cost of an end-to-end run. A
contract with many blocks, each completing in 1–2 turns at low single-call
cost, can still drain credits if an upstream stopping condition is broken or
if a downstream caller (the iterate-bench adapter, a `/loop`-driven
self-driving session) re-enters the harness on every iteration.

This is not a hypothetical threat. Prior ADC iterations on the
`sequential_workflow.py` baseline (PR #8) drained credits during runaway
loops where retry logic would re-issue full-context turns until manual SIGINT.
Phase 8 (`adc-harness-tracing-007.md`) gave the harness the surface to count
costs — every `LLMResponse` that carries `usage` produces an `LLMUsage` event
in the JSONL trace at `.adc/trace/run-<id>.jsonl`, and `cost_usd` is locked in
at emission time per `[Algorithm: TokenAccounting] <adc-harness-tracing-algo-03>`.
Phase 8.1 closes the loop: an out-of-process **trace tailer** that monitors
that JSONL stream, sums `LLMUsage.cost_usd` in real time, and SIGTERMs the
harness subprocess if cost or wall-clock exceeds a configurable cap.

**Why additive, not core.** The harness from Phases 1–7 runs identically with
or without `BudgetWatcher` attached. The watcher is a **safety net** the
parent process (Manager, `iterate-bench` adapter, pytest harness) wraps around
the Compiler subprocess; the Compiler itself never sees the watcher. This
mirrors the precedent set by `[Constraint: Index is Additive Context]
<adc-harness-blockindex-cons-01>` and `[Constraint: Trace is Additive
Observability] <adc-harness-tracing-cons-01>`: the harness's typed core does
one thing well; capabilities that augment but do not gate execution live in
peripheral modules.

**Distinction from tracing's "additive observability".** The trace layer
degrades on failure (a JSONL write that fails is logged and dropped, the run
continues). The watcher does the opposite: if it cannot read the trace it
**aborts** the run (see `[Constraint: Fail-Closed on Trace Read Failure]
<adc-harness-budget-cons-04>`). The two layers are deliberately asymmetric
because they answer different questions. Tracing answers "what happened" —
losing one event is acceptable. Budget answers "may we keep spending money"
— answering "yes" without evidence is unacceptable.

**Phase 8 as the producer.** Without `[DataModel: LLMUsage]
<adc-harness-tracing-dm-02>` events emitted to JSONL, this contract has
nothing to tail. The watcher is therefore strictly downstream of Phase 8;
contracts 001–006 do not depend on it.

---

### [Implementation: Budget Watcher Architecture] <adc-harness-budget-impl-01>
The budget layer is a Python package at `src/adc_harness/budget/`, organized
as three pure modules. The watcher reads (only reads) the JSONL trace file
written by `[Tool: Tracer] <adc-harness-tracing-tool-01>` and signals the
harness subprocess by PID. There is **no** shared in-process state with the
harness; the layer's coupling to the harness is via two narrow interfaces:
the JSONL file path, and the OS-level subprocess PID.

**Parity:**
- **Implementation Scope:** `src/adc_harness/budget/`
  - `src/adc_harness/budget/cap.py` — `BudgetCap`, `BudgetReport`
  - `src/adc_harness/budget/watcher.py` — `BudgetWatcher` (threaded tailer)
  - `src/adc_harness/budget/guarded.py` — `guarded_invoke` convenience wrapper
  - `src/adc_harness/budget/__init__.py` — clean re-exports
- **Tests:**
  - `tests/budget/test_cap.py`
  - `tests/budget/test_watcher.py`
  - `tests/budget/test_guarded.py`
  - `tests/budget/test_integration.py`
  - `tests/e2e/test_smoke.py`

---

### [Constraint: Watcher Is Out-of-Process] <adc-harness-budget-cons-01>
The `BudgetWatcher` runs in the **parent** process — the one that spawned the
harness subprocess via `[Tool: invoke_adc_compiler] <adc-harness-manager-tool-01>`
or `[Tool: Runtime CLI Entry] <adc-harness-runtime-tool-02>`. It is **never**
imported, instantiated, or referenced inside `src/adc_harness/runtime.py`,
`src/adc_harness/worker.py`, `src/adc_harness/manager/bridge.py`, or any
module those load. The harness itself remains synchronous, single-threaded,
and event-hook-free per `[Constraint: No Event Hooks]
<adc-harness-core-constraint-01>`.

The watcher is a **consumer** of the harness's JSONL output, not a participant
in its execution. Concretely:
- The watcher reads `.adc/trace/run-<id>.jsonl` from the parent process's
  filesystem view.
- The watcher signals the harness via OS-level `os.kill(pid, signal.SIGTERM)`.
- The watcher does not import any module from `src/adc_harness/runtime.py`,
  `src/adc_harness/worker.py`, or `src/adc_harness/manager/`.

**Enforcement.** A static-import test under `tests/budget/test_watcher.py`
asserts that `src.adc_harness.budget.watcher` does not import any of the
forbidden modules.

**Parity:**
- **Implementation Scope:** `src/adc_harness/budget/watcher.py`
- **Tests:** `tests/budget/test_watcher.py::test_watcher_does_not_import_harness_runtime`

### [Constraint: Watcher Bounded Thread] <adc-harness-budget-cons-02>
The watcher uses exactly one Python `threading.Thread` to poll the JSONL
trace file (`time.sleep(<poll_interval_s>)` between reads, default 0.5s).
This appears to violate the harness's "no threads" rule but does not, for
three reasons:

1. **The watcher runs in the parent process.** `[Constraint: No Event Hooks]
   <adc-harness-core-constraint-01>` constrains the harness orchestration
   layer at `src/adc_harness/`. The parent process — pytest, the Manager,
   the iterate-bench runner — is not part of that layer.
2. **The harness's `Constraint: No Event Hooks` rule is about _internal_
   control flow.** The harness itself remains a synchronous DAG; the parent
   process's choice to spawn a watcher thread to signal it is no different
   in principle from the parent process's choice to enforce a wall-clock
   timeout via `subprocess.run(timeout=...)` (which itself uses a thread
   under the hood in CPython on POSIX).
3. **The thread is bounded.** It terminates when the watched subprocess
   does, or sooner if `BudgetWatcher.stop()` is called explicitly. There is
   no daemon, no event bus, no signal handler. The thread's loop has a
   single termination condition: `not self._running or
   self._subprocess_finished()`.

**Enforcement.** `BudgetWatcher.start(pid)` MUST NOT spawn more than one
thread. `BudgetWatcher.stop()` MUST `join()` the thread with a finite
timeout (`thread.join(timeout=cap.poll_interval_s * 4)`). A test asserts the
thread count returns to baseline after `stop()`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/budget/watcher.py`
- **Tests:** `tests/budget/test_watcher.py::test_watcher_thread_terminates_after_stop`

### [Constraint: SIGTERM Then SIGKILL] <adc-harness-budget-cons-03>
On budget breach, the watcher sends signals in this order:
1. `os.kill(pid, signal.SIGTERM)` — gives the harness's `match` arms a chance
   to write a final `BlockEnded` event with a clean outcome.
2. Wait up to 5 seconds for the subprocess to exit. Polling is by
   `os.waitpid(pid, os.WNOHANG)` at `cap.poll_interval_s` intervals.
3. If still alive after 5s: `os.kill(pid, signal.SIGKILL)`.

This mirrors the existing escalation in
`src/adc_harness/sandbox.py::SandboxedEnvironment.run` (SIGTERM → SIGKILL after
grace period) and ensures the harness always terminates within a bounded
wall-clock window after budget breach.

The 5-second grace MUST NOT be confused with `BudgetCap.max_wall_seconds`:
- `max_wall_seconds` bounds the **total** harness run time.
- The 5-second grace bounds **how long we wait after SIGTERM** before
  escalating to SIGKILL.

**Parity:**
- **Implementation Scope:** `src/adc_harness/budget/watcher.py` (helper
  `_signal_and_escalate`)
- **Tests:** `tests/budget/test_integration.py::test_watcher_escalates_to_sigkill_when_subprocess_ignores_sigterm`

### [Constraint: Fail-Closed on Trace Read Failure] <adc-harness-budget-cons-04>
If the watcher cannot read the trace file (path missing after grace period,
permission denied, file replaced with a non-readable directory mid-run, or
the file is truncated to invalid bytes), the watcher does **NOT** silently
degrade. It MUST:
1. Log a one-line warning to stderr (mirrors tracer's diagnostic style).
2. Send SIGTERM to the harness subprocess.
3. Wait the standard 5s grace; SIGKILL if still alive.
4. Return a `BudgetReport(triggered=True, reason="trace_unreadable", ...)`.

This deliberately differs from `[Constraint: Trace is Additive Observability]
<adc-harness-tracing-cons-01>`. The tracer's "degrade on failure" rule
applies to **observability** — losing a JSONL line is acceptable. The
watcher's role is **safety**, not observability — losing the ability to count
cost is not acceptable, because it means we cannot bound spending. Better to
abort a run than to let it run unbudgeted.

**Grace for late file creation.** The harness creates the JSONL file lazily
on the first `Tracer.emit`. The watcher MUST tolerate a brief startup window
(default: 5 seconds) where the file does not yet exist; only after this
window does a missing file trigger fail-closed. This avoids spurious aborts
on slow-starting subprocesses.

**Parity:**
- **Implementation Scope:** `src/adc_harness/budget/watcher.py`
- **Tests:** `tests/budget/test_integration.py::test_trace_unreadable_triggers_fail_closed_abort`

---

### [DataModel: BudgetCap] <adc-harness-budget-dm-01>
Configuration record holding the cost / wall-clock thresholds and polling
cadence.

- `max_cost_usd: float` — Hard upper bound on cumulative `LLMUsage.cost_usd`
  observed in the trace stream. Defaults to `5.0` (a generous-but-not-runaway
  cap for development).
- `max_wall_seconds: int` — Hard upper bound on wall-clock duration from
  `BudgetWatcher.start()` to subprocess exit. Defaults to `600`.
- `poll_interval_s: float` — Sleep duration between watcher polls. Defaults to
  `0.5`. Must be `> 0` to avoid a spin loop.
- `startup_grace_s: float` — How long to tolerate a missing trace file at
  startup before triggering fail-closed. Defaults to `5.0`. Must be `>= 0`.

**Functional Design Note:** Frozen dataclass with `slots=True`. All fields
have defaults so the call site `BudgetCap()` produces a sensible config.
There are no Optional fields.

**Method: `from_env() -> BudgetCap`** — class method that constructs a cap
from environment variables `ADC_HARNESS_BUDGET_USD` (float) and
`ADC_HARNESS_BUDGET_SECONDS` (int). Missing or malformed values fall back to
the dataclass defaults — explicit error at the point of use is preferred to
silent override of a sensible default.

**Parity:**
- **Implementation Scope:** `src/adc_harness/budget/cap.py::BudgetCap`
- **Tests:**
  - `tests/budget/test_cap.py::test_budget_cap_defaults`
  - `tests/budget/test_cap.py::test_budget_cap_from_env_uses_explicit_values`
  - `tests/budget/test_cap.py::test_budget_cap_from_env_falls_back_on_missing`
  - `tests/budget/test_cap.py::test_budget_cap_from_env_falls_back_on_malformed`
  - `tests/budget/test_cap.py::test_budget_cap_is_frozen`

### [DataModel: BudgetReport] <adc-harness-budget-dm-02>
Final report returned from `BudgetWatcher.stop()`. Records whether the cap
was breached, the reason, and the observed totals at the watcher's last
read.

- `triggered: bool` — `True` if the watcher sent SIGTERM; `False` if the
  subprocess completed cleanly under cap. Defaults to `False`.
- `reason: str` — One of (string enum, not a Coproduct because variants carry
  no fields):
  - `"completed"` — subprocess exited under cap; `triggered=False`.
  - `"cost_exceeded"` — observed cost > `cap.max_cost_usd`; `triggered=True`.
  - `"wall_exceeded"` — wall time > `cap.max_wall_seconds`; `triggered=True`.
  - `"trace_unreadable"` — could not read trace file past startup grace;
    `triggered=True` per `[Constraint: Fail-Closed on Trace Read Failure]
    <adc-harness-budget-cons-04>`.
  - `"subprocess_crashed"` — subprocess exited with non-zero before any
    cap was reached AND watcher was still running; `triggered=False` (we
    didn't trigger it; it died on its own).
  Defaults to `""`.
- `final_cost_usd: float` — Cumulative `LLMUsage.cost_usd` summed at last poll.
  Defaults to `0.0`.
- `final_wall_seconds: float` — Wall-clock seconds from `start()` to
  `stop()` / breach. Defaults to `0.0`.
- `cap: BudgetCap` — The cap this report measured against. Defaults to
  `BudgetCap()`.

**Functional Design Note:** Frozen dataclass with `slots=True`. The
`reason` field is a string enum (not a Coproduct) because the variants
do not carry distinguishing payloads — `final_cost_usd` and
`final_wall_seconds` are universal. A plain `if/elif` chain is acceptable
for `reason`; `match` is reserved for true Coproducts.

**Parity:**
- **Implementation Scope:** `src/adc_harness/budget/cap.py::BudgetReport`
- **Tests:**
  - `tests/budget/test_cap.py::test_budget_report_defaults`
  - `tests/budget/test_cap.py::test_budget_report_is_frozen`

---

### [Tool: BudgetWatcher] <adc-harness-budget-tool-01>
The kill-switch. Polls a JSONL trace file in a bounded thread, sums
`LLMUsage.cost_usd`, and SIGTERMs a watched subprocess on cap breach.

**Interface:**
```python
class BudgetWatcher:
    def __init__(
        self,
        trace_path: pathlib.Path,
        cap: BudgetCap,
        on_breach: Callable[[BudgetReport], None] | None = None,
    ) -> None: ...

    def start(self, subprocess_pid: int) -> None: ...
    def stop(self) -> BudgetReport: ...
    def __enter__(self) -> "BudgetWatcher": ...
    def __exit__(self, exc_type, exc, tb) -> None: ...
```

**Behavior:**

1. **Constructor.** Stores `trace_path`, `cap`, and optional `on_breach`
   callback. Does NOT open the trace file (the file may not exist yet).
   The constructor is import-pure.

2. **`start(pid)`.** Records the start wall-clock time and the watched PID.
   Spawns a single `threading.Thread` whose target is the polling loop. The
   thread is non-daemon so its lifetime is bounded by explicit `stop()`
   rather than by interpreter shutdown.

3. **Polling loop (in thread).** On each iteration:
   - Sleep `cap.poll_interval_s`.
   - Read new bytes from the trace file (tail-style; see `[Algorithm:
     TraceTailing] <adc-harness-budget-algo-01>`).
   - Parse complete JSONL lines; for each `LLMUsage` event, accumulate cost.
   - Check breach conditions:
     - `total_cost_usd > cap.max_cost_usd` → `reason="cost_exceeded"`,
       breach.
     - `wall_elapsed > cap.max_wall_seconds` → `reason="wall_exceeded"`,
       breach.
     - Trace file unreadable past `cap.startup_grace_s` →
       `reason="trace_unreadable"`, breach.
   - Check exit: `os.waitpid(pid, os.WNOHANG)` → if exited cleanly under
     cap, `reason="completed"`; if exited non-zero, `reason="subprocess_crashed"`.
   - On breach: invoke `on_breach(report)` (if provided), then SIGTERM →
     5s grace → SIGKILL per `[Constraint: SIGTERM Then SIGKILL]
     <adc-harness-budget-cons-03>`. Set internal `_breached_report`.
   - On clean exit: set internal `_completed_report`.
   - Either path: set `self._running = False` and exit the loop.

4. **`stop() -> BudgetReport`.** Sets `self._running = False` (idempotent
   stop signal), joins the thread (timeout `poll_interval_s * 4`), and
   returns the last computed report. If the thread is still running after
   join timeout (pathological), returns a synthesized
   `BudgetReport(reason="trace_unreadable", triggered=True)` — preferring
   to declare a problem than to hang on the join.

5. **Context manager.** `__enter__` returns `self` (does NOT call `start()`
   — the caller must invoke `start(pid)` explicitly because we need the
   PID, which only exists post-`subprocess.Popen`). `__exit__` calls
   `stop()` and discards the report (callers who care should call
   `stop()` explicitly inside the `with`).

**Determinism.** Subject to OS scheduling jitter, the watcher is
deterministic in the sense that it observes events in the order they were
written to JSONL. There is no event re-ordering or batching.

**Parity:**
- **Implementation Scope:** `src/adc_harness/budget/watcher.py::BudgetWatcher`
- **Tests:**
  - `tests/budget/test_watcher.py::test_watcher_constructor_does_not_open_trace`
  - `tests/budget/test_watcher.py::test_watcher_thread_terminates_after_stop`
  - `tests/budget/test_watcher.py::test_watcher_does_not_import_harness_runtime`
  - `tests/budget/test_watcher.py::test_watcher_sums_llm_usage_cost`
  - `tests/budget/test_watcher.py::test_watcher_context_manager_calls_stop`

### [Tool: guarded_invoke] <adc-harness-budget-tool-02>
Convenience wrapper around `[Tool: invoke_adc_compiler]
<adc-harness-manager-tool-01>` that adds budget enforcement.

**Interface:**
```python
def guarded_invoke(
    contract_path: pathlib.Path,
    cap: BudgetCap,
    trace_dir: pathlib.Path,
    *,
    run_id: str = "",
    python_executable: str | None = None,
) -> tuple[ManagerComputationResult, BudgetReport]
```

**Behavior:**

1. Generate a `run_id` if one was not supplied (`uuid4` hex).
2. Construct the trace path: `trace_dir / f"run-{run_id}.jsonl"`.
3. Spawn the harness subprocess via `subprocess.Popen` with argv
   `[python, "-m", "adc_harness.runtime", "--contract", str(contract_path)]`.
   Stdin: `subprocess.DEVNULL`. Stdout/stderr: `subprocess.PIPE`. The
   subprocess inherits the parent's environment — the parent is responsible
   for setting `ADC_HARNESS_RUN_ID` (or equivalent) so the runtime writes
   to the expected `run_id`.
4. Construct `BudgetWatcher(trace_path, cap)` and `start(popen.pid)`.
5. Block on `popen.wait(timeout=cap.max_wall_seconds + 30)`. The `+30`
   absorbs the watcher's 5s SIGTERM grace plus signal propagation jitter.
6. Call `watcher.stop() → report`.
7. Read `popen.stdout` / `popen.stderr` (capped per existing bridge
   convention) and re-build a `ManagerComputationResult` via the same
   exit-code → variant mapping the bridge uses (0/130/140/else).
8. If `report.triggered` AND `report.reason == "cost_exceeded"`: override
   the result to `CompilerPanic(exit_code=-3, stderr_tail="budget_exceeded:
   ${final_cost_usd}", contract_path=str(contract_path),
   invocation_command=tuple(argv))`. Wall-exceeded uses `exit_code=-4`;
   trace-unreadable uses `exit_code=-5`. The negative exit codes are
   sentinel values that cannot collide with real subprocess exits.
9. Return `(result, report)`.

The wrapper does **not** modify `invoke_adc_compiler` itself; it composes
with it. Callers that want a simple bridge call without the watcher
continue to use the existing function unchanged.

**Run-ID coordination.** v1 of the wrapper requires the caller to provide
`run_id` (or accepts a generated one) but does not yet pass it to the
runtime via env or CLI flag. In v1 the smoke test injects a runtime
factory directly. The full Phase 8.2+ wiring (where `run_id` flows from
caller to runtime to tracer) is left to a follow-up that touches
`runtime.py::cli_main`. For this contract the wrapper accepts the run_id,
caller is responsible for ensuring the runtime writes there.

**Parity:**
- **Implementation Scope:** `src/adc_harness/budget/guarded.py::guarded_invoke`
- **Tests:**
  - `tests/budget/test_guarded.py::test_guarded_invoke_wraps_completed_run`
  - `tests/budget/test_guarded.py::test_guarded_invoke_returns_panic_on_cost_breach`
  - `tests/budget/test_guarded.py::test_guarded_invoke_returns_report`

---

### [Algorithm: TraceTailing] <adc-harness-budget-algo-01>
Idiomatic `tail -f` semantics in pure Python. The watcher maintains a single
file handle and a buffered-tail string between polls.

**Pseudocode:**
```python
def _poll_once(self) -> None:
    # Open lazily on first successful read.
    if self._fh is None:
        if not self.trace_path.exists():
            return  # caller decides whether grace has expired
        try:
            self._fh = open(self.trace_path, "r", encoding="utf-8")
            self._fh.seek(0)  # start from beginning so we don't miss early events
        except OSError as exc:
            self._unreadable_count += 1
            return

    try:
        chunk = self._fh.read()
    except OSError as exc:
        self._unreadable_count += 1
        return

    if not chunk:
        return

    # Buffered-line discipline: incomplete trailing line is held until next poll.
    text = self._line_buffer + chunk
    lines = text.split("\n")
    self._line_buffer = lines[-1]  # last element may be incomplete
    complete_lines = lines[:-1]

    for raw in complete_lines:
        if not raw.strip():
            continue
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            continue  # skip corrupted line, mirrors replay() leniency
        if payload.get("event_type") != "llm_usage":
            continue
        self._cost_usd += float(payload.get("cost_usd", 0.0) or 0.0)
```

**Read-from-zero discipline.** The watcher seeks to position 0 on first open
so it does not miss events written before the watcher started. Trace files
are bounded in size by per-run scope (one file per run) and the harness's
existing 2000-char-per-event truncation, so re-reading the whole file once
is cheap. Subsequent polls read only the new tail.

**Cost accumulation is monotonic.** The watcher only sums new cost; it never
recomputes from scratch. Once a line has been processed, its cost is locked
into `self._cost_usd` and the line is conceptually consumed.

**Robustness to corrupted lines.** A JSON-decode failure on a single line
skips that line and continues — the tail is more useful as partial data
than as nothing. This mirrors `[Tool: TraceReplay] <adc-harness-tracing-tool-02>`'s
`replay()` leniency.

**Parity:**
- **Implementation Scope:** `src/adc_harness/budget/watcher.py::BudgetWatcher._poll_once`
- **Tests:**
  - `tests/budget/test_watcher.py::test_tailing_reads_lines_appended_after_open`
  - `tests/budget/test_watcher.py::test_tailing_skips_corrupted_lines`
  - `tests/budget/test_watcher.py::test_tailing_buffers_incomplete_trailing_line`

---

### [TestScenario: Watcher Aborts on Cost Overrun] <adc-harness-budget-test-01>
The headline scenario. A real subprocess that sleeps; a JSONL trace file the
test writes incrementally with `LLMUsage` events; the watcher polls, crosses
the threshold, sends SIGTERM, and the subprocess exits.

**Setup:**
- `tmp_path / "trace" / "run-X.jsonl"` (the file the watcher tails).
- A child subprocess: `subprocess.Popen([sys.executable, "-c", "import time;
  time.sleep(60)"])`. Real subprocess, real PID.
- `BudgetCap(max_cost_usd=0.10, max_wall_seconds=30, poll_interval_s=0.1,
  startup_grace_s=2.0)`.
- After `watcher.start(pid)`, append two `LLMUsage` JSONL lines: first with
  `cost_usd=0.05` (under cap), second with `cost_usd=0.06` (cumulative
  $0.11, over cap).
- Wait up to 5 seconds for the watcher to terminate the subprocess.

**Acceptance Command:**
```
pytest tests/budget/test_integration.py::test_watcher_aborts_on_cost_overrun
```

**Pass Criteria:**
- After `watcher.stop()`, `report.triggered is True`.
- `report.reason == "cost_exceeded"`.
- `report.final_cost_usd >= 0.11`.
- `popen.poll() is not None` (the subprocess exited).
- Exit was due to signal: `popen.returncode in (-signal.SIGTERM, -signal.SIGKILL)`
  on POSIX (or non-zero on Windows; tests gate on POSIX).

**Parity:**
- **Implementation Scope:** `src/adc_harness/budget/watcher.py`
- **Tests:** `tests/budget/test_integration.py::test_watcher_aborts_on_cost_overrun`

### [TestScenario: Watcher Aborts on Wall Timeout] <adc-harness-budget-test-02>
Wall timeout fires even when no LLM events are emitted. Validates the
wall-clock branch independently of the cost branch.

**Setup:**
- Trace file exists but contains no `LLMUsage` events (only `BlockStarted`).
- Real `subprocess.Popen` sleeping 60s.
- `BudgetCap(max_cost_usd=100.0, max_wall_seconds=1, poll_interval_s=0.1,
  startup_grace_s=0.5)`.

**Acceptance Command:**
```
pytest tests/budget/test_integration.py::test_watcher_aborts_on_wall_timeout
```

**Pass Criteria:**
- `report.triggered is True`.
- `report.reason == "wall_exceeded"`.
- `report.final_wall_seconds >= 1.0`.
- `popen.poll() is not None`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/budget/watcher.py`
- **Tests:** `tests/budget/test_integration.py::test_watcher_aborts_on_wall_timeout`

### [TestScenario: Watcher Reports Completed When Subprocess Exits Cleanly] <adc-harness-budget-test-03>
Happy path: subprocess finishes well under cap; watcher's `BudgetReport`
records `reason="completed"` and `triggered=False`.

**Setup:**
- A real subprocess that exits cleanly after ~0.5s
  (`subprocess.Popen([sys.executable, "-c", "pass"])`).
- Trace file pre-seeded with a single `LLMUsage` event of `cost_usd=0.001`.
- `BudgetCap(max_cost_usd=10.0, max_wall_seconds=30, poll_interval_s=0.1,
  startup_grace_s=2.0)`.

**Acceptance Command:**
```
pytest tests/budget/test_integration.py::test_watcher_reports_completed_when_subprocess_exits_cleanly
```

**Pass Criteria:**
- `report.triggered is False`.
- `report.reason == "completed"`.
- `report.final_cost_usd == pytest.approx(0.001, abs=1e-6)`.
- `report.final_wall_seconds < 30`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/budget/watcher.py`
- **Tests:** `tests/budget/test_integration.py::test_watcher_reports_completed_when_subprocess_exits_cleanly`

### [TestScenario: Trace Unreadable Triggers Fail-Closed Abort] <adc-harness-budget-test-04>
Validates `[Constraint: Fail-Closed on Trace Read Failure]
<adc-harness-budget-cons-04>`.

**Setup:**
- A real subprocess sleeping 60s.
- Trace path that does NOT exist; the test never creates it.
- `BudgetCap(max_cost_usd=10.0, max_wall_seconds=30, poll_interval_s=0.1,
  startup_grace_s=0.5)`.

**Acceptance Command:**
```
pytest tests/budget/test_integration.py::test_trace_unreadable_triggers_fail_closed_abort
```

**Pass Criteria:**
- After startup grace expires, the watcher SIGTERMs the subprocess.
- `report.triggered is True`.
- `report.reason == "trace_unreadable"`.
- `popen.poll() is not None`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/budget/watcher.py`
- **Tests:** `tests/budget/test_integration.py::test_trace_unreadable_triggers_fail_closed_abort`

### [TestScenario: Smoke End-to-End] <adc-harness-budget-test-05>
Drives the full HarnessRuntime → MorphismEvaluator → CumulativeVerifier →
Tracer stack with a `_ScriptedClient` returning canned `LLMResponse`
objects (with `usage` populated). Wraps the runtime in a budget watcher
with a generous cap. Asserts `ProofSuccess` returned, trace JSONL contains
expected event types, BudgetReport shows non-triggered completion.

**Setup:**
- `tmp_path / "repo"` initialized as a git repo with one seed commit.
- `tmp_path / "trace"` for the JSONL output.
- A 2-step ADCContract; both steps' `success_command` is `true`
  (always-passing).
- A reusable `_ScriptedClient` (in `tests/e2e/_scripted_client.py`) that
  returns one `LLMResponse` per `generate()` call, each carrying a populated
  `LLMUsage` (small per-call cost).
- A `Tracer` writing to the trace dir; a `MorphismEvaluator` and
  `HarnessRuntime` constructed with the tracer.
- A `BudgetWatcher` with a generous cap (`max_cost_usd=1.0`,
  `max_wall_seconds=60`).
- The smoke test invokes `runtime.run(contract)` **inline** (not as a
  subprocess) but starts the watcher around the call by running the
  `runtime.run` in a background thread and `os.getpid()` as the watched
  PID. (The watcher's signaling is verified separately in
  test_integration.py; here we want to verify wiring.)
- An alternative version of the test runs the runtime via `subprocess.Popen`
  through the bridge with a runtime factory injection.

**No real LLM calls.** All clients are scripted in-process; the test
validates the wire-up before any live API call is made in Phase 8.2.

**Acceptance Command:**
```
pytest tests/e2e/test_smoke.py
```

**Pass Criteria:**
- `runtime.run(contract).status == "complete"`.
- All `ComputationResult` variants in the report's `results` are
  `ProofSuccess`.
- The JSONL trace file exists and contains at least: 2 `BlockStarted`,
  2 `BlockEnded`, 2 `TurnStarted`, 2 `LLMUsage` events.
- `BudgetReport.triggered is False` (cap was never crossed).
- `BudgetReport.reason in {"completed", ""}` (the in-process variant may
  short-circuit before assigning a reason if the run finishes very fast;
  both are acceptable for the smoke).
- `BudgetReport.final_cost_usd > 0` (we did sum some cost).

**Parity:**
- **Implementation Scope:** `src/adc_harness/budget/`,
  `src/adc_harness/runtime.py`, `src/adc_harness/worker.py`,
  `src/adc_harness/tracing/`
- **Tests:**
  - `tests/e2e/test_smoke.py::test_smoke_end_to_end_full_stack`
  - `tests/e2e/_scripted_client.py` (reusable helper)

---

### [Reference: Cross-Contract Anchors] <adc-harness-budget-ref-01>
This contract depends on the following blocks defined in sibling contracts.
Implementations MUST NOT duplicate the referenced types; they MUST import
them.

- `[Constraint: No Event Hooks] <adc-harness-core-constraint-01>` — bound at
  `[Constraint: Watcher Is Out-of-Process] <adc-harness-budget-cons-01>` and
  `[Constraint: Watcher Bounded Thread] <adc-harness-budget-cons-02>`.
- `[Constraint: Algebraic Data Types] <adc-harness-core-constraint-02>` —
  bound at `[DataModel: BudgetCap] <adc-harness-budget-dm-01>` and
  `[DataModel: BudgetReport] <adc-harness-budget-dm-02>`.
- `[Constraint: Paranoid I/O] <adc-harness-core-constraint-05>` — bound at
  the SIGTERM/SIGKILL escalation in `[Constraint: SIGTERM Then SIGKILL]
  <adc-harness-budget-cons-03>` (mirrors sandbox's existing escalation).
- `[DataModel: LLMUsage] <adc-harness-tracing-dm-02>` — the producer side of
  the cost-accounting events the watcher consumes.
- `[Tool: Tracer] <adc-harness-tracing-tool-01>` — the JSONL writer whose
  output the watcher tails.
- `[Constraint: Trace is Additive Observability] <adc-harness-tracing-cons-01>`
  — explicitly contrasted with `[Constraint: Fail-Closed on Trace Read
  Failure] <adc-harness-budget-cons-04>`.
- `[Tool: invoke_adc_compiler] <adc-harness-manager-tool-01>` — the
  bridge function `[Tool: guarded_invoke] <adc-harness-budget-tool-02>` wraps.
- `[DataModel: CompilerPanic] <adc-harness-manager-datamodel-02>` — the
  variant `guarded_invoke` returns on budget breach.
- `[Tool: Runtime CLI Entry] <adc-harness-runtime-tool-02>` — the harness
  subprocess entry point used by `guarded_invoke`.
