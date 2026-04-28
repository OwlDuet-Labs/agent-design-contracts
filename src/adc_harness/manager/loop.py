"""Reference Python implementation of the HarnessManager cognitive loop.

The conversational Actor lives in ``roles/harness_manager.md``; this module
provides a deterministic counterpart so the four-arm match dispatch over
``ManagerComputationResult = ProofSuccess | TypeMismatch | Escalation |
CompilerPanic`` can be unit-tested. The loop honors:

- ADC-IMPLEMENTS: adc-harness-manager-agent-01     (HarnessManager dispatch)
- ADC-IMPLEMENTS: adc-harness-manager-constraint-01 (Actor Does Not Code — never edits src/)
- ADC-IMPLEMENTS: adc-harness-manager-constraint-02 (Synchronous Manager — blocking calls)
- ADC-IMPLEMENTS: adc-harness-manager-constraint-03 (Coproducts Only at the Bridge)
- ADC-IMPLEMENTS: adc-harness-manager-constraint-04 (Bounded Mutation Budget — MAX_MUTATIONS)

Phase 8.5.7: expanded mode dispatch from {routine, novel} to
{routine, novel, refine, refactor}. Mode semantics:

- ``routine``  — execute existing contract verbatim; TypeMismatch is
  terminal (forwarded to user); no mutation budget consumption.
- ``novel``    — full mutation cycle (decompose / tighten / clarify /
  prepend) up to MAX_MUTATIONS=3; then escalate.
- ``refine``   — like routine: the refiner role produces a refined
  contract BEFORE this loop runs; the loop just compiles. TypeMismatch
  forwards to user (the refiner gets to revise on the next handoff cycle).
- ``refactor`` — like novel: the temp coordination contract may need
  mutations during compilation; on success the caller deletes the temp
  contract (see ``manager/refactor.py::finalize_refactor``).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from ..domain import Escalation, ProofSuccess, TypeMismatch
from .bridge import CompilerPanic, ManagerComputationResult
from .contract_schema import DraftContract
from .mutator import MAX_MUTATIONS, ContractMutator, Mutation
from .triage import triage_escalation


# A bridge implementation maps a contract path to a typed manager result.
BridgeFn = Callable[[str], ManagerComputationResult]
# A writer takes (path, draft) and persists the draft to disk.
ContractWriter = Callable[[str, DraftContract], None]


@dataclass(frozen=True, slots=True)
class ManagerOutcome:
    """Final outcome returned by ``run_manager_loop``."""

    status: str = ""  # "proof_success" | "halted_on_mismatch" | "escalated_to_human" | "panic"
    final_result: ManagerComputationResult | None = None
    mutation_history: tuple[Mutation, ...] = ()
    invocations: int = 0
    final_contract: DraftContract | None = None


@dataclass
class _LoopState:
    contract: DraftContract
    contract_path: str
    history: list[Mutation] = field(default_factory=list)
    invocations: int = 0


def run_manager_loop(
    initial_contract: DraftContract,
    contract_path: str,
    bridge: BridgeFn,
    *,
    write_contract: ContractWriter | None = None,
    mutator: ContractMutator | None = None,
    mode: str = "novel",
) -> ManagerOutcome:
    """Run the manager's three-phase cognitive loop until a terminal state.

    Phase 1 (elicitation) and Phase 2 (drafting) are the role prompt's
    responsibility — by the time this function is called, the draft already
    exists on disk and is loaded into ``initial_contract``. The function
    drives Phase 3 (compilation + Coproduct dispatch) to its terminal state.

    ``mode`` is one of ``"routine"`` or ``"novel"``; mode gating is delegated
    to ``ContractMutator.apply``.
    """
    state = _LoopState(contract=initial_contract, contract_path=contract_path)
    mutator = mutator or ContractMutator()

    while True:
        state.invocations += 1
        result = bridge(state.contract_path)
        match result:
            case ProofSuccess():
                return ManagerOutcome(
                    status="proof_success",
                    final_result=result,
                    mutation_history=tuple(state.history),
                    invocations=state.invocations,
                    final_contract=state.contract,
                )
            case TypeMismatch():
                # Phase 8.5.7: only ``novel`` and ``refactor`` modes mutate.
                # ``routine`` and ``refine`` forward TypeMismatch to the user
                # so the upstream agent (refiner / contract author) can revise.
                # The mutator's mode-gate handles ``routine``; ``refine`` is
                # gated here because the refiner has already done its work and
                # internal mutation would re-litigate the refiner's output.
                if mode not in {"novel", "refactor"}:
                    return ManagerOutcome(
                        status="halted_on_mismatch",
                        final_result=result,
                        mutation_history=tuple(state.history),
                        invocations=state.invocations,
                        final_contract=state.contract,
                    )
                mutation_outcome = mutator.apply(
                    state.contract,
                    result,
                    tuple(state.history),
                    mode=mode,
                )
                if mutation_outcome.mutation.rule_applied == "escalate_to_human":
                    return ManagerOutcome(
                        status="escalated_to_human",
                        final_result=result,
                        mutation_history=tuple(state.history),
                        invocations=state.invocations,
                        final_contract=state.contract,
                    )
                state.history.append(mutation_outcome.mutation)
                state.contract = mutation_outcome.mutated
                if write_contract is not None:
                    write_contract(state.contract_path, state.contract)
                # Loop back for another bridge invocation.
                continue
            case Escalation():
                triage = triage_escalation(result)
                if triage.next_action == "surface_to_human":
                    return ManagerOutcome(
                        status="escalated_to_human",
                        final_result=result,
                        mutation_history=tuple(state.history),
                        invocations=state.invocations,
                        final_contract=state.contract,
                    )
                # mutate_contract path: budget gating before applying.
                if len(state.history) >= MAX_MUTATIONS:
                    return ManagerOutcome(
                        status="escalated_to_human",
                        final_result=result,
                        mutation_history=tuple(state.history),
                        invocations=state.invocations,
                        final_contract=state.contract,
                    )
                # For escalation-driven mutation we synthesize a TypeMismatch
                # surrogate and delegate to the same mutator. The category
                # already implies "mutate"; we record it as the rule applied.
                surrogate = TypeMismatch(
                    step_id=result.step_id,
                    trace=result.accumulated_trace,
                    failed_command="<escalation-driven>",
                    turn_count=0,
                )
                mutation_outcome = mutator.apply(
                    state.contract,
                    surrogate,
                    tuple(state.history),
                    mode=mode,
                )
                if mutation_outcome.mutation.rule_applied == "escalate_to_human":
                    return ManagerOutcome(
                        status="escalated_to_human",
                        final_result=result,
                        mutation_history=tuple(state.history),
                        invocations=state.invocations,
                        final_contract=state.contract,
                    )
                # Tag the mutation with the triage category for traceability.
                tagged = Mutation(
                    rule_applied=mutation_outcome.mutation.rule_applied,
                    step_id_before=mutation_outcome.mutation.step_id_before,
                    step_ids_after=mutation_outcome.mutation.step_ids_after,
                    rationale=f"[triage:{triage.category}] "
                    + mutation_outcome.mutation.rationale,
                )
                state.history.append(tagged)
                state.contract = mutation_outcome.mutated
                if write_contract is not None:
                    write_contract(state.contract_path, state.contract)
                continue
            case CompilerPanic():
                # Defensive fourth state — surface immediately, no retry.
                return ManagerOutcome(
                    status="panic",
                    final_result=result,
                    mutation_history=tuple(state.history),
                    invocations=state.invocations,
                    final_contract=state.contract,
                )


__all__ = ["ManagerOutcome", "run_manager_loop"]
