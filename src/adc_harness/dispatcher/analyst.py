"""Analyst registration and read-only tool envelope.

Implements:
- ADC-IMPLEMENTS: adc-harness-dispatcher-agent-02 (Analyst)
- ADC-IMPLEMENTS: adc-harness-dispatcher-cons-03  (Read-Only Analyst)

The Analyst is the read-only query handler the dispatcher hands ``Query``
intents to. Its toolset is locked at registration time — runtime adapters
MUST refuse to attach mutation-capable tools afterwards. This module is
the runtime-agnostic enforcement seam: adapters call ``register_analyst``
to obtain a frozen ``AnalystSession`` whose tool list cannot be expanded.
"""
from __future__ import annotations

import pathlib
import subprocess
from dataclasses import dataclass, field
from typing import Iterable

from ..sandbox import SandboxResult, SandboxedEnvironment
from .bash_validator import ValidationOutcome, validate_readonly_bash


# The complete read-only toolset. Frozen tuple so accidental mutation raises.
ANALYST_READONLY_TOOLSET: tuple[str, ...] = (
    "read_file",
    "read_dir",
    "search_codebase",
    "run_bash_readonly",
)


# Mutation-capable tool names the registration MUST refuse.
MUTATION_TOOLS: frozenset[str] = frozenset({
    "write_file",
    "edit_hunk",
    "edit_file",
    "run_bash",
    "git_commit",
    "git_reset",
    "git_checkout",
    "invoke_adc_compiler",
    "handoff_to_agent",  # the analyst never hands off — it terminates with a user message
})


class AnalystToolRegistrationError(RuntimeError):
    """Raised when an adapter attempts to attach a non-allowlisted tool."""


class ReadOnlyBashRejection(RuntimeError):
    """Raised when ``run_bash_readonly`` receives a command failing validation."""


@dataclass(frozen=True, slots=True)
class AnalystSession:
    """Immutable handle to a registered Analyst session.

    The ``tools`` tuple is locked at construction. Attempts to expand it
    via ``register_tool`` raise ``AnalystToolRegistrationError``.
    """

    tools: tuple[str, ...] = ANALYST_READONLY_TOOLSET
    sandbox: SandboxedEnvironment = field(default_factory=SandboxedEnvironment)

    def register_tool(self, name: str) -> None:
        raise AnalystToolRegistrationError(
            f"Analyst tool envelope is locked at registration; "
            f"refused to attach {name!r}. Allowed: {self.tools}"
        )


def register_analyst(
    extra_tools: Iterable[str] = (),
    *,
    sandbox: SandboxedEnvironment | None = None,
) -> AnalystSession:
    """Construct a frozen ``AnalystSession`` with the read-only toolset.

    ``extra_tools`` is provided so adapters can pass-through their attempt
    to add tools — the function explicitly rejects any such attempt that
    is not already in the read-only allowlist. This is how
    ``[Constraint: Read-Only Analyst]`` survives the runtime boundary:
    even if a misconfigured adapter tries to inject a mutation tool, the
    registration call refuses.
    """
    rejected: list[str] = []
    extra_list = tuple(extra_tools)
    for name in extra_list:
        if name not in ANALYST_READONLY_TOOLSET:
            rejected.append(name)
    if rejected:
        raise AnalystToolRegistrationError(
            f"register_analyst: refused to attach mutation/unknown tools "
            f"{rejected}. Allowed: {ANALYST_READONLY_TOOLSET}"
        )
    return AnalystSession(
        tools=ANALYST_READONLY_TOOLSET,
        sandbox=sandbox or SandboxedEnvironment(),
    )


# --------------------------------------------------------------------------
# Read-only tool implementations.
# --------------------------------------------------------------------------


def read_file(path: str) -> str:
    """Read ``path`` from disk and return its text content. Read-only."""
    return pathlib.Path(path).read_text()


def read_dir(path: str) -> tuple[str, ...]:
    """List ``path``'s direct children. Read-only."""
    return tuple(sorted(p.name for p in pathlib.Path(path).iterdir()))


def search_codebase(
    query: str, path: str = ".", *, sandbox: SandboxedEnvironment | None = None
) -> tuple[str, ...]:
    """Search for ``query`` under ``path`` using ripgrep, via the sandbox.

    Returns a tuple of result lines. Falls back to a plain Python walk
    only if ``rg`` is not present on PATH (test environment defensiveness).
    """
    sb = sandbox or SandboxedEnvironment()
    result: SandboxResult = sb.run(["rg", "--no-heading", "-n", query, path], cwd=".")
    if result.exit_code == 127:
        # ripgrep not installed — degrade to grep -RIn
        result = sb.run(["grep", "-RIn", query, path], cwd=".")
    text = result.output
    return tuple(line for line in text.splitlines() if line)


# ADC-IMPLEMENTS: adc-harness-dispatcher-agent-02
def run_bash_readonly(
    cmd: str,
    *,
    sandbox: SandboxedEnvironment | None = None,
    cwd: str = ".",
) -> SandboxResult:
    """Run ``cmd`` only after the read-only validator passes it.

    Raises ``ReadOnlyBashRejection`` on any composition rule violation.
    Otherwise dispatches the command through the sandbox just like any
    other subprocess invocation in the harness.
    """
    outcome: ValidationOutcome = validate_readonly_bash(cmd, cwd=cwd)
    if not outcome.valid:
        raise ReadOnlyBashRejection(
            f"run_bash_readonly: rejected {cmd!r}: {outcome.error}"
        )
    sb = sandbox or SandboxedEnvironment()
    # Dispatch through ``/bin/sh -c`` because the validator confirmed pipelines
    # and globs are well-formed and read-only. The validator already rejected
    # every dangerous primitive.
    return sb.run(["/bin/sh", "-c", cmd], cwd=cwd)


__all__ = [
    "ANALYST_READONLY_TOOLSET",
    "AnalystSession",
    "AnalystToolRegistrationError",
    "MUTATION_TOOLS",
    "ReadOnlyBashRejection",
    "read_dir",
    "read_file",
    "register_analyst",
    "run_bash_readonly",
    "search_codebase",
]
