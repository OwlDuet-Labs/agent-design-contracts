"""LLMUsage and ModelCostRate — the benchmark-critical event.

Implements:
- ADC-IMPLEMENTS: adc-harness-tracing-dm-02   (LLMUsage)
- ADC-IMPLEMENTS: adc-harness-tracing-dm-03   (ModelCostRate)
- ADC-IMPLEMENTS: adc-harness-tracing-algo-03 (TokenAccounting cost helper)

LLMUsage captures one LLM API response's token / cost accounting. Cost is
computed at construction time via ``ModelCostRate`` lookup so the recorded
cost reflects the rate active when the call was made (not at summary time
when rate tables may have changed).

The default rate table covers the Claude 4.x family at rates published by
Anthropic at contract creation date. Unknown models fall back to a
conservative (highest-tier) rate to avoid under-counting cost in benchmarks.
"""
from __future__ import annotations

from dataclasses import dataclass


# ADC-IMPLEMENTS: adc-harness-tracing-dm-03
@dataclass(frozen=True, slots=True)
class ModelCostRate:
    """Per-model pricing record for converting token counts into USD cost.

    All rates are USD per million tokens (per-MTok). Cache rates are typically
    different from non-cached rates: Anthropic's cache reads are ~10x cheaper
    than non-cached input; cache writes (5-minute TTL) are ~1.25x non-cached
    input.
    """

    model_id: str = ""
    input_per_mtok: float = 0.0
    output_per_mtok: float = 0.0
    cache_read_per_mtok: float = 0.0
    cache_write_per_mtok: float = 0.0


# Default rate table for the Claude 4.x family.
#
# Sources: rates published by Anthropic at contract creation date (2026-04-25).
# Editable: callers may extend or replace this table by passing their own
# ``rate_table`` to :func:`compute_cost_usd`.
DEFAULT_RATE_TABLE: dict[str, ModelCostRate] = {
    # Claude Opus 4.x
    "claude-opus-4": ModelCostRate(
        model_id="claude-opus-4",
        input_per_mtok=15.0,
        output_per_mtok=75.0,
        cache_read_per_mtok=1.5,
        cache_write_per_mtok=18.75,
    ),
    "claude-opus-4-20250514": ModelCostRate(
        model_id="claude-opus-4-20250514",
        input_per_mtok=15.0,
        output_per_mtok=75.0,
        cache_read_per_mtok=1.5,
        cache_write_per_mtok=18.75,
    ),
    "claude-opus-4-7": ModelCostRate(
        model_id="claude-opus-4-7",
        input_per_mtok=15.0,
        output_per_mtok=75.0,
        cache_read_per_mtok=1.5,
        cache_write_per_mtok=18.75,
    ),
    # Claude Sonnet 4.x
    "claude-sonnet-4": ModelCostRate(
        model_id="claude-sonnet-4",
        input_per_mtok=3.0,
        output_per_mtok=15.0,
        cache_read_per_mtok=0.3,
        cache_write_per_mtok=3.75,
    ),
    "claude-sonnet-4-20250929": ModelCostRate(
        model_id="claude-sonnet-4-20250929",
        input_per_mtok=3.0,
        output_per_mtok=15.0,
        cache_read_per_mtok=0.3,
        cache_write_per_mtok=3.75,
    ),
    # Claude Haiku 4.x (low-tier)
    "claude-haiku-4": ModelCostRate(
        model_id="claude-haiku-4",
        input_per_mtok=0.8,
        output_per_mtok=4.0,
        cache_read_per_mtok=0.08,
        cache_write_per_mtok=1.0,
    ),
}


# Conservative fallback for unknown models — assume top-tier Opus rates so we
# never under-count cost in a benchmark.
_CONSERVATIVE_DEFAULT_RATE: ModelCostRate = ModelCostRate(
    model_id="<unknown>",
    input_per_mtok=15.0,
    output_per_mtok=75.0,
    cache_read_per_mtok=1.5,
    cache_write_per_mtok=18.75,
)


# ADC-IMPLEMENTS: adc-harness-tracing-algo-03
def compute_cost_usd(
    model_id: str,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
    rate_table: dict[str, ModelCostRate] | None = None,
) -> float:
    """Compute USD cost from token counts for a given model.

    Lookup order:
    1. ``rate_table[model_id]`` if provided.
    2. ``DEFAULT_RATE_TABLE[model_id]``.
    3. ``_CONSERVATIVE_DEFAULT_RATE`` (highest-tier Opus rates) for unknown models.
    """
    table = rate_table if rate_table is not None else DEFAULT_RATE_TABLE
    rate = table.get(model_id, _CONSERVATIVE_DEFAULT_RATE)
    return (
        input_tokens * rate.input_per_mtok / 1_000_000
        + output_tokens * rate.output_per_mtok / 1_000_000
        + cache_read_tokens * rate.cache_read_per_mtok / 1_000_000
        + cache_write_tokens * rate.cache_write_per_mtok / 1_000_000
    )


# ADC-IMPLEMENTS: adc-harness-tracing-dm-02
@dataclass(frozen=True, slots=True)
class LLMUsage:
    """One LLM API response's token / cost accounting.

    Required fields match the return shapes of Anthropic, OpenAI, and Gemini
    SDKs so an adapter layer can populate it from any provider.

    ``cost_usd`` is computed at construction time (not at summary time), locking
    in the rate active when the call was made.
    """

    block_id: str = ""
    turn_index: int = 0
    model: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: float = 0.0
    event_type: str = "llm_usage"
    event_schema_version: str = "1.0"
    wallclock_iso: str = ""

    @classmethod
    def from_token_counts(
        cls,
        block_id: str,
        turn_index: int,
        model: str,
        input_tokens: int,
        output_tokens: int,
        cache_read_tokens: int = 0,
        cache_write_tokens: int = 0,
        wallclock_iso: str = "",
        rate_table: dict[str, ModelCostRate] | None = None,
    ) -> "LLMUsage":
        """Construct an LLMUsage with cost computed from counts + rate table.

        This is the canonical constructor; it locks in the active rate at
        emission time.
        """
        cost = compute_cost_usd(
            model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cache_read_tokens=cache_read_tokens,
            cache_write_tokens=cache_write_tokens,
            rate_table=rate_table,
        )
        return cls(
            block_id=block_id,
            turn_index=turn_index,
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cache_read_tokens=cache_read_tokens,
            cache_write_tokens=cache_write_tokens,
            cost_usd=cost,
            wallclock_iso=wallclock_iso,
        )

    @classmethod
    def from_anthropic_response(
        cls,
        response,  # noqa: ANN001 — duck-typed Anthropic SDK response
        block_id: str,
        turn_index: int,
        model: str,
        wallclock_iso: str = "",
        rate_table: dict[str, ModelCostRate] | None = None,
    ) -> "LLMUsage":
        """Build an LLMUsage from an Anthropic SDK response object.

        Reads ``response.usage.input_tokens``, ``response.usage.output_tokens``,
        ``response.usage.cache_read_input_tokens``, and
        ``response.usage.cache_creation_input_tokens``. Missing fields default
        to 0 (e.g., older SDK versions without cache fields).

        Tolerates both attribute-style access (``response.usage.input_tokens``)
        and dict-style access (``response['usage']['input_tokens']``) so
        adapters can pass either form.
        """
        usage = _get(response, "usage", default=None)
        if usage is None:
            return cls(
                block_id=block_id,
                turn_index=turn_index,
                model=model,
                wallclock_iso=wallclock_iso,
            )
        input_tokens = int(_get(usage, "input_tokens", default=0))
        output_tokens = int(_get(usage, "output_tokens", default=0))
        cache_read_tokens = int(_get(usage, "cache_read_input_tokens", default=0))
        cache_write_tokens = int(_get(usage, "cache_creation_input_tokens", default=0))
        return cls.from_token_counts(
            block_id=block_id,
            turn_index=turn_index,
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cache_read_tokens=cache_read_tokens,
            cache_write_tokens=cache_write_tokens,
            wallclock_iso=wallclock_iso,
            rate_table=rate_table,
        )


def _get(obj, name: str, default=None):
    """Tolerate both attribute and dict access on response/usage objects."""
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


__all__ = [
    "DEFAULT_RATE_TABLE",
    "LLMUsage",
    "ModelCostRate",
    "compute_cost_usd",
]
