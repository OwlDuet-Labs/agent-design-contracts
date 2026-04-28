"""Shims that make ``adc_harness.scbench`` importable without SCBench installed.

Implements:
- ADC-IMPLEMENTS: adc-harness-scbench-impl-02   (plugin registration)

When SCBench is installed in the active Python environment, this module
re-exports the real types. When SCBench is NOT installed (the common case for
adc-labs's own test ``.venv``), it defines minimal stand-ins so the rest of
``adc_harness.scbench`` can be imported and unit-tested with scripted fakes.

The shims are NOT a parallel implementation of SCBench's API surface — they
exist solely so the module loads. Tests that need the real shapes monkeypatch
or pass test doubles. The ``SCBENCH_AVAILABLE`` flag at the bottom advertises
which world we are in.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


SCBENCH_AVAILABLE: bool = False
SCBENCH_IMPORT_ERROR: str = ""

try:  # pragma: no cover - branch chosen at import time, exercised in Stage 3.
    from slop_code.agent_runner.agent import (  # type: ignore[import-not-found]
        Agent as _RealAgent,
        AgentConfigBase as _RealAgentConfigBase,
    )
    from slop_code.agent_runner.registry import (  # type: ignore[import-not-found]
        register_agent as _real_register_agent,
    )
    from slop_code.agent_runner.models import (  # type: ignore[import-not-found]
        AgentCostLimits as _RealAgentCostLimits,
    )

    Agent = _RealAgent
    AgentConfigBase = _RealAgentConfigBase
    register_agent = _real_register_agent
    AgentCostLimits = _RealAgentCostLimits
    SCBENCH_AVAILABLE = True

except Exception as exc:  # noqa: BLE001 - any import failure is a soft miss.
    SCBENCH_IMPORT_ERROR = f"{type(exc).__name__}: {exc}"

    class _ShimAgentBase:
        """Minimal stand-in for ``slop_code.agent_runner.agent.Agent``.

        Provides the ``__init__`` signature the real ABC exposes plus the
        ``usage`` / ``prior_cost`` instance attributes downstream code reads.
        Concrete methods raise ``NotImplementedError`` if called outside test
        fixtures that override them.
        """

        def __init__(
            self,
            agent_name: str,
            problem_name: str,
            cost_limits: Any,
            pricing: Any,
            verbose: bool,
        ) -> None:
            self.agent_name = agent_name
            self.problem_name = problem_name
            self.cost_limits = cost_limits
            self.pricing = pricing
            self.verbose = verbose
            self.prior_cost: float = 0.0
            self.usage = _ShimUsageTracker()

    @dataclass
    class _ShimAgentConfigBase:
        """Stand-in for ``AgentConfigBase``; just stores the kwargs verbatim."""

        type: str = "adc_harness"

        def __init_subclass__(cls, **kwargs: Any) -> None:  # type: ignore[override]
            # Real SCBench routes register=True through __init_subclass__; the
            # shim ignores both kwargs since we have no registry to populate.
            kwargs.pop("agent_type", None)
            kwargs.pop("register", None)
            super().__init_subclass__(**kwargs)

    def _shim_register_agent(agent_type: str, agent_cls: type) -> None:  # noqa: ARG001
        """No-op stand-in for ``register_agent`` when SCBench is absent."""
        return None

    @dataclass
    class _ShimAgentCostLimits:
        cost_limit: float = 0.0
        step_limit: int = 0
        net_cost_limit: float = 0.0

    Agent = _ShimAgentBase  # type: ignore[assignment,misc]
    AgentConfigBase = _ShimAgentConfigBase  # type: ignore[assignment,misc]
    register_agent = _shim_register_agent
    AgentCostLimits = _ShimAgentCostLimits  # type: ignore[assignment,misc]


# ---------------------------------------------------------------------------
# UsageTracker / TokenUsage shims (always defined — even when SCBench is
# present, our usage helpers operate on duck-typed shapes so the same
# implementation works with both real and fake trackers in tests).
# ---------------------------------------------------------------------------


@dataclass
class _ShimTokenUsage:
    """Mirror of ``slop_code.agent_runner.models.TokenUsage`` (mutable)."""

    input: int = 0
    output: int = 0
    cache_read: int = 0
    cache_write: int = 0
    reasoning: int = 0


@dataclass
class _ShimUsageTracker:
    """Mirror of ``slop_code.agent_runner.models.UsageTracker`` (mutable).

    ``step(cost, tokens)`` accumulates cost, increments steps by 1, and adds
    the provided ``TokenUsage`` to ``net_tokens`` field-by-field. Mirrors
    SCBench's documented behavior in ``docs/agents/agent-class.md``.
    """

    cost: float = 0.0
    steps: int = 0
    net_tokens: _ShimTokenUsage = field(default_factory=_ShimTokenUsage)
    current_tokens: _ShimTokenUsage = field(default_factory=_ShimTokenUsage)

    def step(self, cost: float, tokens: Any) -> None:
        self.cost += float(cost)
        self.steps += 1
        self.current_tokens = tokens
        self.net_tokens = _ShimTokenUsage(
            input=self.net_tokens.input + int(getattr(tokens, "input", 0) or 0),
            output=self.net_tokens.output + int(getattr(tokens, "output", 0) or 0),
            cache_read=self.net_tokens.cache_read + int(getattr(tokens, "cache_read", 0) or 0),
            cache_write=self.net_tokens.cache_write + int(getattr(tokens, "cache_write", 0) or 0),
            reasoning=self.net_tokens.reasoning + int(getattr(tokens, "reasoning", 0) or 0),
        )


def make_token_usage(
    input: int = 0,  # noqa: A002 - mirrors SCBench's field name
    output: int = 0,
    cache_read: int = 0,
    cache_write: int = 0,
    reasoning: int = 0,
) -> Any:
    """Construct the right ``TokenUsage`` flavor for the runtime environment.

    When SCBench is installed, returns a real ``TokenUsage``. When not,
    returns a ``_ShimTokenUsage`` with the same field shape. Both
    duck-equivalent for downstream code that only reads attributes.
    """
    if SCBENCH_AVAILABLE:
        try:  # pragma: no cover - exercised in Stage 3.
            from slop_code.agent_runner.models import TokenUsage  # type: ignore[import-not-found]

            return TokenUsage(
                input=input,
                output=output,
                cache_read=cache_read,
                cache_write=cache_write,
                reasoning=reasoning,
            )
        except Exception:  # noqa: BLE001 - degrade to shim on weird import error.
            pass
    return _ShimTokenUsage(
        input=input,
        output=output,
        cache_read=cache_read,
        cache_write=cache_write,
        reasoning=reasoning,
    )


__all__ = [
    "Agent",
    "AgentConfigBase",
    "AgentCostLimits",
    "SCBENCH_AVAILABLE",
    "SCBENCH_IMPORT_ERROR",
    "make_token_usage",
    "register_agent",
]
