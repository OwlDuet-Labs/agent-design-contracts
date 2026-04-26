"""ADC-IMPLEMENTS marker scanner.

Implements:
- ADC-IMPLEMENTS: adc-harness-blockindex-algo-02  (ADC-IMPLEMENTS Marker Scan)

Scans a set of source/test files for ``ADC-IMPLEMENTS: <id>`` markers and for
free-text references to known block IDs in test files. Routes ripgrep through
``[Tool: SandboxedEnvironment] <adc-harness-core-tool-02>`` so timeout and
stdin-killing protections apply. If ripgrep is unavailable, falls back to
pure-Python ``re`` scanning of the same paths.
"""
from __future__ import annotations

import pathlib
import re
import shutil
from dataclasses import dataclass

from ..sandbox import SandboxedEnvironment
from .models import BlockRecord, MarkerLocation, ParseError


MARKER_REGEX = re.compile(
    r"#\s*ADC-IMPLEMENTS:\s*<?([a-zA-Z0-9_-]+)>?"
)
"""Canonical marker pattern.

The leading ``#`` covers Python and other hash-comment languages. Angle
brackets ``<...>`` are accepted but optional — historic markers from PR #8
may lack them; canonical markers per ``adc-schema.md`` carry them.
"""


@dataclass(frozen=True, slots=True)
class MarkerScanResult:
    """The bound output of ``scan_implements_markers``.

    Carries the input ``records`` with ``implements_markers`` and
    ``test_references`` populated, plus a tuple of dangling-marker
    ``ParseError`` rows and a total marker count.
    """

    records: tuple[BlockRecord, ...] = ()
    parse_errors: tuple[ParseError, ...] = ()
    marker_count: int = 0


# ADC-IMPLEMENTS: adc-harness-blockindex-algo-02
def scan_implements_markers(
    records: tuple[BlockRecord, ...],
    workspace_root: pathlib.Path,
    sandbox: SandboxedEnvironment | None = None,
) -> MarkerScanResult:
    """Scan all Parity-referenced files and bind markers back to ``BlockRecord``s.

    Returns a new tuple of ``BlockRecord``s with ``implements_markers`` and
    ``test_references`` populated, plus any dangling-marker ``ParseError``s.

    Routing:
    - Subprocess invocations (ripgrep) go through ``sandbox`` per
      ``[Constraint: Paranoid I/O] <adc-harness-core-constraint-05>``.
    - If ripgrep is not on ``PATH``, the scanner falls back to pure-Python
      ``re`` reading of each file.
    - Files that do not exist are silently skipped (Parity globs predating
      implementation are common).
    """
    sandbox = sandbox or SandboxedEnvironment()
    known_ids: frozenset[str] = frozenset(r.block_id for r in records)

    # Aggregate the union of all parity_sources and parity_tests, keeping a
    # by-id mapping for binding later.
    src_path_to_blocks: dict[pathlib.Path, list[str]] = {}
    test_path_to_blocks: dict[pathlib.Path, list[str]] = {}
    for r in records:
        for p in r.parity_sources:
            src_path_to_blocks.setdefault(p, []).append(r.block_id)
        for p in r.parity_tests:
            test_path_to_blocks.setdefault(p, []).append(r.block_id)

    # Expand any globbed paths into concrete files that exist.
    src_files = _expand(workspace_root, src_path_to_blocks.keys())
    test_files = _expand(workspace_root, test_path_to_blocks.keys())

    impl_hits: dict[str, list[MarkerLocation]] = {bid: [] for bid in known_ids}
    test_hits: dict[str, list[MarkerLocation]] = {bid: [] for bid in known_ids}
    parse_errors: list[ParseError] = []
    marker_count = 0

    rg_path = shutil.which("rg")
    use_rg = rg_path is not None

    # Pass 1: ADC-IMPLEMENTS markers in source files.
    for path in src_files:
        for lineno, line, marker_id in _scan_file_for_markers(
            path, sandbox, use_rg
        ):
            marker_count += 1
            if marker_id not in known_ids:
                parse_errors.append(
                    ParseError(
                        path=path,
                        lineno=lineno,
                        message=f"dangling ADC-IMPLEMENTS marker for unknown id {marker_id!r}",
                    )
                )
                continue
            impl_hits[marker_id].append(
                MarkerLocation(path=path, lineno=lineno, context_line=line)
            )

    # Pass 2: ADC-IMPLEMENTS markers in test files (treated as test_references)
    # plus free-text references to known IDs in any test file.
    for path in test_files:
        seen_lines: set[int] = set()
        # Marker-form references.
        for lineno, line, marker_id in _scan_file_for_markers(
            path, sandbox, use_rg
        ):
            marker_count += 1
            if marker_id not in known_ids:
                parse_errors.append(
                    ParseError(
                        path=path,
                        lineno=lineno,
                        message=f"dangling ADC-IMPLEMENTS marker for unknown id {marker_id!r}",
                    )
                )
                continue
            test_hits[marker_id].append(
                MarkerLocation(path=path, lineno=lineno, context_line=line)
            )
            seen_lines.add(lineno)

        # Free-text references to known IDs in test files.
        for lineno, line, ref_id in _scan_file_for_id_refs(path, known_ids):
            if lineno in seen_lines:
                # Avoid double-counting when a marker line also matches the
                # free-text scan.
                continue
            test_hits[ref_id].append(
                MarkerLocation(path=path, lineno=lineno, context_line=line)
            )

    new_records = tuple(
        BlockRecord(
            block_id=r.block_id,
            block_type=r.block_type,
            block_name=r.block_name,
            contract_path=r.contract_path,
            contract_lineno_start=r.contract_lineno_start,
            contract_lineno_end=r.contract_lineno_end,
            parity_sources=r.parity_sources,
            parity_tests=r.parity_tests,
            parity_neighbors=r.parity_neighbors,
            implements_markers=tuple(impl_hits.get(r.block_id, ())),
            test_references=tuple(test_hits.get(r.block_id, ())),
        )
        for r in records
    )
    return MarkerScanResult(
        records=new_records,
        parse_errors=tuple(parse_errors),
        marker_count=marker_count,
    )


def _expand(
    workspace_root: pathlib.Path, paths
) -> list[pathlib.Path]:
    """Expand a collection of paths/globs into concrete files that exist.

    A directory expands to every file under it (recursively). A glob expands
    via ``Path.rglob``. A non-existent path is silently dropped per the
    contract's edge-case rules.
    """
    out: list[pathlib.Path] = []
    seen: set[pathlib.Path] = set()
    for p in paths:
        # Anchor each candidate against the workspace if relative.
        candidate = p if p.is_absolute() else workspace_root / p
        # Glob-character handling.
        if any(ch in str(candidate) for ch in ("*", "?", "[")):
            anchor, pattern = _split_glob(candidate, workspace_root)
            if anchor.exists():
                for hit in sorted(anchor.rglob(pattern)):
                    if hit.is_file() and hit not in seen:
                        seen.add(hit)
                        out.append(hit)
            continue
        if not candidate.exists():
            continue
        if candidate.is_dir():
            for hit in sorted(candidate.rglob("*")):
                if hit.is_file() and hit not in seen:
                    seen.add(hit)
                    out.append(hit)
            continue
        if candidate.is_file() and candidate not in seen:
            seen.add(candidate)
            out.append(candidate)
    return out


def _split_glob(
    candidate: pathlib.Path, workspace_root: pathlib.Path
) -> tuple[pathlib.Path, str]:
    """Split a globbed path into a concrete anchor and a glob pattern."""
    parts = list(candidate.parts)
    anchor_parts: list[str] = []
    pattern_parts: list[str] = []
    glob_seen = False
    for part in parts:
        if glob_seen or any(ch in part for ch in ("*", "?", "[")):
            glob_seen = True
            pattern_parts.append(part)
        else:
            anchor_parts.append(part)
    anchor = pathlib.Path(*anchor_parts) if anchor_parts else workspace_root
    pattern = "/".join(pattern_parts) if pattern_parts else "*"
    return anchor, pattern


def _scan_file_for_markers(
    path: pathlib.Path,
    sandbox: SandboxedEnvironment,
    use_rg: bool,
) -> list[tuple[int, str, str]]:
    """Return ``(lineno, line, marker_id)`` for every marker in ``path``.

    Uses ripgrep when available (routed through the sandbox); falls back to
    pure-Python ``re`` over the file's contents otherwise.
    """
    if not path.exists() or not path.is_file():
        return []
    if use_rg:
        return _scan_file_via_rg(path, sandbox)
    return _scan_file_via_re(path)


def _scan_file_via_rg(
    path: pathlib.Path, sandbox: SandboxedEnvironment
) -> list[tuple[int, str, str]]:
    """Run ripgrep through the sandbox and parse ``-n`` output."""
    cmd = [
        "rg",
        "-n",
        "--no-heading",
        r"#\s*ADC-IMPLEMENTS:\s*<?[a-zA-Z0-9_-]+>?",
        str(path),
    ]
    result = sandbox.run(cmd, cwd=str(path.parent), timeout_s=30)
    if result.exit_code not in (0, 1):
        # rg returns 1 for "no matches" — that is a legitimate empty result.
        # Other non-zero codes (e.g., command crash) fall back to Python.
        return _scan_file_via_re(path)
    out: list[tuple[int, str, str]] = []
    for raw in result.output.splitlines():
        # Format: ``<lineno>:<line content>``.
        sep = raw.find(":")
        if sep <= 0:
            continue
        try:
            lineno = int(raw[:sep])
        except ValueError:
            continue
        line = raw[sep + 1 :]
        m = MARKER_REGEX.search(line)
        if not m:
            continue
        out.append((lineno, line, m.group(1)))
    return out


def _scan_file_via_re(path: pathlib.Path) -> list[tuple[int, str, str]]:
    """Pure-Python fallback. Reads the file and applies ``MARKER_REGEX``."""
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return []
    out: list[tuple[int, str, str]] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        m = MARKER_REGEX.search(line)
        if m:
            out.append((lineno, line, m.group(1)))
    return out


def _scan_file_for_id_refs(
    path: pathlib.Path, known_ids: frozenset[str]
) -> list[tuple[int, str, str]]:
    """Scan a test file for free-text references to known block IDs.

    Restricted to comment-context heuristics: lines containing the literal
    ``<id>`` token (with angle brackets) or the bare id appearing in a
    comment-prefixed line. This intentionally narrow scope matches the
    contract's "references in test comments and assertion messages" intent.
    """
    if not known_ids:
        return []
    if not path.exists() or not path.is_file():
        return []
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return []
    out: list[tuple[int, str, str]] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        for bid in known_ids:
            angle = f"<{bid}>"
            if angle in line:
                out.append((lineno, line, bid))
                break  # one ref per line is enough
            if bid in line and ("#" in line or '"""' in line or "'''" in line):
                out.append((lineno, line, bid))
                break
    return out


__all__ = [
    "MARKER_REGEX",
    "MarkerScanResult",
    "scan_implements_markers",
]
