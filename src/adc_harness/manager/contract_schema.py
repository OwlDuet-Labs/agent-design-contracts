"""DraftContract validation helpers.

Implements:
- ADC-IMPLEMENTS: adc-harness-manager-datamodel-01 (DraftContract / ValidationOutcome)

DraftContract is a thin wrapper over ``ADCContract`` from
``src/adc_harness/domain.py`` plus the validation rules specified in
``[DataModel: DraftContract] <adc-harness-manager-datamodel-01>``. We import
``ADCContract`` rather than duplicating the type.
"""
from __future__ import annotations

import pathlib
import re
from dataclasses import dataclass

import yaml

from ..domain import ADCContract, SequenceStep
from ..router import VALID_COMPLEXITIES


# The five inherited global rules per [Constraint: Bounded Mutation Budget]
# and the manager's data-model documentation. The set is the canonical phrasing
# from `adc-harness-core-001.md`'s `<adc-harness-core-constraint-01..05>`.
INHERITED_GLOBAL_RULES: tuple[str, ...] = (
    "NO EVENT HOOKS",
    "ALGEBRAIC DATA TYPES",
    "COPRODUCTS ONLY",
    "LINEAR WORKSPACE",
    "PARANOID I/O",
)

KNOWN_TOOLS: frozenset[str] = frozenset(
    {"read_file", "write_file", "edit_hunk", "run_bash", "lookup_block", "grep"}
)

ALLOWED_COMMAND_HEADS: tuple[str, ...] = (
    "pytest",
    "python",
    "python3",
    "bash",
    "sh",
    "node",
    "npm",
    "cargo",
    "go",
    "make",
)

STEP_ID_REGEX = re.compile(r"^[0-9]{2}_[a-z0-9_]+$")


@dataclass(frozen=True, slots=True)
class ValidationOutcome:
    """Result of ``DraftContract.validate``; never raises."""

    valid: bool = False
    errors: tuple[str, ...] = ()


# ADC-IMPLEMENTS: adc-harness-manager-datamodel-01
@dataclass(frozen=True, slots=True)
class DraftContract:
    """In-memory dataclass mirror of ``ADCContract`` plus validation helpers.

    Identical shape to ``ADCContract``; ``to_adc_contract()`` round-trips into
    the core type. Validation produces a ``ValidationOutcome`` rather than
    raising — the bridge tool short-circuits on invalid drafts and synthesizes
    a ``TypeMismatch`` envelope without invoking the Compiler subprocess.
    """

    intent: str = ""
    global_rules: tuple[str, ...] = ()
    sequence: tuple[SequenceStep, ...] = ()

    @classmethod
    def from_yaml_file(cls, path: str | pathlib.Path) -> "DraftContract":
        text = pathlib.Path(path).read_text()
        data = yaml.safe_load(text) or {}
        if not isinstance(data, dict):
            raise ValueError(f"DraftContract: top-level must be a mapping in {path}")
        adc = ADCContract.from_dict(data)
        return cls(
            intent=adc.intent,
            global_rules=adc.global_rules,
            sequence=adc.sequence,
        )

    def to_adc_contract(self) -> ADCContract:
        return ADCContract(
            intent=self.intent,
            global_rules=self.global_rules,
            sequence=self.sequence,
        )

    def validate(self) -> ValidationOutcome:
        errors: list[str] = []

        # Rule 5 — global_rules MUST contain all five inherited constraints.
        for inherited in INHERITED_GLOBAL_RULES:
            if not any(inherited in rule for rule in self.global_rules):
                errors.append(
                    f"missing inherited global rule: {inherited!r} (must appear "
                    f"in DraftContract.global_rules)"
                )

        for idx, step in enumerate(self.sequence):
            label = f"sequence[{idx}] step_id={step.step_id!r}"
            # Rule 1 — complexity must be one of three known strings.
            if step.complexity not in VALID_COMPLEXITIES:
                errors.append(
                    f"{label}: unknown complexity {step.complexity!r}; "
                    f"must be one of {VALID_COMPLEXITIES}"
                )
            # Rule 2 — success_command head token must be allowlisted.
            head_token = (step.success_command or "").strip().split()[:1]
            head = head_token[0] if head_token else ""
            if head not in ALLOWED_COMMAND_HEADS:
                errors.append(
                    f"{label}: success_command head {head!r} not allowlisted; "
                    f"allowed prefixes: {ALLOWED_COMMAND_HEADS}"
                )
            # Rule 3 — step_id matches NN_lower_snake regex.
            if not STEP_ID_REGEX.match(step.step_id):
                errors.append(
                    f"{label}: step_id {step.step_id!r} does not match "
                    f"^[0-9]{{2}}_[a-z0-9_]+$"
                )
            # Rule 4 — low_level_tools is a non-empty tuple drawn from KNOWN_TOOLS.
            if not step.low_level_tools:
                errors.append(f"{label}: low_level_tools must be non-empty")
            else:
                for tool in step.low_level_tools:
                    if tool not in KNOWN_TOOLS:
                        errors.append(
                            f"{label}: tool {tool!r} not in KNOWN_TOOLS={sorted(KNOWN_TOOLS)}"
                        )

        return ValidationOutcome(valid=not errors, errors=tuple(errors))


__all__ = [
    "ALLOWED_COMMAND_HEADS",
    "DraftContract",
    "INHERITED_GLOBAL_RULES",
    "KNOWN_TOOLS",
    "STEP_ID_REGEX",
    "ValidationOutcome",
]
