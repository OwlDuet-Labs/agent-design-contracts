"""Static-analysis tests for the SCBench plugin.

Covers TestScenario [adc-harness-scbench-test-05] (Match Exhaustiveness on
CheckpointOutcome) and [Constraint: SCBench Owns The Session]
<adc-harness-scbench-cons-01>'s import-discipline subtest.
"""
from __future__ import annotations

import pathlib

from src.adc_harness._test_utils.match_check import (
    DEFAULT_VARIANT_REGISTRY,
    check_match_exhaustiveness,
)


_PLUGIN_ROOT = pathlib.Path(__file__).parents[2] / "src" / "adc_harness" / "scbench"


def test_default_registry_contains_checkpoint_outcome() -> None:
    """The 3-variant tuple must be the source of truth in the registry."""
    assert "CheckpointOutcome" in DEFAULT_VARIANT_REGISTRY
    assert DEFAULT_VARIANT_REGISTRY["CheckpointOutcome"] == (
        "CheckpointSuccess",
        "CheckpointFailure",
        "CheckpointBudgetCapped",
    )


def test_match_exhaustiveness_on_checkpoint_outcome_in_agent() -> None:
    violations = check_match_exhaustiveness(
        _PLUGIN_ROOT / "agent.py",
        sum_type="CheckpointOutcome",
    )
    assert violations == [], f"Found violations: {violations}"


def test_match_exhaustiveness_on_checkpoint_outcome_in_usage() -> None:
    violations = check_match_exhaustiveness(
        _PLUGIN_ROOT / "usage.py",
        sum_type="CheckpointOutcome",
    )
    assert violations == [], f"Found violations: {violations}"


def test_match_exhaustiveness_on_checkpoint_outcome_in_artifacts() -> None:
    violations = check_match_exhaustiveness(
        _PLUGIN_ROOT / "artifacts.py",
        sum_type="CheckpointOutcome",
    )
    assert violations == [], f"Found violations: {violations}"


def test_match_exhaustiveness_on_manager_result_in_agent() -> None:
    """The agent's run() also matches on ManagerComputationResult exhaustively."""
    violations = check_match_exhaustiveness(
        _PLUGIN_ROOT / "agent.py",
        sum_type="ManagerComputationResult",
    )
    assert violations == [], f"Found violations: {violations}"


def test_plugin_does_not_import_docker() -> None:
    """Per [Constraint: SCBench Owns The Session], the plugin must not own Docker."""
    for path in _PLUGIN_ROOT.rglob("*.py"):
        text = path.read_text()
        # We allow textual mentions in comments / docstrings; only reject real
        # `import docker` or `from docker` statements.
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            assert not stripped.startswith("import docker"), f"{path}: {line!r}"
            assert not stripped.startswith("from docker"), f"{path}: {line!r}"


def test_plugin_module_exports_agent_and_config() -> None:
    """Importing the package must expose the public surface."""
    from src.adc_harness import scbench

    assert hasattr(scbench, "AdcHarnessAgent")
    assert hasattr(scbench, "ScbenchAgentConfig")
    assert hasattr(scbench, "CheckpointOutcome")
    assert hasattr(scbench, "translate_checkpoint_to_contract")
    assert hasattr(scbench, "serialize_boundary_artifacts")
    assert hasattr(scbench, "trace_summary_to_token_usage")
    assert hasattr(scbench, "apply_outcome_to_usage_tracker")


def test_module_registers_agent_class_at_import_time() -> None:
    """register_agent is called at module-import time (Spot 3 verified pattern).

    Under adc-labs's venv, SCBench is absent and register_agent is a no-op
    shim — the test asserts the call site exists. Stage 3 exercises the
    real registration against SCBench's _AGENT_REGISTRY.
    """
    text = (_PLUGIN_ROOT / "agent.py").read_text()
    assert 'register_agent("adc_harness", AdcHarnessAgent)' in text
