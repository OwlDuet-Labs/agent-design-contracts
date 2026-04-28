"""SCBench Agent plugin — wires the typed harness into SlopCodeBench.

Implements:
- ADC-IMPLEMENTS: adc-harness-scbench-impl-01  (plugin architecture)
- ADC-IMPLEMENTS: adc-harness-scbench-impl-02  (plugin registration)

Importing this module triggers two SCBench-side registrations when SCBench is
installed: ``ScbenchAgentConfig.__init_subclass__`` registers the config under
``"adc_harness"`` and the module-level ``register_agent("adc_harness", ...)``
call in ``agent.py`` registers the agent class. When SCBench is NOT installed
(e.g., adc-labs's own ``.venv``), the registrations no-op and the module's
public types remain importable for unit testing under the SCBench-less Protocol
shims defined in ``agent._scbench_shims``.

Per ``[Implementation: SCBench Plugin Registration] <adc-harness-scbench-impl-02>``,
SCBench's registry has no entry-point discovery (verified against
``slop_code/agent_runner/registry.py``); the host-side import of this module
must occur BEFORE ``slop_code.agent_runner.agents.__init__`` finishes, which is
arranged in production by ``scripts/run_scbench_with_adc.sh``.
"""
from __future__ import annotations

from .agent import (
    AdcHarnessAgent,
    SCBENCH_AVAILABLE,
)
from .config import ScbenchAgentConfig
from .outcomes import (
    CheckpointBudgetCapped,
    CheckpointFailure,
    CheckpointOutcome,
    CheckpointOutcomeVariants,
    CheckpointSuccess,
)
from .translation import translate_checkpoint_to_contract
from .usage import (
    apply_outcome_to_usage_tracker,
    trace_summary_to_token_usage,
)
from .artifacts import serialize_boundary_artifacts


__all__ = [
    "AdcHarnessAgent",
    "CheckpointBudgetCapped",
    "CheckpointFailure",
    "CheckpointOutcome",
    "CheckpointOutcomeVariants",
    "CheckpointSuccess",
    "SCBENCH_AVAILABLE",
    "ScbenchAgentConfig",
    "apply_outcome_to_usage_tracker",
    "serialize_boundary_artifacts",
    "trace_summary_to_token_usage",
    "translate_checkpoint_to_contract",
]
