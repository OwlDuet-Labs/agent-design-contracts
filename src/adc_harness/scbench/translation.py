"""translate_checkpoint_to_contract — SCBench task → ADCContract YAML.

Implements:
- ADC-IMPLEMENTS: adc-harness-scbench-algo-01   (CheckpointToContractTranslation)

Maps one SCBench checkpoint task spec (a single ``str`` per the
``Agent.run(task: str)`` signature) into a 2- or 3-step ``ADCContract``
ready for ``invoke_adc_compiler`` / ``guarded_invoke``.

Step layout (from contract <adc-harness-scbench-algo-01>):

- Step 0 — ``00_baseline_preservation_gate`` (conditional, Phase 9a fix):
  cheap-tier read-only verifier that asserts the workspace's existing tests
  still pass. ``expected_outputs`` enumerates every ``*.py`` path in the
  workspace at translation time so the Phase 8.5.8c pre-turn shortcut
  resolves ``ProofSuccess`` in zero LLM turns when nothing's broken. The
  gate is OMITTED when the workspace contains no ``*.py`` files at
  translation time (the common SCBench checkpoint-1 case): there is
  nothing to preserve, and the LLM would otherwise burn turns exploring
  the empty workspace until thrashing breaker fires.
- Step 1 — ``01_implement_checkpoint`` (always): Sonnet-tier full LLM loop
  carrying the checkpoint task. Description bottom-truncated to 2000 chars.
- Step 2 — ``02_edge_cases`` (conditional): emitted only if the task spec
  contains the ``test_delta:`` token (SCBench convention for extra test
  scaffolding).
"""
from __future__ import annotations

import pathlib

from ..domain import ADCContract, SequenceStep
from ..sandbox import truncate_bottom


# Inherited five global rules from <adc-harness-core-impl-01>, verbatim, plus
# the SCBench-specific rule about workspace persistence.
_INHERITED_GLOBAL_RULES: tuple[str, ...] = (
    "NO EVENT HOOKS: implementations are synchronous; no async, no threads, no callbacks.",
    "ALGEBRAIC DATA TYPES: every domain value is a frozen-slots dataclass; no Optionals.",
    "COPRODUCTS ONLY: every multi-variant return is a Sum dispatched via match/case.",
    "LINEAR WORKSPACE: every write is snapshot/rollback bounded; no out-of-band mutation.",
    "PARANOID I/O: subprocess output is bottom-truncated to 2000 chars at the boundary.",
)

_SCBENCH_GLOBAL_RULE: str = (
    "SCBENCH WORKSPACE: workspace persists across checkpoints; do not run "
    "`git reset` beyond the current checkpoint's start-sha."
)

_BASELINE_STEP_ID: str = "00_baseline_preservation_gate"
_IMPLEMENT_STEP_ID: str = "01_implement_checkpoint"
_EDGE_CASES_STEP_ID: str = "02_edge_cases"

_TEST_DELTA_TOKEN: str = "test_delta:"

_TASK_DESCRIPTION_PREFIX: str = (
    "Extend the existing code per the following checkpoint specification:\n\n"
)
_TASK_TRUNCATION_LIMIT: int = 2000

_SUCCESS_COMMAND_UV_PYTEST: str = "uv run pytest tests/ -q"


def _enumerate_existing_py_files(workspace: pathlib.Path) -> tuple[pathlib.Path, ...]:
    """Return all ``*.py`` paths in ``workspace`` (excluding venv / cache dirs).

    Returns a tuple of ``Path`` objects relative to the workspace root, sorted
    for determinism. If ``workspace`` does not exist, returns an empty tuple.
    """
    if not workspace.exists():
        return ()
    skip_dirs = {"__pycache__", ".git", ".venv", "venv", "node_modules", ".pytest_cache"}
    paths: list[pathlib.Path] = []
    for path in workspace.rglob("*.py"):
        if not path.is_file():
            continue
        if any(part in skip_dirs for part in path.parts):
            continue
        try:
            rel = path.relative_to(workspace)
        except ValueError:
            continue
        paths.append(rel)
    paths.sort()
    return tuple(paths)


def _build_baseline_step(
    existing_py_files: tuple[pathlib.Path, ...],
    checkpoint_index: int,
    last_outcome_note: str,
) -> SequenceStep:
    """Construct the step-0 baseline-preservation gate."""
    description_lines: list[str] = [
        f"Checkpoint {checkpoint_index}: verify the workspace's existing tests "
        f"still pass before any modification.",
    ]
    if last_outcome_note:
        description_lines.append("")
        description_lines.append(last_outcome_note)
    description = "\n".join(description_lines)

    # Bottom-truncate per [Constraint: Bottom-Truncated Boundary I/O].
    truncated_desc, _ = truncate_bottom(description, _TASK_TRUNCATION_LIMIT)

    return SequenceStep(
        step_id=_BASELINE_STEP_ID,
        description=truncated_desc,
        complexity="routine_coding",
        low_level_tools=("read_file", "run_bash"),
        success_command=_SUCCESS_COMMAND_UV_PYTEST,
        expected_outputs=existing_py_files,
    )


def _build_implement_step(task: str) -> SequenceStep:
    """Construct the step-1 main implementation step."""
    raw_description = _TASK_DESCRIPTION_PREFIX + task
    truncated_desc, _ = truncate_bottom(raw_description, _TASK_TRUNCATION_LIMIT)
    return SequenceStep(
        step_id=_IMPLEMENT_STEP_ID,
        description=truncated_desc,
        complexity="complex_logic",
        low_level_tools=("read_file", "write_file", "edit_hunk", "run_bash"),
        success_command=_SUCCESS_COMMAND_UV_PYTEST,
        expected_outputs=(),
        max_turns=0,
    )


def _build_edge_cases_step() -> SequenceStep:
    """Construct the conditional step-2 edge-cases step."""
    return SequenceStep(
        step_id=_EDGE_CASES_STEP_ID,
        description=(
            "Add edge-case tests per the test_delta hints in the checkpoint "
            "specification."
        ),
        complexity="routine_coding",
        low_level_tools=("read_file", "write_file", "run_bash"),
        success_command=_SUCCESS_COMMAND_UV_PYTEST,
        expected_outputs=(),
    )


# ADC-IMPLEMENTS: adc-harness-scbench-algo-01
def translate_checkpoint_to_contract(
    task: str,
    workspace: pathlib.Path,
    checkpoint_index: int,
    *,
    last_outcome_note: str = "",
) -> ADCContract:
    """Translate one SCBench checkpoint task into an ADCContract.

    Args:
        task: The verbatim ``Agent.run(task)`` string from SCBench.
        workspace: The session-owned workspace path. Existing ``*.py`` files
            here are enumerated into the baseline gate's ``expected_outputs``.
        checkpoint_index: 1-based checkpoint counter used in ``intent``.
        last_outcome_note: Optional prose describing the prior checkpoint's
            outcome; appended to the baseline gate's description for context
            hygiene. Empty for the first checkpoint.

    Returns:
        A frozen ``ADCContract`` ready for ``write_yaml`` and
        ``invoke_adc_compiler``.
    """
    workspace = pathlib.Path(workspace)

    existing_py = _enumerate_existing_py_files(workspace)

    # Phase 9a fix #1: skip the baseline gate when the workspace has no
    # Python files yet (the common SCBench checkpoint-1 case). With no files
    # to verify, the gate's pre-turn shortcut still fires ProofSuccess but
    # only after spawning the worker; worse, the LLM was observed exploring
    # the empty workspace via ls/cat for ≥3 turns until the thrashing
    # detector escalated. Skipping the step entirely removes that surface.
    steps: list[SequenceStep] = []
    if existing_py:
        steps.append(_build_baseline_step(existing_py, checkpoint_index, last_outcome_note))
    steps.append(_build_implement_step(task))
    if _TEST_DELTA_TOKEN in task:
        steps.append(_build_edge_cases_step())

    intent_prefix = f"SCBench checkpoint {checkpoint_index}: "
    intent_truncated, _ = truncate_bottom(intent_prefix + task[:200], _TASK_TRUNCATION_LIMIT)

    global_rules = _INHERITED_GLOBAL_RULES + (_SCBENCH_GLOBAL_RULE,)

    return ADCContract(
        intent=intent_truncated,
        global_rules=global_rules,
        sequence=tuple(steps),
    )


def write_contract_yaml(contract: ADCContract, contract_path: pathlib.Path) -> None:
    """Write an ``ADCContract`` to disk in the harness's YAML schema.

    The ``ADCContract`` dataclass has a ``from_yaml`` classmethod but no
    matching ``to_yaml``. We render the schema directly here per
    ``contracts/harness/adc-harness-core-001.md``.
    """
    import yaml

    contract_path = pathlib.Path(contract_path)
    contract_path.parent.mkdir(parents=True, exist_ok=True)

    sequence_payload: list[dict] = []
    for step in contract.sequence:
        sequence_payload.append(
            {
                "step_id": step.step_id,
                "description": step.description,
                "complexity": step.complexity,
                "low_level_tools": list(step.low_level_tools),
                "success_command": step.success_command,
                "expected_outputs": [str(p) for p in step.expected_outputs],
                "max_tokens": step.max_tokens,
                "max_turns": step.max_turns,
            }
        )

    payload = {
        "intent": contract.intent,
        "global_rules": list(contract.global_rules),
        "sequence": sequence_payload,
    }
    contract_path.write_text(yaml.safe_dump(payload, sort_keys=False))


__all__ = [
    "translate_checkpoint_to_contract",
    "write_contract_yaml",
]
