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


# ADC-IMPLEMENTS: adc-harness-runtime-algo-01
def compute_workspace_hash(
    repo_root: str, sandbox: SandboxedEnvironment | None = None
) -> str:
    """Return a content-derived hash of the workspace tree.

    Used by ``[Algorithm: detect_thrashing] <adc-harness-runtime-algo-01>``'s
    Phase 8.5.2 two-signal AND. Two successive calls between which no file has
    changed return the same SHA; any net write (new file, modified file,
    deleted file) yields a different SHA.

    **Mechanism.** SHA-256 over the concatenation of three git-derived
    signals captured through ``[Tool: SandboxedEnvironment]``:

    1. ``git rev-parse HEAD`` — the committed baseline.
    2. ``git status --porcelain -uall`` — tracked-changes summary plus the
       *names* of untracked files (recursive; respects ``.gitignore``).
    3. For each line in (2), ``git hash-object <path>`` for tracked-modified
       and untracked files — supplies the *content* signature (since
       ``status`` only encodes filenames + state codes, not bytes).

    **Why not ``git stash create``.** The natural choice would be
    ``git stash create -u`` (returns a SHA representing the dirty state with
    no side effects). But ``git stash create`` returns an EMPTY string when
    the only changes are untracked — even with ``-u`` — because the stash
    machinery requires at least one tracked modification. That's a silent
    failure mode for our use case: a worker that only writes new files
    (the common case for a from-scratch task) would register as "unchanged"
    and falsely fire the stagnation half of the breaker.

    **Why not a recursive file walk.** Reimplements git's gitignore logic;
    error-prone on edge cases (submodules, mode bits, symlinks).

    The chosen mechanism uses git for ALL filename / gitignore decisions and
    ``git hash-object`` (which is what git itself uses internally) for the
    content hash — same correctness as stash, working on the untracked-only
    case stash can't handle.

    On a clean tree the hash is the HEAD SHA (no porcelain entries → only
    ``rev-parse HEAD`` contributes), so callers always get a stable,
    non-empty signature.

    Returns ``""`` on any git failure rather than raising — this is an
    observability primitive, and a failure here MUST NOT break the worker
    loop. The detector treats an empty hash as "unable to determine" and
    degrades gracefully (does not contribute to the stagnation signal).
    """
    import hashlib

    sb = sandbox or SandboxedEnvironment()
    # 1. HEAD SHA — committed baseline.
    head = sb.run(["git", "rev-parse", "HEAD"], cwd=repo_root)
    if head.exit_code != 0:
        return ""
    head_sha = head.output.strip()
    if not head_sha:
        return ""

    # 2. Porcelain status — names + state codes for tracked changes and
    # untracked files. ``-uall`` lists each untracked file individually
    # rather than collapsing directories (the default ``-unormal`` would
    # report ``?? subdir/`` and miss intra-dir changes). NUL-terminated
    # for safe parsing of paths with whitespace.
    status = sb.run(
        ["git", "status", "--porcelain=v1", "-uall", "-z"], cwd=repo_root
    )
    if status.exit_code != 0:
        return ""
    porcelain = status.output

    h = hashlib.sha256()
    h.update(head_sha.encode("utf-8"))
    h.update(b"\x00")
    h.update(porcelain.encode("utf-8", errors="replace"))

    if porcelain.strip():
        # 3. Per-file content hash for any modified/added/untracked path.
        # NUL-terminated entries: ``XY <path>\x00`` for normal entries,
        # with renames/copies adding a second ``<orig_path>\x00`` after.
        # We don't need to handle renames specially — the new path is
        # what matters and it appears first.
        entries = [e for e in porcelain.split("\x00") if e]
        for entry in entries:
            # ``XY path``: skip the 3-char prefix to get the path.
            if len(entry) < 4:
                continue
            xy, path = entry[:2], entry[3:]
            # Deleted files have no content to hash; skip.
            if "D" in xy:
                continue
            # ``git hash-object`` works on both tracked and untracked files
            # and produces the same SHA git itself would assign — exactly
            # the content signature we want.
            ho = sb.run(
                ["git", "hash-object", "--", path], cwd=repo_root
            )
            if ho.exit_code == 0:
                h.update(ho.output.strip().encode("utf-8"))
                h.update(b"\x00")
            # On hash-object failure (file disappeared mid-walk, etc.) we
            # silently skip — the porcelain entry already contributes to
            # the digest, so the change is still represented.

    return h.hexdigest()


__all__ = [
    "WorkspaceCorruptedError",
    "WorkspaceManager",
    "compute_workspace_hash",
]
