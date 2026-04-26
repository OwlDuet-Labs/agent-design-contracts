"""Tests for src/adc_harness/manager/contract_schema.py.

Validates Parity for:
- adc-harness-manager-datamodel-01 (DraftContract / ValidationOutcome)
"""
from __future__ import annotations

import dataclasses

import pytest
import yaml

from src.adc_harness.domain import ADCContract, SequenceStep
from src.adc_harness.manager.contract_schema import (
    INHERITED_GLOBAL_RULES,
    DraftContract,
    ValidationOutcome,
)


def _good_step(step_id: str = "01_bootstrap") -> SequenceStep:
    return SequenceStep(
        step_id=step_id,
        description="bootstrap",
        complexity="routine_coding",
        low_level_tools=("read_file", "run_bash"),
        success_command="pytest tests/",
    )


def _good_draft() -> DraftContract:
    return DraftContract(
        intent="testing",
        global_rules=INHERITED_GLOBAL_RULES + ("project-specific-rule",),
        sequence=(_good_step(),),
    )


def test_validation_outcome_is_frozen() -> None:
    outcome = ValidationOutcome(valid=True)
    assert dataclasses.is_dataclass(outcome)
    with pytest.raises(dataclasses.FrozenInstanceError):
        outcome.valid = False  # type: ignore[misc]


def test_valid_draft_round_trips_to_adccontract() -> None:
    draft = _good_draft()
    outcome = draft.validate()
    assert outcome.valid is True
    adc = draft.to_adc_contract()
    assert isinstance(adc, ADCContract)
    assert adc.intent == draft.intent
    assert adc.sequence == draft.sequence


def test_unknown_complexity_rejected() -> None:
    bad_step = SequenceStep(
        step_id="01_step",
        description="x",
        complexity="not_a_real_tier",
        low_level_tools=("run_bash",),
        success_command="pytest tests/",
    )
    draft = DraftContract(
        intent="x",
        global_rules=INHERITED_GLOBAL_RULES,
        sequence=(bad_step,),
    )
    outcome = draft.validate()
    assert outcome.valid is False
    assert any("unknown complexity" in e for e in outcome.errors)


def test_non_deterministic_success_command_rejected() -> None:
    bad_step = SequenceStep(
        step_id="01_step",
        description="x",
        complexity="routine_coding",
        low_level_tools=("run_bash",),
        success_command="please verify the output looks correct",
    )
    draft = DraftContract(
        intent="x",
        global_rules=INHERITED_GLOBAL_RULES,
        sequence=(bad_step,),
    )
    outcome = draft.validate()
    assert outcome.valid is False
    assert any("not allowlisted" in e for e in outcome.errors)


def test_step_id_regex_enforced() -> None:
    bad_step = SequenceStep(
        step_id="bootstrap",  # missing NN_ prefix
        description="x",
        complexity="routine_coding",
        low_level_tools=("run_bash",),
        success_command="pytest tests/",
    )
    draft = DraftContract(
        intent="x",
        global_rules=INHERITED_GLOBAL_RULES,
        sequence=(bad_step,),
    )
    outcome = draft.validate()
    assert outcome.valid is False
    assert any("step_id" in e for e in outcome.errors)


def test_empty_low_level_tools_rejected() -> None:
    bad_step = SequenceStep(
        step_id="01_step",
        description="x",
        complexity="routine_coding",
        low_level_tools=(),
        success_command="pytest tests/",
    )
    draft = DraftContract(
        intent="x",
        global_rules=INHERITED_GLOBAL_RULES,
        sequence=(bad_step,),
    )
    outcome = draft.validate()
    assert outcome.valid is False
    assert any("low_level_tools" in e for e in outcome.errors)


def test_unknown_tool_rejected() -> None:
    bad_step = SequenceStep(
        step_id="01_step",
        description="x",
        complexity="routine_coding",
        low_level_tools=("rocket_launcher",),
        success_command="pytest tests/",
    )
    draft = DraftContract(
        intent="x",
        global_rules=INHERITED_GLOBAL_RULES,
        sequence=(bad_step,),
    )
    outcome = draft.validate()
    assert outcome.valid is False
    assert any("rocket_launcher" in e for e in outcome.errors)


def test_inherited_global_rules_required() -> None:
    """All five inherited rules must appear in DraftContract.global_rules."""
    draft = DraftContract(
        intent="x",
        global_rules=("only-one-rule",),
        sequence=(_good_step(),),
    )
    outcome = draft.validate()
    assert outcome.valid is False
    # Five missing-rule errors expected.
    missing_count = sum(1 for e in outcome.errors if "inherited global rule" in e)
    assert missing_count == len(INHERITED_GLOBAL_RULES)


def test_from_yaml_file_roundtrips(tmp_path) -> None:
    contract_path = tmp_path / "contract.yaml"
    contract_path.write_text(
        yaml.safe_dump(
            {
                "intent": "yaml-loaded",
                "global_rules": list(INHERITED_GLOBAL_RULES),
                "sequence": [
                    {
                        "step_id": "01_step",
                        "description": "demo",
                        "complexity": "routine_coding",
                        "low_level_tools": ["read_file", "run_bash"],
                        "success_command": "pytest tests/test_x.py",
                    }
                ],
            }
        )
    )
    draft = DraftContract.from_yaml_file(contract_path)
    assert draft.intent == "yaml-loaded"
    outcome = draft.validate()
    assert outcome.valid is True, outcome.errors
