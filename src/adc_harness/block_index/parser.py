"""Block discovery and Parity-section parsing.

Implements:
- ADC-IMPLEMENTS: adc-harness-blockindex-algo-01  (Block Discovery via Heading Regex)

Parses an ADC contract markdown file into ``BlockRecord``s. The heading regex
is the canonical ADC schema form ``### [Type: Name] <ID>``. Parity sections
beneath each heading contribute ``parity_sources`` and ``parity_tests`` paths.
"""
from __future__ import annotations

import dataclasses
import pathlib
import re

from .models import BlockRecord


HEADING_REGEX = re.compile(r"^### \[(\w+):\s*([^\]]+)\]\s*<([^>]+)>")
"""Block-heading regex per ``adc-schema.md``.

Group 1: ``block_type`` (e.g., ``Tool``, ``Agent``, ``DataModel``).
Group 2: ``block_name`` (human-readable, may contain spaces, parens, dashes).
Group 3: ``block_id`` (e.g., ``adc-harness-runtime-tool-03``).
"""

_PARITY_HEADER_RE = re.compile(r"^\s*\*\*Parity:\*\*\s*$", re.IGNORECASE)
_TESTS_HEADER_RE = re.compile(r"^\s*-\s*\*\*Tests:\*\*\s*$", re.IGNORECASE)
_IMPL_SCOPE_RE = re.compile(
    r"^\s*-\s*\*\*Implementation Scope:\*\*\s*`([^`]+)`", re.IGNORECASE
)
_FILE_RE = re.compile(r"^\s*-\s*\*\*File:\*\*\s*`([^`]+)`", re.IGNORECASE)
_INDENTED_BACKTICK_RE = re.compile(r"^\s+-\s*`([^`]+)`")
_INLINE_TEST_RE = re.compile(
    r"^\s*-\s*\*\*Tests:\*\*\s*`([^`]+)`", re.IGNORECASE
)


def discover_blocks(
    contract_path: pathlib.Path,
    workspace_root: pathlib.Path | None = None,
) -> tuple[BlockRecord, ...]:
    """Walk ``contract_path`` and return one ``BlockRecord`` per block heading.

    Parity sections under each heading populate ``parity_sources`` and
    ``parity_tests``. Globs are stored verbatim — expansion happens at
    marker-scan time.

    The ``workspace_root`` is used to resolve relative paths in Parity sections.
    If omitted, paths remain relative.
    """
    text = contract_path.read_text()
    lines = text.splitlines()
    records: list[BlockRecord] = []
    current: BlockRecord | None = None
    for i, line in enumerate(lines, start=1):
        m = HEADING_REGEX.match(line)
        if m:
            if current is not None:
                current = dataclasses.replace(current, contract_lineno_end=i - 1)
                records.append(current)
            current = BlockRecord(
                block_id=m.group(3),
                block_type=m.group(1),
                block_name=m.group(2).strip(),
                contract_path=contract_path,
                contract_lineno_start=i,
                contract_lineno_end=i,
            )
        elif line.startswith("### ") and current is not None:
            # Some other ``### `` heading (e.g., a non-block sub-section).
            current = dataclasses.replace(current, contract_lineno_end=i - 1)
            records.append(current)
            current = None
    if current is not None:
        current = dataclasses.replace(current, contract_lineno_end=len(lines))
        records.append(current)

    # Attach Parity-section paths to each record.
    return tuple(_attach_parity(r, lines, workspace_root) for r in records)


def _attach_parity(
    record: BlockRecord,
    lines: list[str],
    workspace_root: pathlib.Path | None,
) -> BlockRecord:
    """Scan the block's line range for a Parity section and attach paths."""
    start = record.contract_lineno_start  # 1-based
    end = record.contract_lineno_end
    parity_sources: list[pathlib.Path] = []
    parity_tests: list[pathlib.Path] = []
    in_parity = False
    in_tests_block = False
    for idx in range(start, end + 1):
        if idx <= 0 or idx > len(lines):
            continue
        line = lines[idx - 1]
        if _PARITY_HEADER_RE.match(line):
            in_parity = True
            in_tests_block = False
            continue
        if not in_parity:
            continue
        # Re-entering a non-Parity section terminates the Parity section.
        if line.startswith("### ") or line.startswith("## ") or line.startswith("# "):
            break

        # Inline single-file tests: ``- **Tests:** `path`...``
        m = _INLINE_TEST_RE.match(line)
        if m:
            parity_tests.extend(_split_paths(m.group(1)))
            in_tests_block = True
            continue

        if _TESTS_HEADER_RE.match(line):
            in_tests_block = True
            continue

        m = _IMPL_SCOPE_RE.match(line)
        if m:
            parity_sources.extend(_split_paths(m.group(1)))
            in_tests_block = False
            continue

        m = _FILE_RE.match(line)
        if m:
            parity_sources.extend(_split_paths(m.group(1)))
            in_tests_block = False
            continue

        m = _INDENTED_BACKTICK_RE.match(line)
        if m:
            paths = _split_paths(m.group(1))
            if in_tests_block:
                parity_tests.extend(paths)
            else:
                parity_sources.extend(paths)
            continue

        # A top-level dash that does not match a known prefix exits the tests block.
        if re.match(r"^\s*-\s*\*\*", line):
            in_tests_block = False

    sources = tuple(_resolve(p, workspace_root) for p in _dedupe(parity_sources))
    tests = tuple(_resolve(p, workspace_root) for p in _dedupe(parity_tests))
    return dataclasses.replace(record, parity_sources=sources, parity_tests=tests)


def _split_paths(raw: str) -> list[pathlib.Path]:
    """Split a single-backtick string into one or more paths.

    Some Parity entries embed multiple backticked paths on one line; the regex
    captures only the first. The caller passes one path string at a time, so
    this helper just normalizes whitespace and trailing punctuation.
    """
    candidate = raw.strip()
    if not candidate:
        return []
    return [pathlib.Path(candidate)]


def _dedupe(items: list[pathlib.Path]) -> list[pathlib.Path]:
    seen: set[str] = set()
    out: list[pathlib.Path] = []
    for p in items:
        key = str(p)
        if key in seen:
            continue
        seen.add(key)
        out.append(p)
    return out


def _resolve(
    path: pathlib.Path, workspace_root: pathlib.Path | None
) -> pathlib.Path:
    """Resolve ``path`` against ``workspace_root`` if relative; preserve globs."""
    if path.is_absolute() or workspace_root is None:
        return path
    return workspace_root / path


__all__ = ["HEADING_REGEX", "discover_blocks"]
