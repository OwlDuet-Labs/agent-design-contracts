"""Tests for src/adc_harness/tracing/llm_usage.py.

Validates Parity for:
- adc-harness-tracing-dm-02   (LLMUsage)
- adc-harness-tracing-dm-03   (ModelCostRate, default rate table)
- adc-harness-tracing-algo-03 (TokenAccounting / compute_cost_usd)
"""
from __future__ import annotations

import dataclasses

import pytest

from src.adc_harness.tracing.llm_usage import (
    DEFAULT_RATE_TABLE,
    LLMUsage,
    ModelCostRate,
    compute_cost_usd,
)


# adc-harness-tracing-dm-02
def test_llm_usage_is_frozen() -> None:
    usage = LLMUsage()
    assert dataclasses.is_dataclass(usage)
    with pytest.raises(dataclasses.FrozenInstanceError):
        usage.cost_usd = 1.0  # type: ignore[misc]


def test_llm_usage_defaults() -> None:
    """All numeric fields default to 0; strings default to ""."""
    usage = LLMUsage()
    assert usage.input_tokens == 0
    assert usage.output_tokens == 0
    assert usage.cache_read_tokens == 0
    assert usage.cache_write_tokens == 0
    assert usage.cost_usd == 0.0
    assert usage.model == ""
    assert usage.event_type == "llm_usage"
    assert usage.event_schema_version == "1.0"


def test_llm_usage_cost_computation() -> None:
    """from_token_counts locks in the active rate."""
    usage = LLMUsage.from_token_counts(
        block_id="01",
        turn_index=0,
        model="claude-opus-4",
        input_tokens=1_000_000,
        output_tokens=1_000_000,
    )
    # Opus rates: 15/MTok input, 75/MTok output → 15 + 75 = 90 USD.
    assert usage.cost_usd == pytest.approx(90.0)


def test_llm_usage_cost_includes_cache() -> None:
    usage = LLMUsage.from_token_counts(
        block_id="01",
        turn_index=0,
        model="claude-opus-4",
        input_tokens=0,
        output_tokens=0,
        cache_read_tokens=1_000_000,
        cache_write_tokens=1_000_000,
    )
    # Opus cache: 1.5/MTok read + 18.75/MTok write = 20.25 USD.
    assert usage.cost_usd == pytest.approx(20.25)


def test_llm_usage_from_anthropic_response_shape() -> None:
    """Adapter handles attribute-style Anthropic SDK response."""
    class FakeUsage:
        input_tokens = 100
        output_tokens = 200
        cache_read_input_tokens = 50
        cache_creation_input_tokens = 25

    class FakeResponse:
        usage = FakeUsage()

    usage = LLMUsage.from_anthropic_response(
        FakeResponse(),
        block_id="01",
        turn_index=0,
        model="claude-sonnet-4",
    )
    assert usage.input_tokens == 100
    assert usage.output_tokens == 200
    assert usage.cache_read_tokens == 50
    assert usage.cache_write_tokens == 25
    assert usage.cost_usd > 0.0


def test_llm_usage_from_anthropic_response_dict_form() -> None:
    """Adapter also handles dict-style usage payloads."""
    response = {
        "usage": {
            "input_tokens": 10,
            "output_tokens": 20,
            "cache_read_input_tokens": 0,
            "cache_creation_input_tokens": 0,
        }
    }
    usage = LLMUsage.from_anthropic_response(
        response, block_id="01", turn_index=0, model="claude-haiku-4"
    )
    assert usage.input_tokens == 10
    assert usage.output_tokens == 20


def test_llm_usage_from_anthropic_missing_usage_returns_zeros() -> None:
    """Tolerate responses without a usage block."""
    class NoUsage:
        pass

    usage = LLMUsage.from_anthropic_response(
        NoUsage(), block_id="01", turn_index=0, model="x"
    )
    assert usage.input_tokens == 0
    assert usage.cost_usd == 0.0


# adc-harness-tracing-dm-03
def test_model_cost_rate_is_frozen() -> None:
    rate = ModelCostRate(model_id="x")
    assert dataclasses.is_dataclass(rate)
    with pytest.raises(dataclasses.FrozenInstanceError):
        rate.input_per_mtok = 1.0  # type: ignore[misc]


def test_default_rate_table_includes_claude_4_family() -> None:
    """Default rate table covers Opus, Sonnet, Haiku 4.x at minimum."""
    keys = set(DEFAULT_RATE_TABLE.keys())
    assert any("opus" in k for k in keys)
    assert any("sonnet" in k for k in keys)
    assert any("haiku" in k for k in keys)


def test_default_rate_table_rates_positive() -> None:
    """Every rate in the default table has positive USD-per-MTok values."""
    for model_id, rate in DEFAULT_RATE_TABLE.items():
        assert rate.input_per_mtok > 0, model_id
        assert rate.output_per_mtok > 0, model_id


def test_unknown_model_falls_back_to_conservative_rate() -> None:
    """Unknown model_id uses conservative (highest-tier) fallback so cost ≥ Opus."""
    cost_unknown = compute_cost_usd(
        "totally-made-up-model-2030",
        input_tokens=1_000_000,
        output_tokens=0,
    )
    cost_opus = compute_cost_usd(
        "claude-opus-4",
        input_tokens=1_000_000,
        output_tokens=0,
    )
    # Conservative fallback uses Opus rates → equal or higher than known Opus.
    assert cost_unknown >= cost_opus
    assert cost_unknown == pytest.approx(15.0)


def test_compute_cost_with_custom_rate_table() -> None:
    custom = {
        "fake-model": ModelCostRate(
            model_id="fake-model",
            input_per_mtok=10.0,
            output_per_mtok=50.0,
            cache_read_per_mtok=1.0,
            cache_write_per_mtok=12.5,
        )
    }
    cost = compute_cost_usd(
        "fake-model",
        input_tokens=1_000_000,
        output_tokens=1_000_000,
        rate_table=custom,
    )
    assert cost == pytest.approx(60.0)


def test_compute_cost_zero_tokens_zero_cost() -> None:
    assert compute_cost_usd("claude-opus-4", 0, 0) == 0.0
