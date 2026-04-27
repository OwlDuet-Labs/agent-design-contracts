"""Top-level harness orchestrator.

Implements:
- ADC-IMPLEMENTS: adc-harness-runtime-agent-02     (HarnessRuntime)
- ADC-IMPLEMENTS: adc-harness-runtime-datamodel-02 (RuntimeReport)
- ADC-IMPLEMENTS: adc-harness-runtime-tool-02      (Runtime CLI Entry / cli_main)
- ADC-IMPLEMENTS: adc-harness-tracing-algo-02      (RuntimeInstrumentation)

Walks the ``ADCContract.sequence`` as a synchronous DAG. For each block:
snapshot, evaluate, dispatch the Coproduct via ``match/case``. Honors
``[Constraint: Linear Workspace]`` by rolling back on every non-success.

Tracing is additive: ``HarnessRuntime`` accepts an optional ``tracer``
constructor argument (defaulting to ``NullTracer``) and emits a
``RollbackPerformed`` event after each successful rollback. Existing
constructions without ``tracer`` continue to work unchanged.
"""
from __future__ import annotations

import argparse
import dataclasses
import datetime
import json
import os
import sys
import time
from dataclasses import dataclass

from .domain import (
    ADCContract,
    ComputationResult,
    Escalation,
    ProofSuccess,
    SequenceStep,
    TypeMismatch,
)
from .sandbox import SandboxedEnvironment
from .state import WorkspaceCorruptedError, WorkspaceManager
from .tracing import NullTracer, RollbackPerformed
from .verifier import CumulativeVerifier
from .worker import MorphismEvaluator


EXIT_PROOF_SUCCESS: int = 0
EXIT_TYPE_MISMATCH: int = 130
EXIT_ESCALATION: int = 140


# ADC-IMPLEMENTS: adc-harness-runtime-datamodel-02
@dataclass(frozen=True, slots=True)
class RuntimeReport:
    """Final output of ``HarnessRuntime.run``."""

    status: str = ""
    results: tuple[ComputationResult, ...] = ()
    final_sha: str = ""


# ADC-IMPLEMENTS: adc-harness-runtime-agent-02
# ADC-IMPLEMENTS: adc-harness-tracing-algo-02
class HarnessRuntime:
    """Top-level orchestrator.

    Owns the ``WorkspaceManager`` and ``CumulativeVerifier`` for the duration
    of one contract execution. Never proceeds past a ``TypeMismatch`` without
    first rolling back; never proceeds past an ``Escalation`` at all.

    Optional ``tracer`` (Phase 8) emits ``RollbackPerformed`` events after
    each rollback. Defaults to ``NullTracer`` for backwards-compatibility.
    """

    def __init__(
        self,
        worker: MorphismEvaluator,
        workspace: WorkspaceManager,
        verifier: CumulativeVerifier,
        tracer=None,  # noqa: ANN001 — Tracer | NullTracer
    ) -> None:
        self.worker = worker
        self.workspace = workspace
        self.verifier = verifier
        self.tracer = tracer if tracer is not None else NullTracer()

    def run(self, contract: ADCContract) -> RuntimeReport:
        results: list[ComputationResult] = []
        last_success_sha: str = ""
        for step_index, block in enumerate(contract.sequence):
            # Keep the worker's step_index in sync if the worker exposes it
            # (Phase 8 wiring; older workers may not). Best-effort.
            if hasattr(self.worker, "step_index"):
                self.worker.step_index = step_index
            # Phase 8.4: record a wall-clock timestamp BEFORE the worker
            # begins the block so the verifier's per-step file-presence
            # pre-check has a freshness threshold. ``time.time()`` is used
            # (not ``time.monotonic()``) because the threshold is compared
            # against filesystem ``st_mtime`` — also wall-clock — and the two
            # clocks share no origin, so a monotonic timestamp would be a
            # category error. Best-effort: workers without the field simply
            # ignore it.
            step_started_at = time.time()
            if hasattr(self.worker, "step_started_at"):
                self.worker.step_started_at = step_started_at
            snapshot_sha = self.workspace.snapshot()
            result = self.worker.evaluate_morphism(block, contract)
            match result:
                case ProofSuccess(git_sha=sha, step_id=_sid):
                    results.append(result)
                    last_success_sha = sha
                case TypeMismatch(step_id=sid):
                    pre_rollback_sha = self._best_effort_snapshot()
                    self._rollback_or_propagate(snapshot_sha)
                    self._emit_rollback(sid, pre_rollback_sha, snapshot_sha)
                    results.append(result)
                    return RuntimeReport(
                        status="halted_on_mismatch",
                        results=tuple(results),
                        final_sha=last_success_sha,
                    )
                case Escalation(step_id=sid):
                    pre_rollback_sha = self._best_effort_snapshot()
                    self._rollback_or_propagate(snapshot_sha)
                    self._emit_rollback(sid, pre_rollback_sha, snapshot_sha)
                    results.append(result)
                    return RuntimeReport(
                        status="escalated",
                        results=tuple(results),
                        final_sha=last_success_sha,
                    )
        return RuntimeReport(
            status="complete", results=tuple(results), final_sha=last_success_sha
        )

    def _rollback_or_propagate(self, sha: str) -> None:
        """Best-effort rollback; corrupted workspace propagates as an exception."""
        try:
            self.workspace.rollback(sha)
        except WorkspaceCorruptedError:
            # Do not swallow: the orchestrator's caller (cli_main) catches and
            # exits via the panic path — non-canonical exit code → CompilerPanic.
            raise

    def _best_effort_snapshot(self) -> str:
        """Capture the current HEAD SHA without raising; returns ``""`` on failure.

        Used to populate ``RollbackPerformed.from_sha``. The trace event is
        additive observability — a failure to read the dirty SHA must not
        prevent the rollback or fail the run.
        """
        try:
            return self.workspace.snapshot()
        except Exception:  # noqa: BLE001 — additive observability
            return ""

    def _emit_rollback(self, block_id: str, from_sha: str, to_sha: str) -> None:
        """Emit a RollbackPerformed event; tracer failures degrade silently."""
        self.tracer.emit(
            RollbackPerformed(
                block_id=block_id,
                from_sha=from_sha,
                to_sha=to_sha,
                wallclock_iso=datetime.datetime.now(datetime.timezone.utc).isoformat(),
            )
        )


# ---------------------------------------------------------------------------
# Runtime CLI Entry — adc-harness-runtime-tool-02
# ---------------------------------------------------------------------------


def _serialize_result(result: ComputationResult) -> dict:
    """Map a Coproduct variant to a JSON-friendly dict for the runtime envelope."""
    match result:
        case ProofSuccess(git_sha=sha, step_id=sid, summary=summary):
            return {
                "variant": "ProofSuccess",
                "git_sha": sha,
                "step_id": sid,
                "summary": summary,
            }
        case TypeMismatch(step_id=sid, trace=trace, failed_command=cmd, turn_count=tc):
            return {
                "variant": "TypeMismatch",
                "step_id": sid,
                "failed_command": cmd,
                "trace": trace,
                "turn_count": tc,
            }
        case Escalation(step_id=sid, reason=reason, accumulated_trace=trace):
            return {
                "variant": "Escalation",
                "step_id": sid,
                "reason": reason,
                "accumulated_trace": trace,
            }


def serialize_report(report: RuntimeReport) -> dict:
    """Render a RuntimeReport as the canonical JSON envelope."""
    return {
        "status": report.status,
        "final_sha": report.final_sha,
        "results": [_serialize_result(r) for r in report.results],
    }


def _exit_code_for_status(status: str) -> int:
    if status == "complete":
        return EXIT_PROOF_SUCCESS
    if status == "halted_on_mismatch":
        return EXIT_TYPE_MISMATCH
    if status == "escalated":
        return EXIT_ESCALATION
    # Anything outside the canonical mapping is a panic; the bridge will
    # surface as CompilerPanic. Use 1 as the conventional "generic error".
    return 1


RuntimeFactory = "Callable[[ADCContract, str], HarnessRuntime]"


# ADC-IMPLEMENTS: adc-harness-runtime-tool-02
def cli_main(
    argv: list[str] | None = None,
    runtime_factory=None,
) -> int:
    """Subprocess entry for ``python -m adc_harness.runtime``.

    Stdin is closed by the bridge; this function does not read stdin. Stdout
    receives a single JSON envelope (bottom-truncated to 8KB). Stderr is for
    free-form diagnostics. Exit code is one of ``{0, 130, 140}`` under normal
    operation. Anything else is a CompilerPanic from the manager's perspective.

    The optional ``runtime_factory(contract, repo_root) -> HarnessRuntime``
    seam exists so tests can inject a runtime backed by a fake LLM client. In
    a production-wired build (Phase 8+ ULL or downstream integration), an
    appropriate factory would supply a real router-bound runtime.
    """
    parser = argparse.ArgumentParser(prog="adc_harness.runtime")
    parser.add_argument(
        "--contract", required=True, help="Absolute path to an ADC harness YAML contract"
    )
    args = parser.parse_args(argv)
    try:
        contract = ADCContract.from_yaml(args.contract)
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(f"adc_harness.runtime: failed to load contract: {exc}\n")
        return 1
    if runtime_factory is None:
        sys.stderr.write(
            "adc_harness.runtime: no runtime_factory supplied; this build does "
            "not bundle a default LLM-bound runtime. Inject a factory via the "
            "test seam or wire a downstream router.\n"
        )
        return 1
    try:
        runtime = runtime_factory(contract, os.getcwd())
        report = runtime.run(contract)
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(f"adc_harness.runtime: runtime panic: {exc}\n")
        return 1
    envelope = serialize_report(report)
    payload = json.dumps(envelope, ensure_ascii=False)
    if len(payload) > 8000:
        dropped = len(payload) - 8000
        payload = f"[…truncated {dropped} chars…]\n" + payload[-8000:]
    sys.stdout.write(payload + "\n")
    sys.stdout.flush()
    return _exit_code_for_status(report.status)


def run_with_runtime(runtime: HarnessRuntime, contract: ADCContract) -> RuntimeReport:
    """Test-friendly entry that runs the supplied runtime against the contract."""
    return runtime.run(contract)


__all__ = [
    "EXIT_ESCALATION",
    "EXIT_PROOF_SUCCESS",
    "EXIT_TYPE_MISMATCH",
    "HarnessRuntime",
    "RuntimeReport",
    "cli_main",
    "run_with_runtime",
    "serialize_report",
]


if __name__ == "__main__":  # pragma: no cover
    # Production wiring (Phase 8.2): bind the runtime to AnthropicClient.
    # Tests inject their own runtime_factory via cli_main(runtime_factory=...);
    # the live CLI defaults to the Anthropic-backed factory.
    try:
        from .clients.runtime_wiring import build_default_runtime as _factory
    except ImportError:
        _factory = None
    sys.exit(cli_main(runtime_factory=_factory))
