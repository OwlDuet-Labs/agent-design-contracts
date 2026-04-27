"""Algebraic data types for the ADC Typed Harness.

Implements:
- ADC-IMPLEMENTS: adc-harness-core-datamodel-01  (ADCContract)
- ADC-IMPLEMENTS: adc-harness-core-datamodel-02  (SequenceStep)
- ADC-IMPLEMENTS: adc-harness-core-datamodel-03  (ProofSuccess)
- ADC-IMPLEMENTS: adc-harness-core-datamodel-04  (TypeMismatch)
- ADC-IMPLEMENTS: adc-harness-core-datamodel-05  (Escalation)
- ADC-IMPLEMENTS: adc-harness-core-datamodel-06  (ComputationResult)

All Sum-type members are ``frozen=True, slots=True`` per
``[Constraint: Algebraic Data Types] <adc-harness-core-constraint-02>``. Defaults
eliminate ``Optional`` per the functional-design notes in contract 001.
"""
from __future__ import annotations

import pathlib
from dataclasses import dataclass, field
from typing import Any, Union


# ADC-IMPLEMENTS: adc-harness-core-datamodel-02
@dataclass(frozen=True, slots=True)
class SequenceStep:
    """A single ordered step in an ``ADCContract.sequence``.

    Fields mirror ``[DataModel: SequenceStep] <adc-harness-core-datamodel-02>``.

    ``expected_outputs`` (Phase 8.4) is a tuple of repo-relative paths the step
    MUST create or modify. Empty tuple = no presence check (backwards
    compatible). When non-empty, ``CumulativeVerifier.verify`` runs a
    file-presence pre-check (each path must exist and its ``mtime`` must be
    strictly greater than ``step_started_at``) before invoking
    ``success_command``. This closes the Phase 8.3 loophole where a broad
    ``success_command`` (e.g., ``pytest tests/ -q``) trivially passed on
    artifacts created by earlier steps without the current step doing any
    work.

    ``max_tokens`` (Phase 8.5.1) is an optional per-step override of the LLM
    client's default ``max_tokens`` ceiling. ``0`` (the default) means "use
    the client default". A positive value is forwarded to the client's
    ``generate(..., max_tokens=...)`` call for THIS step only, then reverts.
    Use this for steps known to need long single-turn outputs (multi-file
    code generation) without raising the global ceiling and paying for
    saturated calls on every step.

    ``max_turns`` (Phase 8.5.4) is an optional per-step override of the
    ``MorphismEvaluator.max_turns`` ceiling. ``0`` (the default) means "use
    the worker default" (which itself defaults to ``MAX_TURNS = 20``). A
    positive value bounds the loop for THIS step only. Mirrors the
    ``max_tokens`` pattern; useful for steps known to need extra iteration
    (e.g. multi-file refactors) or, conversely, tight steps that should
    fail fast.
    """

    step_id: str = ""
    description: str = ""
    complexity: str = ""
    low_level_tools: tuple[str, ...] = ()
    success_command: str = ""
    expected_outputs: tuple[pathlib.Path, ...] = ()
    max_tokens: int = 0
    max_turns: int = 0


# ADC-IMPLEMENTS: adc-harness-core-datamodel-01
@dataclass(frozen=True, slots=True)
class ADCContract:
    """The top-level harness input.

    Mirrors ``[DataModel: ADCContract] <adc-harness-core-datamodel-01>``.
    Tuple-of-strings for ``global_rules`` and tuple-of-steps for ``sequence``
    keep the structure immutable.
    """

    intent: str = ""
    global_rules: tuple[str, ...] = ()
    sequence: tuple[SequenceStep, ...] = ()

    @classmethod
    def from_yaml(cls, path: str | pathlib.Path) -> "ADCContract":
        """Load a harness YAML file and return a frozen ADCContract.

        Mirrors the schema in ``docs/adc-harness.yaml``: top-level keys
        ``intent`` (str), ``global_rules`` (list[str]), ``sequence``
        (list[mapping]). Unknown keys are ignored. Missing keys default
        to the dataclass identity values.
        """
        import yaml  # imported lazily so domain.py has no hard yaml dep at import time

        text = pathlib.Path(path).read_text()
        data = yaml.safe_load(text) or {}
        if not isinstance(data, dict):
            raise ValueError(f"ADCContract.from_yaml: top-level must be a mapping in {path}")
        return cls.from_dict(data)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ADCContract":
        intent = str(data.get("intent", "") or "")
        rules_raw = data.get("global_rules", []) or []
        global_rules = tuple(str(r) for r in rules_raw)
        sequence_raw = data.get("sequence", []) or []
        steps: list[SequenceStep] = []
        for item in sequence_raw:
            if not isinstance(item, dict):
                continue
            tools_raw = item.get("low_level_tools", []) or []
            outputs_raw = item.get("expected_outputs", []) or []
            # Phase 8.5.1: optional per-step max_tokens override. ``0`` (and
            # the absent-key path) means "use the client default".
            max_tokens_raw = item.get("max_tokens", 0) or 0
            try:
                max_tokens = int(max_tokens_raw)
            except (TypeError, ValueError):
                max_tokens = 0
            if max_tokens < 0:
                max_tokens = 0
            # Phase 8.5.4: optional per-step max_turns override. ``0`` (and
            # the absent-key path) means "use the worker default".
            max_turns_raw = item.get("max_turns", 0) or 0
            try:
                max_turns = int(max_turns_raw)
            except (TypeError, ValueError):
                max_turns = 0
            if max_turns < 0:
                max_turns = 0
            steps.append(
                SequenceStep(
                    step_id=str(item.get("step_id", "") or ""),
                    description=str(item.get("description", "") or ""),
                    complexity=str(item.get("complexity", "") or ""),
                    low_level_tools=tuple(str(t) for t in tools_raw),
                    success_command=str(item.get("success_command", "") or ""),
                    expected_outputs=tuple(pathlib.Path(str(p)) for p in outputs_raw),
                    max_tokens=max_tokens,
                    max_turns=max_turns,
                )
            )
        return cls(intent=intent, global_rules=global_rules, sequence=tuple(steps))


# ADC-IMPLEMENTS: adc-harness-core-datamodel-03
@dataclass(frozen=True, slots=True)
class ProofSuccess:
    """Coproduct variant emitted on a passing morphism evaluation."""

    git_sha: str = ""
    step_id: str = ""
    summary: str = ""


# ADC-IMPLEMENTS: adc-harness-core-datamodel-04
@dataclass(frozen=True, slots=True)
class TypeMismatch:
    """Coproduct variant emitted when a step's invariants fail."""

    step_id: str = ""
    trace: str = ""
    failed_command: str = ""
    turn_count: int = 0


# ADC-IMPLEMENTS: adc-harness-core-datamodel-05
@dataclass(frozen=True, slots=True)
class Escalation:
    """Coproduct variant emitted on explicit yield or thrashing detection."""

    step_id: str = ""
    reason: str = ""
    accumulated_trace: str = ""


# ADC-IMPLEMENTS: adc-harness-core-datamodel-06
ComputationResult = Union[ProofSuccess, TypeMismatch, Escalation]
"""The Coproduct (Sum type) bounding every evaluation result.

Consumers MUST dispatch via ``match/case`` covering all three variants per
``[Constraint: Coproducts Only] <adc-harness-core-constraint-03>``. A
``case _:`` fallthrough that does not raise is forbidden and is statically
checked by ``[Tool: MatchExhaustivenessChecker] <adc-harness-runtime-tool-03>``.
"""


COMPUTATION_RESULT_VARIANTS: tuple[str, ...] = (
    "ProofSuccess",
    "TypeMismatch",
    "Escalation",
)
"""Stable variant-name tuple for static exhaustiveness checks."""


__all__ = [
    "ADCContract",
    "SequenceStep",
    "ProofSuccess",
    "TypeMismatch",
    "Escalation",
    "ComputationResult",
    "COMPUTATION_RESULT_VARIANTS",
]
