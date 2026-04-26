"""Staleness check.

Implements:
- ADC-IMPLEMENTS: adc-harness-blockindex-algo-03  (Staleness Check)

Compares the SHA recorded in ``.adc/index/meta.json::built_at_sha`` to the
current workspace ``HEAD``. Read-only; never triggers a rebuild on its own.
"""
from __future__ import annotations

import json
import pathlib

from ..sandbox import SandboxedEnvironment


# ADC-IMPLEMENTS: adc-harness-blockindex-algo-03
def check_staleness(
    workspace: pathlib.Path,
    sandbox: SandboxedEnvironment | None = None,
) -> tuple[bool, str, str]:
    """Return ``(is_stale, workspace_sha, index_sha)``.

    ``is_stale`` is ``True`` iff the index was built against a different SHA
    than the current ``HEAD``. ``index_sha`` is the empty string when no index
    has been built yet (``meta.json`` absent).

    Uncommitted changes (``git status --porcelain`` non-empty) do NOT flip
    ``is_stale`` — the check is SHA-based by design. Refreshing for uncommitted
    edits is the worker's responsibility per ``[Constraint: Index is Additive
    Context] <adc-harness-blockindex-cons-01>``.
    """
    sandbox = sandbox or SandboxedEnvironment()
    head_sha = _read_head_sha(workspace, sandbox)
    meta_path = workspace / ".adc" / "index" / "meta.json"
    if not meta_path.exists():
        return (True, head_sha, "")
    try:
        meta = json.loads(meta_path.read_text())
    except (OSError, json.JSONDecodeError):
        # Malformed meta — treat as stale; rebuild will fix it.
        return (True, head_sha, "")
    index_sha = str(meta.get("built_at_sha", "") or "")
    return (head_sha != index_sha, head_sha, index_sha)


def _read_head_sha(
    workspace: pathlib.Path, sandbox: SandboxedEnvironment
) -> str:
    """Run ``git rev-parse HEAD`` through the sandbox and return the SHA."""
    result = sandbox.run(
        ["git", "rev-parse", "HEAD"], cwd=str(workspace), timeout_s=10
    )
    if result.exit_code != 0:
        return ""
    return result.output.strip()


__all__ = ["check_staleness"]
