"""Tests for src/adc_harness/clients/runtime_wiring.py.

Phase 8.2.1 Bug 3: the production runtime factory must refuse to construct
an LLM client when ``ADC_HARNESS_DISABLE_PRODUCTION_FACTORY=1`` is set in
the env. The kill-switch is set globally for the test suite via
``tests/conftest.py``, so this test simply asserts the factory raises. The
inverse path (kill-switch absent → real client) is exercised in the live
runs, not in unit tests, because constructing AnthropicClient pulls in the
SDK and would risk a real API call if ANTHROPIC_API_KEY were set.
"""
from __future__ import annotations

import os

import pytest

from src.adc_harness.clients.runtime_wiring import build_default_runtime
from src.adc_harness.domain import ADCContract


def test_build_default_runtime_refuses_when_kill_switch_set(tmp_path) -> None:
    """The kill-switch is honored: factory raises RuntimeError, no SDK load.

    The conftest.py sets ADC_HARNESS_DISABLE_PRODUCTION_FACTORY=1 for the
    entire suite. We assert that the factory's first action is to check the
    env var and raise — preventing any accidental live-API construction.
    """
    assert os.environ.get("ADC_HARNESS_DISABLE_PRODUCTION_FACTORY") == "1", (
        "conftest.py should have set the kill-switch for the test suite"
    )
    contract = ADCContract(intent="test")
    with pytest.raises(RuntimeError) as excinfo:
        build_default_runtime(contract, str(tmp_path))
    msg = str(excinfo.value)
    assert "ADC_HARNESS_DISABLE_PRODUCTION_FACTORY" in msg
    assert "kill-switch" in msg.lower() or "refuses" in msg.lower()


def test_kill_switch_can_be_disabled_per_test(tmp_path, monkeypatch) -> None:
    """A test can opt OUT of the kill-switch via monkeypatch.delenv.

    Even with the kill-switch removed, we don't actually invoke the factory
    here (that would risk a real SDK init). We just assert the env var is
    no longer set. This documents the escape hatch for tests that need to
    exercise the production factory directly with a mocked SDK client.
    """
    monkeypatch.delenv("ADC_HARNESS_DISABLE_PRODUCTION_FACTORY", raising=False)
    assert "ADC_HARNESS_DISABLE_PRODUCTION_FACTORY" not in os.environ
