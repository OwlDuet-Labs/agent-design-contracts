"""ADC harness budget — out-of-process cost / wall-clock kill-switch.

Implements the contract at ``contracts/harness/adc-harness-budget-008.md``.

Public surface:
- ``BudgetCap``, ``BudgetReport`` — config and final report dataclasses
- ``BudgetWatcher`` — bounded-thread JSONL trace tailer + signal kill-switch
- ``guarded_invoke`` — convenience wrapper composing watcher + bridge

The watcher runs in the *parent* process and consumes the JSONL trace stream
emitted by ``[Tool: Tracer] <adc-harness-tracing-tool-01>``. The harness
itself remains synchronous and event-hook-free per
``[Constraint: No Event Hooks] <adc-harness-core-constraint-01>``.
"""
from .cap import BudgetCap, BudgetReport
from .guarded import guarded_invoke
from .watcher import BudgetWatcher

__all__ = [
    "BudgetCap",
    "BudgetReport",
    "BudgetWatcher",
    "guarded_invoke",
]
