"""Tests for translate_checkpoint_to_contract.

Covers Parity tests under [Algorithm: CheckpointToContractTranslation]
<adc-harness-scbench-algo-01>.
"""
from __future__ import annotations

import pathlib

from src.adc_harness.scbench.translation import (
    translate_checkpoint_to_contract,
    write_contract_yaml,
)


def _seed_workspace_with_py_file(workspace: pathlib.Path) -> None:
    """Write a stub *.py file so the baseline gate is emitted.

    Phase 9a fix #1 made the baseline gate conditional on the workspace
    containing at least one ``*.py`` file at translation time. Tests that
    pre-date the fix and assume the gate always fires now seed a file.
    """
    (workspace / "src").mkdir(exist_ok=True)
    (workspace / "src" / "_seed.py").write_text("# seed\n")


def test_emits_two_steps_when_no_test_delta(tmp_path: pathlib.Path) -> None:
    _seed_workspace_with_py_file(tmp_path)
    contract = translate_checkpoint_to_contract(
        task="Add a function add(a, b) returning a+b in src/calc.py.",
        workspace=tmp_path,
        checkpoint_index=1,
    )
    assert len(contract.sequence) == 2
    assert contract.sequence[0].step_id == "00_baseline_preservation_gate"
    assert contract.sequence[1].step_id == "01_implement_checkpoint"


def test_emits_three_steps_when_test_delta_present(tmp_path: pathlib.Path) -> None:
    _seed_workspace_with_py_file(tmp_path)
    contract = translate_checkpoint_to_contract(
        task="Add edge cases. test_delta: include negatives and zeros.",
        workspace=tmp_path,
        checkpoint_index=2,
    )
    assert len(contract.sequence) == 3
    assert contract.sequence[2].step_id == "02_edge_cases"


def test_baseline_gate_expected_outputs_enumerates_existing_py_files(
    tmp_path: pathlib.Path,
) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "calc.py").write_text("# calc\n")
    (tmp_path / "src" / "util.py").write_text("# util\n")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_calc.py").write_text("def test_x(): pass\n")

    contract = translate_checkpoint_to_contract(
        task="Add subtract.", workspace=tmp_path, checkpoint_index=1,
    )
    expected = contract.sequence[0].expected_outputs
    paths_str = sorted(str(p) for p in expected)
    assert "src/calc.py" in paths_str
    assert "src/util.py" in paths_str
    assert "tests/test_calc.py" in paths_str


def test_baseline_gate_skips_pycache_and_venv(tmp_path: pathlib.Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "real.py").write_text("# real\n")
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "junk.py").write_text("# cached\n")
    (tmp_path / ".venv" / "lib").mkdir(parents=True)
    (tmp_path / ".venv" / "lib" / "x.py").write_text("# venv\n")

    contract = translate_checkpoint_to_contract(
        task="X", workspace=tmp_path, checkpoint_index=1,
    )
    paths_str = [str(p) for p in contract.sequence[0].expected_outputs]
    assert paths_str == ["src/real.py"]


def test_implement_step_uses_complex_logic_complexity(tmp_path: pathlib.Path) -> None:
    _seed_workspace_with_py_file(tmp_path)
    contract = translate_checkpoint_to_contract(
        task="X", workspace=tmp_path, checkpoint_index=1,
    )
    impl = contract.sequence[1]
    assert impl.complexity == "complex_logic"
    assert "write_file" in impl.low_level_tools


def test_baseline_step_uses_routine_coding_complexity(tmp_path: pathlib.Path) -> None:
    _seed_workspace_with_py_file(tmp_path)
    contract = translate_checkpoint_to_contract(
        task="X", workspace=tmp_path, checkpoint_index=1,
    )
    baseline = contract.sequence[0]
    assert baseline.complexity == "routine_coding"


def test_global_rules_include_inherited_five_plus_scbench_rule(
    tmp_path: pathlib.Path,
) -> None:
    contract = translate_checkpoint_to_contract(
        task="X", workspace=tmp_path, checkpoint_index=1,
    )
    rules = contract.global_rules
    assert len(rules) == 6
    rules_text = "\n".join(rules)
    assert "NO EVENT HOOKS" in rules_text
    assert "ALGEBRAIC DATA TYPES" in rules_text
    assert "COPRODUCTS ONLY" in rules_text
    assert "LINEAR WORKSPACE" in rules_text
    assert "PARANOID I/O" in rules_text
    assert "SCBENCH WORKSPACE" in rules_text


def test_task_text_truncated_when_over_2000_chars(tmp_path: pathlib.Path) -> None:
    _seed_workspace_with_py_file(tmp_path)
    huge_task = "x" * 5000
    contract = translate_checkpoint_to_contract(
        task=huge_task, workspace=tmp_path, checkpoint_index=1,
    )
    # Implement step is sequence[1] when baseline gate is present.
    impl_desc = contract.sequence[1].description
    assert len(impl_desc) <= 2100  # 2000 + truncation marker
    assert "truncated" in impl_desc


def test_success_command_uses_uv_run_pytest(tmp_path: pathlib.Path) -> None:
    contract = translate_checkpoint_to_contract(
        task="X", workspace=tmp_path, checkpoint_index=1,
    )
    for step in contract.sequence:
        assert step.success_command == "uv run pytest tests/ -q"


def test_intent_includes_checkpoint_index_and_task_prefix(tmp_path: pathlib.Path) -> None:
    contract = translate_checkpoint_to_contract(
        task="Implement feature X with semantics Y.",
        workspace=tmp_path,
        checkpoint_index=3,
    )
    assert "SCBench checkpoint 3" in contract.intent
    assert "Implement feature X" in contract.intent


def test_last_outcome_note_threaded_into_baseline_description(
    tmp_path: pathlib.Path,
) -> None:
    _seed_workspace_with_py_file(tmp_path)
    contract = translate_checkpoint_to_contract(
        task="X",
        workspace=tmp_path,
        checkpoint_index=2,
        last_outcome_note="Prior checkpoint ckpt-001 succeeded at sha=abc.",
    )
    assert "Prior checkpoint ckpt-001 succeeded" in contract.sequence[0].description


def test_write_contract_yaml_round_trips_through_from_yaml(
    tmp_path: pathlib.Path,
) -> None:
    """Round-trip the contract through YAML so the harness can load it."""
    from src.adc_harness.domain import ADCContract

    _seed_workspace_with_py_file(tmp_path)
    contract = translate_checkpoint_to_contract(
        task="Round trip test",
        workspace=tmp_path,
        checkpoint_index=1,
    )
    out_path = tmp_path / "round_trip.yaml"
    write_contract_yaml(contract, out_path)
    reloaded = ADCContract.from_yaml(out_path)
    assert reloaded.intent == contract.intent
    assert reloaded.global_rules == contract.global_rules
    assert len(reloaded.sequence) == len(contract.sequence)
    assert reloaded.sequence[0].step_id == "00_baseline_preservation_gate"


# ---------------------------------------------------------------------------
# Phase 9a fix #1 — empty workspace skips the baseline gate
# ---------------------------------------------------------------------------


def test_skip_baseline_gate_when_workspace_empty(tmp_path: pathlib.Path) -> None:
    """Empty workspace (no *.py files) → contract has no baseline gate.

    The implement step becomes sequence[0]. This is the common SCBench
    checkpoint-1 case the smoke trace surfaced as a thrashing-escalation
    sink: no files to verify means the gate's pre-turn shortcut still
    fires, but only after spawning the worker; worse, the LLM was observed
    exploring the empty workspace via ls/cat for ≥3 turns.
    """
    contract = translate_checkpoint_to_contract(
        task="Implement add(a, b) in src/calc.py.",
        workspace=tmp_path,
        checkpoint_index=1,
    )
    assert len(contract.sequence) == 1
    assert contract.sequence[0].step_id == "01_implement_checkpoint"
    step_ids = tuple(s.step_id for s in contract.sequence)
    assert "00_baseline_preservation_gate" not in step_ids


def test_skip_baseline_gate_when_workspace_empty_with_test_delta(
    tmp_path: pathlib.Path,
) -> None:
    """Empty workspace + test_delta token → 2 steps (implement + edge_cases)."""
    contract = translate_checkpoint_to_contract(
        task="Implement X. test_delta: cover empties and negatives.",
        workspace=tmp_path,
        checkpoint_index=1,
    )
    assert len(contract.sequence) == 2
    assert contract.sequence[0].step_id == "01_implement_checkpoint"
    assert contract.sequence[1].step_id == "02_edge_cases"


def test_includes_baseline_gate_when_workspace_has_python(
    tmp_path: pathlib.Path,
) -> None:
    """Workspace with *.py → baseline gate emitted as sequence[0]."""
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "existing.py").write_text("def already_here(): pass\n")
    contract = translate_checkpoint_to_contract(
        task="Add new function.",
        workspace=tmp_path,
        checkpoint_index=2,
    )
    assert contract.sequence[0].step_id == "00_baseline_preservation_gate"
    # Baseline gate's expected_outputs enumerates the existing file.
    expected_paths = [str(p) for p in contract.sequence[0].expected_outputs]
    assert "src/existing.py" in expected_paths


def test_baseline_gate_skipped_when_only_excluded_dirs_have_python(
    tmp_path: pathlib.Path,
) -> None:
    """Files in __pycache__/.venv don't count → baseline gate still skipped."""
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "junk.py").write_text("# junk\n")
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "x.py").write_text("# venv\n")

    contract = translate_checkpoint_to_contract(
        task="X", workspace=tmp_path, checkpoint_index=1,
    )
    step_ids = tuple(s.step_id for s in contract.sequence)
    assert "00_baseline_preservation_gate" not in step_ids
    assert step_ids[0] == "01_implement_checkpoint"
