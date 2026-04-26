"""Tests for src/adc_harness/budget/cap.py — BudgetCap + BudgetReport.

Validates Parity for:
- adc-harness-budget-dm-01 (BudgetCap)
- adc-harness-budget-dm-02 (BudgetReport)
"""
from __future__ import annotations

import dataclasses

import pytest

from src.adc_harness.budget.cap import BudgetCap, BudgetReport


# adc-harness-budget-dm-01 — defaults
def test_budget_cap_defaults() -> None:
    cap = BudgetCap()
    assert cap.max_cost_usd == 5.0
    assert cap.max_wall_seconds == 600
    assert cap.poll_interval_s == 0.5
    assert cap.startup_grace_s == 5.0


# adc-harness-budget-dm-01 — frozen
def test_budget_cap_is_frozen() -> None:
    cap = BudgetCap()
    with pytest.raises(dataclasses.FrozenInstanceError):
        cap.max_cost_usd = 999.0  # type: ignore[misc]


# adc-harness-budget-dm-01 — slots
def test_budget_cap_uses_slots() -> None:
    cap = BudgetCap()
    # @dataclass(slots=True) prevents arbitrary attribute assignment.
    # The exact exception varies by CPython version: FrozenInstanceError,
    # AttributeError ("no attribute"), or TypeError from the __setattr__
    # interaction between @dataclass(frozen=True, slots=True). Accept any.
    with pytest.raises((AttributeError, dataclasses.FrozenInstanceError, TypeError)):
        cap.bogus = 1  # type: ignore[attr-defined]


# adc-harness-budget-dm-01 — from_env honors explicit values
def test_budget_cap_from_env_uses_explicit_values(monkeypatch) -> None:
    monkeypatch.setenv("ADC_HARNESS_BUDGET_USD", "12.5")
    monkeypatch.setenv("ADC_HARNESS_BUDGET_SECONDS", "120")
    cap = BudgetCap.from_env()
    assert cap.max_cost_usd == 12.5
    assert cap.max_wall_seconds == 120


# adc-harness-budget-dm-01 — from_env falls back when env vars missing
def test_budget_cap_from_env_falls_back_on_missing(monkeypatch) -> None:
    monkeypatch.delenv("ADC_HARNESS_BUDGET_USD", raising=False)
    monkeypatch.delenv("ADC_HARNESS_BUDGET_SECONDS", raising=False)
    cap = BudgetCap.from_env()
    # Falls back to dataclass defaults.
    assert cap.max_cost_usd == 5.0
    assert cap.max_wall_seconds == 600


# adc-harness-budget-dm-01 — from_env tolerates malformed values
def test_budget_cap_from_env_falls_back_on_malformed(monkeypatch) -> None:
    monkeypatch.setenv("ADC_HARNESS_BUDGET_USD", "not-a-float")
    monkeypatch.setenv("ADC_HARNESS_BUDGET_SECONDS", "definitely-not-int")
    cap = BudgetCap.from_env()
    assert cap.max_cost_usd == 5.0
    assert cap.max_wall_seconds == 600


def test_budget_cap_from_env_rejects_non_positive(monkeypatch) -> None:
    """Zero or negative values fall back to defaults — they are nonsensical."""
    monkeypatch.setenv("ADC_HARNESS_BUDGET_USD", "-1.0")
    monkeypatch.setenv("ADC_HARNESS_BUDGET_SECONDS", "0")
    cap = BudgetCap.from_env()
    assert cap.max_cost_usd == 5.0
    assert cap.max_wall_seconds == 600


# adc-harness-budget-dm-02 — defaults
def test_budget_report_defaults() -> None:
    rep = BudgetReport()
    assert rep.triggered is False
    assert rep.reason == ""
    assert rep.final_cost_usd == 0.0
    assert rep.final_wall_seconds == 0.0
    assert isinstance(rep.cap, BudgetCap)


# adc-harness-budget-dm-02 — frozen
def test_budget_report_is_frozen() -> None:
    rep = BudgetReport()
    with pytest.raises(dataclasses.FrozenInstanceError):
        rep.triggered = True  # type: ignore[misc]


def test_budget_report_carries_cap_with_real_values() -> None:
    cap = BudgetCap(max_cost_usd=3.14, max_wall_seconds=42, poll_interval_s=0.25)
    rep = BudgetReport(
        triggered=True,
        reason="cost_exceeded",
        final_cost_usd=3.5,
        final_wall_seconds=10.0,
        cap=cap,
    )
    assert rep.cap.max_cost_usd == 3.14
    assert rep.cap.max_wall_seconds == 42
    assert rep.final_cost_usd == 3.5
