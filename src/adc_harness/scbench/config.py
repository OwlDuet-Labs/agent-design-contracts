"""ScbenchAgentConfig — agent config for the SCBench plugin.

Implements:
- ADC-IMPLEMENTS: adc-harness-scbench-dm-01   (ScbenchAgentConfig)

The config carries (a) per-agent settings the SCBench runner consumes
(``type``, ``version``, ``cost_limits``) and (b) per-checkpoint harness
settings consumed by ``[Tool: BudgetWatcher] <adc-harness-budget-tool-01>``
and ``[Tool: DynamicModelRouter] <adc-harness-core-tool-01>``.

Because ``AgentConfigBase`` is Pydantic-derived in real SCBench but a plain
dataclass shim when SCBench is absent, we accept both runtime shapes by
declaring fields as plain attributes and overriding ``__init__`` to apply
sensible defaults regardless of the base class flavor.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ._scbench_shims import (
    AgentConfigBase,
    AgentCostLimits,
    SCBENCH_AVAILABLE,
)


_DEFAULT_HARNESS_MODEL_ID: str = "claude-sonnet-4-6"
_DEFAULT_DISPATCHER_MODEL_ID: str = "claude-haiku-4-5"
_DEFAULT_MAX_COST_USD_PER_CHECKPOINT: float = 5.00
_DEFAULT_MAX_WALL_SECONDS_PER_CHECKPOINT: int = 600


# When SCBench is installed, ``AgentConfigBase`` accepts ``agent_type=`` and
# ``register=`` keyword arguments via __init_subclass__. When SCBench is
# absent, the shim's __init_subclass__ silently swallows them. Either way the
# concrete class declaration is identical:
#
#   class ScbenchAgentConfig(AgentConfigBase, agent_type="adc_harness", register=True):
#
# We use the same form below.


# ADC-IMPLEMENTS: adc-harness-scbench-dm-01
class ScbenchAgentConfig(  # type: ignore[misc]
    AgentConfigBase,
    agent_type="adc_harness",
    register=True,
):
    """Pydantic-derived (under SCBench) or dataclass-derived (under shim) config.

    Field defaults match the contract spec. ``cost_limits`` defaults to a
    fresh ``AgentCostLimits()`` (zeros for unconfigured limits = "no limit"
    in SCBench's convention).
    """

    type: str = "adc_harness"
    version: str = "0.1.0"
    harness_model_id: str = _DEFAULT_HARNESS_MODEL_ID
    dispatcher_model_id: str = _DEFAULT_DISPATCHER_MODEL_ID
    max_cost_usd_per_checkpoint: float = _DEFAULT_MAX_COST_USD_PER_CHECKPOINT
    max_wall_seconds_per_checkpoint: int = _DEFAULT_MAX_WALL_SECONDS_PER_CHECKPOINT

    # When SCBench is present, Pydantic handles construction. When absent, the
    # shim is a plain class — we add a default __init__ that fills sensible
    # defaults. Detected at import time via SCBENCH_AVAILABLE.
    if not SCBENCH_AVAILABLE:

        def __init__(  # noqa: D401 - dataclass-style init for the shim path.
            self,
            type: str = "adc_harness",  # noqa: A002 - mirrors SCBench's field name
            version: str = "0.1.0",
            cost_limits: Any = None,
            harness_model_id: str = _DEFAULT_HARNESS_MODEL_ID,
            dispatcher_model_id: str = _DEFAULT_DISPATCHER_MODEL_ID,
            max_cost_usd_per_checkpoint: float = _DEFAULT_MAX_COST_USD_PER_CHECKPOINT,
            max_wall_seconds_per_checkpoint: int = _DEFAULT_MAX_WALL_SECONDS_PER_CHECKPOINT,
            **kwargs: Any,
        ) -> None:
            super().__init__()
            self.type = type
            self.version = version
            self.cost_limits = cost_limits if cost_limits is not None else AgentCostLimits()
            self.harness_model_id = harness_model_id
            self.dispatcher_model_id = dispatcher_model_id
            self.max_cost_usd_per_checkpoint = max_cost_usd_per_checkpoint
            self.max_wall_seconds_per_checkpoint = max_wall_seconds_per_checkpoint


__all__ = [
    "ScbenchAgentConfig",
]
