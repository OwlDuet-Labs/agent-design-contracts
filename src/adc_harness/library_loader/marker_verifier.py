"""``ADC-IMPLEMENTS:`` marker scanning for the Universal Library Loader.

- ADC-IMPLEMENTS: adc-library-loader-tool-02   (MarkerVerifier)

Ported (Phase 10) and reconciled to the contract. PR #8's ``MarkerVerifier``
exposed ``find_markers(exts) -> Set`` plus ``verify_coverage``. The contract
declares a single ``scan(library_path) -> tuple[str, ...]`` returning the
deduplicated, *sorted* tuple of block IDs found. Contract wins.

Two harness adaptations beyond the contract's happy path:

1. **Sandbox routing (contract tool-02).** The ``rg`` invocation is routed
   through ``SandboxedEnvironment.run`` so it inherits the harness's timeout /
   stdin-killing / output-truncation discipline. No threads, no async, no
   signal handlers are introduced here — the sandbox owns process discipline.

2. **Stdlib fallback (brief adaptation note).** ``ripgrep`` may be absent from
   the harness's sandbox. When ``rg`` is missing (sandbox exit 127) or errors,
   ``scan`` degrades to a pure-stdlib ``os.walk`` + ``re`` scan rather than
   hard-failing. An empty result tuple is the legitimate "no markers found"
   outcome — not an error (contract tool-02).
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - typing only
    from ..sandbox import SandboxedEnvironment

# ``ADC-IMPLEMENTS: <block-id>`` or ``# ADC-IMPLEMENTS: block-id`` — capture
# group 1 is the bare id. Angle brackets are OPTIONAL: this matches the harness's
# canonical marker convention (see ``block_index/marker_scan.py::MARKER_REGEX``),
# where markers in source are written WITHOUT brackets
# (``# ADC-IMPLEMENTS: adc-harness-runtime-algo-02``) even though contract block
# headings carry ``<id>``. The contract's ``tool-02`` shows a bracket-required rg
# pattern, but the harness convention (and its own scanner) makes brackets
# optional — ULL follows the harness so it can scan the repo it lives in. This is
# a contract-vs-repo reconciliation noted in the PR body.
_MARKER_RE = re.compile(r"ADC-IMPLEMENTS:\s*<?([a-zA-Z0-9_-]+)>?")

# rg pattern (brackets optional, same shape). rg's ``--only-matching`` yields the
# full match; we re-parse group 1 with ``_MARKER_RE`` for uniformity with the
# stdlib path (avoids relying on rg's ``--replace`` capture-group substitution,
# which differs across rg versions).
_RG_PATTERN = r"ADC-IMPLEMENTS:\s*<?[a-zA-Z0-9_-]+>?"

_SANDBOX_TIMEOUT_S = 10


# ADC-IMPLEMENTS: adc-library-loader-tool-02
class MarkerVerifier:
    """Scan a source tree for ``ADC-IMPLEMENTS: <id>`` markers.

    ``ripgrep`` is preferred (routed through the harness sandbox); a stdlib
    walk is the fallback when ``rg`` is unavailable.
    """

    def __init__(self, sandbox: "SandboxedEnvironment | None" = None) -> None:
        # A shared sandbox may be injected by the harness; otherwise we build a
        # short-timeout one lazily (see ``_get_sandbox``). The sandbox is the
        # ONLY process boundary used here.
        #
        # The import of ``SandboxedEnvironment`` is deferred to call time
        # rather than done at module top. ``adc_harness.sandbox`` uses
        # ``@dataclass(slots=True)`` which requires Python 3.10+, but this ULL
        # package must *import* on Python 3.9 (the harness's declared minimum;
        # ULL defect #1). Deferring the import keeps ULL 3.9-import-clean while
        # still using the real sandbox whenever the harness runtime (3.10+)
        # actually invokes a scan.
        self._sandbox = sandbox

    def _get_sandbox(self) -> "SandboxedEnvironment":
        """Return the injected sandbox, or lazily construct the real one."""
        if self._sandbox is None:
            from ..sandbox import SandboxedEnvironment

            self._sandbox = SandboxedEnvironment(default_timeout_s=_SANDBOX_TIMEOUT_S)
        return self._sandbox

    def scan(self, library_path: str) -> tuple[str, ...]:
        """Return the deduplicated, sorted tuple of block IDs found in the tree.

        Never raises. Empty tuple == no markers found (a valid outcome).
        """
        root = Path(library_path)
        if not root.exists():
            return ()

        markers = self._scan_with_ripgrep(root)
        if markers is None:
            # rg unavailable or errored — degrade to the stdlib walk.
            markers = self._scan_with_stdlib(root)
        return tuple(sorted(markers))

    def _scan_with_ripgrep(self, root: Path) -> set[str] | None:
        """Attempt an ``rg`` scan via the sandbox.

        Returns the set of block IDs on success, or ``None`` to signal
        "``rg`` unavailable/failed — use the fallback". A clean run that finds
        nothing returns an empty set (distinct from ``None``).
        """
        cmd = [
            "rg",
            "--no-heading",
            "--no-filename",
            "--only-matching",
            _RG_PATTERN,
            str(root),
        ]
        result = self._get_sandbox().run(cmd, cwd=str(root), timeout_s=_SANDBOX_TIMEOUT_S)
        # Exit 127 == command not found (rg absent). ``execvpe`` failure in the
        # sandbox also surfaces as 127. Either way, fall back.
        if result.exit_code == 127:
            return None
        # rg exit code 1 == "no matches" (not an error); 0 == matches found.
        # Anything >1 is a real rg error -> fall back to be safe.
        if result.exit_code not in (0, 1):
            return None
        return {m.group(1) for m in _MARKER_RE.finditer(result.output)}

    @staticmethod
    def _scan_with_stdlib(root: Path) -> set[str]:
        """Pure-stdlib fallback: walk the tree and regex each text file.

        Binary / unreadable files are skipped silently. This is the degraded
        path used when ``ripgrep`` is not on PATH in the sandbox.
        """
        found: set[str] = set()
        for dirpath, _dirnames, filenames in os.walk(root):
            for name in filenames:
                file_path = Path(dirpath) / name
                try:
                    text = file_path.read_text(encoding="utf-8", errors="ignore")
                except (OSError, UnicodeDecodeError):
                    continue
                for match in _MARKER_RE.finditer(text):
                    found.add(match.group(1))
        return found


__all__ = ["MarkerVerifier"]
