"""Linear-workspace State Monad over the git working tree.

Implements:
- ADC-IMPLEMENTS: adc-harness-core-tool-03       (WorkspaceManager)
- ADC-IMPLEMENTS: adc-harness-core-algo-01       (Snapshot Semantics)
- ADC-IMPLEMENTS: adc-harness-core-algo-02       (Rollback Semantics)
- ADC-IMPLEMENTS: adc-harness-core-constraint-04 (Linear Workspace)

All git invocations route through ``[Tool: SandboxedEnvironment]`` so they
inherit timeout and stdin-killing protections per ``[Constraint: Paranoid I/O]``.
"""
from __future__ import annotations

from dataclasses import dataclass

from .sandbox import SandboxedEnvironment


class WorkspaceCorruptedError(RuntimeError):
    """Raised when a git operation cannot leave the workspace in a clean state.

    Per the contract this is a fatal harness condition; the orchestrator
    must abort rather than swallow it.
    """


@dataclass(frozen=True, slots=True)
class _GitInvocation:
    """Internal helper bundling argv + the SandboxResult for diagnostics."""

    argv: tuple[str, ...]
    output: str
    exit_code: int


# ADC-IMPLEMENTS: adc-harness-core-tool-03
class WorkspaceManager:
    """State Monad over the git working tree.

    Snapshot/rollback are atomic; ``commit`` advances the linear-type cursor.
    Construction takes the absolute path to the repo root and a
    ``SandboxedEnvironment`` so the I/O envelope is uniform.
    """

    def __init__(self, repo_root: str, sandbox: SandboxedEnvironment | None = None) -> None:
        self.repo_root = repo_root
        self.sandbox = sandbox or SandboxedEnvironment()

    # ADC-IMPLEMENTS: adc-harness-core-algo-01
    def snapshot(self) -> str:
        """Return the current ``HEAD`` SHA."""
        result = self._run(["git", "rev-parse", "HEAD"])
        if result.exit_code != 0:
            raise WorkspaceCorruptedError(
                f"snapshot failed: git rev-parse HEAD exited {result.exit_code}\n{result.output}"
            )
        sha = result.output.strip()
        if not sha:
            raise WorkspaceCorruptedError(
                "snapshot returned empty SHA; repository may be uninitialized"
            )
        return sha

    # ADC-IMPLEMENTS: adc-harness-core-algo-02
    def rollback(self, sha: str) -> None:
        """Atomically restore the working tree to ``sha``.

        Either both ``git reset --hard`` and ``git clean -fd`` succeed and the
        tree matches ``sha``, or ``WorkspaceCorruptedError`` is raised. Partial
        failure is a hard abort.
        """
        if not sha:
            raise WorkspaceCorruptedError("rollback requires a non-empty sha")
        reset = self._run(["git", "reset", "--hard", sha])
        if reset.exit_code != 0:
            raise WorkspaceCorruptedError(
                f"git reset --hard {sha} failed (exit={reset.exit_code}):\n{reset.output}"
            )
        clean = self._run(["git", "clean", "-fd"])
        if clean.exit_code != 0:
            raise WorkspaceCorruptedError(
                f"git clean -fd failed (exit={clean.exit_code}):\n{clean.output}"
            )

    def commit(self, message: str) -> str:
        """Stage all changes and create a commit; return the resulting SHA.

        Stages with ``git add -A`` so that newly-created files written by the
        worker are picked up. If there are no changes, the function still
        snapshots the current ``HEAD`` (an empty step is a no-op commit).
        """
        if not message:
            raise WorkspaceCorruptedError("commit requires a non-empty message")
        add = self._run(["git", "add", "-A"])
        if add.exit_code != 0:
            raise WorkspaceCorruptedError(
                f"git add -A failed (exit={add.exit_code}):\n{add.output}"
            )
        # If nothing is staged, do not error — return current HEAD.
        diff = self._run(["git", "diff", "--cached", "--quiet"])
        if diff.exit_code == 0:
            return self.snapshot()
        commit = self._run(["git", "commit", "-m", message])
        if commit.exit_code != 0:
            raise WorkspaceCorruptedError(
                f"git commit failed (exit={commit.exit_code}):\n{commit.output}"
            )
        return self.snapshot()

    def _run(self, argv: list[str]) -> _GitInvocation:
        result = self.sandbox.run(argv, cwd=self.repo_root)
        return _GitInvocation(
            argv=tuple(argv), output=result.output, exit_code=result.exit_code
        )


__all__ = ["WorkspaceCorruptedError", "WorkspaceManager"]
