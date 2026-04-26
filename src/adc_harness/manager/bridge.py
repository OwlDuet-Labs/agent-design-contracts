"""Bridge tool that wraps the Compiler subprocess invocation.

Implements:
- ADC-IMPLEMENTS: adc-harness-manager-tool-01      (invoke_adc_compiler)
- ADC-IMPLEMENTS: adc-harness-manager-datamodel-02 (CompilerPanic)

The bridge maps the Compiler's exit code to one of four manager-side variants:
``ProofSuccess`` (0), ``TypeMismatch`` (130), ``Escalation`` (140), and
``CompilerPanic`` (anything else). The first three are the canonical core
Coproduct; ``CompilerPanic`` is a defensive fourth state for "the compiler
itself crashed". Per ``[Constraint: Coproducts Only at the Bridge]`` the
manager dispatches via ``match/case`` over all four variants.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass
from typing import Union

from ..domain import Escalation, ProofSuccess, TypeMismatch
from ..sandbox import truncate_bottom
from .contract_schema import DraftContract


# Default wall-clock timeout for the Compiler subprocess.
COMPILER_WALL_CLOCK_TIMEOUT_S: int = 3600
COMPILER_TIMEOUT_ENV: str = "ADC_HARNESS_COMPILER_TIMEOUT"
KILL_GRACE_S: int = 5
STDERR_TRUNCATE_LIMIT: int = 2000


# ADC-IMPLEMENTS: adc-harness-manager-datamodel-02
@dataclass(frozen=True, slots=True)
class CompilerPanic:
    """Defensive variant emitted when the Compiler exits non-canonically."""

    exit_code: int = 0
    stderr_tail: str = ""
    contract_path: str = ""
    invocation_command: tuple[str, ...] = ()


# Manager-tier Sum: the canonical core Coproduct plus CompilerPanic.
ManagerComputationResult = Union[ProofSuccess, TypeMismatch, Escalation, CompilerPanic]


def _resolve_timeout() -> int:
    raw = os.environ.get(COMPILER_TIMEOUT_ENV)
    if raw is None:
        return COMPILER_WALL_CLOCK_TIMEOUT_S
    try:
        value = int(raw)
        if value <= 0:
            return COMPILER_WALL_CLOCK_TIMEOUT_S
        return value
    except ValueError:
        return COMPILER_WALL_CLOCK_TIMEOUT_S


def _build_argv(contract_path: str, python_executable: str | None = None) -> list[str]:
    py = python_executable or sys.executable
    return [py, "-m", "adc_harness.runtime", "--contract", contract_path]


def _synth_typemismatch_for_validation(
    contract_path: str, errors: tuple[str, ...]
) -> TypeMismatch:
    trace = "DraftContract.validate failed:\n" + "\n".join(f"- {e}" for e in errors)
    return TypeMismatch(
        step_id="<contract validation>",
        trace=trace,
        failed_command="<contract validation>",
        turn_count=0,
    )


def _decode_envelope(stdout_text: str) -> dict:
    """Parse the runtime's stdout JSON envelope. Returns {} on parse failure."""
    text = stdout_text.strip()
    if not text:
        return {}
    # The runtime emits one JSON line; if there is more than one line, take
    # the last non-empty one (the bridge already bottom-truncated stdout).
    last = text.splitlines()[-1].strip()
    try:
        result = json.loads(last)
        if isinstance(result, dict):
            return result
    except json.JSONDecodeError:
        return {}
    return {}


def _result_from_envelope(envelope: dict, exit_code: int) -> ManagerComputationResult:
    """Map an exit code + envelope to the manager-side Sum variant."""
    if exit_code == 0:
        results = envelope.get("results") or []
        first = results[0] if results else {}
        verified = tuple(
            r.get("step_id", "") for r in results if isinstance(r, dict)
        )
        return ProofSuccess(
            git_sha=envelope.get("final_sha", ""),
            step_id=first.get("step_id", "") if isinstance(first, dict) else "",
            summary="; ".join(verified),
        )
    if exit_code == 130:
        # Find the failing TypeMismatch result in the envelope; fallback to
        # synthesizing one from the available fields.
        for r in envelope.get("results") or []:
            if isinstance(r, dict) and r.get("variant") == "TypeMismatch":
                return TypeMismatch(
                    step_id=r.get("step_id", ""),
                    trace=r.get("trace", ""),
                    failed_command=r.get("failed_command", ""),
                    turn_count=int(r.get("turn_count", 0) or 0),
                )
        return TypeMismatch(step_id="<unknown>", trace="(no envelope detail)")
    if exit_code == 140:
        for r in envelope.get("results") or []:
            if isinstance(r, dict) and r.get("variant") == "Escalation":
                return Escalation(
                    step_id=r.get("step_id", ""),
                    reason=r.get("reason", ""),
                    accumulated_trace=r.get("accumulated_trace", ""),
                )
        return Escalation(step_id="<unknown>", reason="<unknown>", accumulated_trace="")
    raise ValueError(f"_result_from_envelope: non-canonical exit code {exit_code}")


def _serialize_for_llm(result: ManagerComputationResult, contract_path: str) -> str:
    """Render the variant as the JSON shape an LLM tool result expects."""
    match result:
        case ProofSuccess(git_sha=sha, step_id=sid, summary=summary):
            return json.dumps(
                {
                    "variant": "ProofSuccess",
                    "final_git_sha": sha,
                    "verified_invariants": summary.split("; ") if summary else [],
                    "step_count": len(summary.split("; ")) if summary else 0,
                    "summary": "Contract evaluated end-to-end.",
                }
            )
        case TypeMismatch(step_id=sid, trace=trace, failed_command=cmd, turn_count=tc):
            return json.dumps(
                {
                    "variant": "TypeMismatch",
                    "failed_step_id": sid,
                    "failed_command": cmd,
                    "turn_count": tc,
                    "compiler_trace": trace,
                    "rolled_back_to_sha": "",
                }
            )
        case Escalation(step_id=sid, reason=reason, accumulated_trace=trace):
            return json.dumps(
                {
                    "variant": "Escalation",
                    "failed_step_id": sid,
                    "reason": reason,
                    "worker_reasoning": trace,
                    "suggested_remediation": "",
                    "accumulated_trace": trace,
                }
            )
        case CompilerPanic(exit_code=code, stderr_tail=tail, contract_path=cp, invocation_command=argv):
            return json.dumps(
                {
                    "variant": "CompilerPanic",
                    "exit_code": code,
                    "stderr_tail": tail,
                    "contract_path": cp,
                    "invocation_command": list(argv),
                }
            )


def invoke_adc_compiler_typed(
    contract_path: str,
    *,
    python_executable: str | None = None,
    timeout_s: int | None = None,
) -> ManagerComputationResult:
    """Invoke the Compiler subprocess and return the typed manager-side variant.

    This is the Python-internal counterpart of the LLM-facing
    ``invoke_adc_compiler``; it returns the actual dataclass rather than its
    JSON serialization. The LLM-facing tool calls this and then serializes.
    """
    # Step 1: validate the draft up front; short-circuit on failure.
    try:
        draft = DraftContract.from_yaml_file(contract_path)
    except Exception as exc:  # noqa: BLE001 — defensive; surface as TypeMismatch
        return _synth_typemismatch_for_validation(
            contract_path,
            (f"could not load draft from {contract_path}: {exc}",),
        )
    outcome = draft.validate()
    if not outcome.valid:
        return _synth_typemismatch_for_validation(contract_path, outcome.errors)

    # Step 2: build argv and invoke the Compiler subprocess.
    argv = _build_argv(contract_path, python_executable)
    timeout = timeout_s if timeout_s is not None else _resolve_timeout()
    try:
        completed = subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        truncated_stderr, _ = truncate_bottom(
            f"<bridge-level wall clock timeout after {timeout}s>\n{exc.stderr or ''}",
            STDERR_TRUNCATE_LIMIT,
        )
        return CompilerPanic(
            exit_code=-1,
            stderr_tail=truncated_stderr,
            contract_path=contract_path,
            invocation_command=tuple(argv),
        )
    except FileNotFoundError as exc:
        return CompilerPanic(
            exit_code=-2,
            stderr_tail=f"compiler executable not found: {exc}",
            contract_path=contract_path,
            invocation_command=tuple(argv),
        )

    exit_code = completed.returncode
    stderr_tail, _ = truncate_bottom(completed.stderr or "", STDERR_TRUNCATE_LIMIT)
    if exit_code in (0, 130, 140):
        envelope = _decode_envelope(completed.stdout)
        result = _result_from_envelope(envelope, exit_code)
        return result
    return CompilerPanic(
        exit_code=exit_code,
        stderr_tail=stderr_tail,
        contract_path=contract_path,
        invocation_command=tuple(argv),
    )


# ADC-IMPLEMENTS: adc-harness-manager-tool-01
def invoke_adc_compiler(
    contract_path: str,
    *,
    python_executable: str | None = None,
    timeout_s: int | None = None,
) -> str:
    """LLM-facing bridge tool: returns a JSON string for the tool result.

    See ``[Tool: invoke_adc_compiler] <adc-harness-manager-tool-01>`` for the
    JSON return shapes per variant.
    """
    typed = invoke_adc_compiler_typed(
        contract_path,
        python_executable=python_executable,
        timeout_s=timeout_s,
    )
    return _serialize_for_llm(typed, contract_path)


__all__ = [
    "COMPILER_TIMEOUT_ENV",
    "COMPILER_WALL_CLOCK_TIMEOUT_S",
    "CompilerPanic",
    "ManagerComputationResult",
    "invoke_adc_compiler",
    "invoke_adc_compiler_typed",
]
