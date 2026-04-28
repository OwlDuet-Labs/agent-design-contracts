"""Refactor-mode helpers for HarnessManager.

Implements:
- ADC-IMPLEMENTS: adc-harness-manager-algo-04 (RefactorMode)
- ADC-IMPLEMENTS: adc-harness-manager-agent-01 (HarnessManager — refactor mode)

Phase 8.5.7: ``refactor`` is the fourth HarnessManager mode. It coordinates
refactoring across one or more existing modules via the refactorer role
(``roles/refactorer.md``), using a TEMPORARY contract that lives in
``contracts/refactoring/`` for the duration of the refactor and is removed
on success.

The temporary-contract pattern (specified in ``roles/refactorer.md``) lets
the refactorer:
1. Reference existing component contracts via ``target_modules`` without
   modifying them prematurely.
2. Run the harness Compiler against a coordination contract that owns a
   sequence of small refactor steps.
3. Update the existing component contracts (NOT the temp coordination
   contract) as the refactor lands.
4. Delete the temp contract on success — it's coordination scaffolding,
   not a permanent design artifact.

This module owns:
- ``RefactorRequest`` — the payload the dispatcher hands off.
- ``temp_contract_path_for`` — deterministic naming for the coordination
  contract, used by tests + the role prompt.
- ``finalize_refactor`` — pure decision: given the bridge outcome, was the
  refactor a success that should trigger temp-contract deletion?
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..domain import ProofSuccess
from .bridge import ManagerComputationResult


@dataclass(frozen=True, slots=True)
class RefactorRequest:
    """The payload a refactor-mode handoff carries."""

    target_modules: tuple[str, ...] = ()
    refactor_prompt: str = ""
    rationale: str = ""

    @classmethod
    def from_instructions(cls, instructions: dict) -> "RefactorRequest":
        """Build a ``RefactorRequest`` from the handoff instructions dict."""
        modules_raw = instructions.get("target_modules") or []
        if not isinstance(modules_raw, (list, tuple)):
            modules_raw = []
        return cls(
            target_modules=tuple(str(m) for m in modules_raw if m),
            refactor_prompt=str(instructions.get("prompt", "")),
            rationale=str(instructions.get("rationale", "")),
        )

    def is_valid(self) -> bool:
        """A refactor request without target modules is mis-routed."""
        return bool(self.target_modules) and bool(self.refactor_prompt)


# Canonical directory for temporary coordination contracts. The role spec
# requires placement at ``contracts/refactoring/`` so refactor contracts
# never live alongside permanent component contracts.
TEMP_CONTRACT_DIRECTORY: str = "contracts/refactoring"

# Stable naming convention for temp coordination contracts. The role spec
# uses ``refactor-{feature}-adc-{num}.md``; this helper produces that shape.
TEMP_CONTRACT_FILENAME_TEMPLATE: str = "refactor-{slug}-adc-{seq:03d}.md"


def temp_contract_path_for(
    workspace_root: Path,
    slug: str,
    sequence: int = 1,
) -> Path:
    """Return the absolute path where the coordination contract should live.

    ``slug`` is a kebab-case short label (e.g., "auth-cleanup") used in the
    filename. ``sequence`` is the per-workspace counter — multiple concurrent
    refactors get distinct sequence numbers so their temp contracts don't
    collide.

    The path is deterministic so tests can reason about it without invoking
    the conversational refactorer.
    """
    safe_slug = slug.lower().strip().replace("_", "-").replace(" ", "-") or "unnamed"
    filename = TEMP_CONTRACT_FILENAME_TEMPLATE.format(
        slug=safe_slug, seq=sequence
    )
    return workspace_root / TEMP_CONTRACT_DIRECTORY / filename


def finalize_refactor(result: ManagerComputationResult) -> bool:
    """Return True iff the refactor result allows temp-contract deletion.

    The role spec is strict: the temp coordination contract MUST be deleted
    only after the auditor confirms COMPLETE. From the harness's perspective,
    a ``ProofSuccess`` from the bridge IS the auditor's "complete" signal —
    the Compiler walked every step in the temp contract's sequence and every
    step proved.

    Any other variant (``TypeMismatch``, ``Escalation``, ``CompilerPanic``)
    means the refactor is NOT complete and the temp contract MUST be
    preserved for the next iteration / human review.
    """
    return isinstance(result, ProofSuccess)


def is_refactor_mode(mode: str) -> bool:
    """Predicate used by the loop to gate refactor-specific behavior."""
    return mode == "refactor"


__all__ = [
    "RefactorRequest",
    "TEMP_CONTRACT_DIRECTORY",
    "TEMP_CONTRACT_FILENAME_TEMPLATE",
    "finalize_refactor",
    "is_refactor_mode",
    "temp_contract_path_for",
]
