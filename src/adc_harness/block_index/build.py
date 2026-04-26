"""Block index rebuild entry point.

Implements:
- ADC-IMPLEMENTS: adc-harness-blockindex-tool-02  (rebuild_block_index)
- ADC-IMPLEMENTS: adc-harness-blockindex-cons-02  (Synchronous Rebuild Only)

Walks ``contracts/**/*.md``, parses block headings and Parity sections, scans
referenced source/test files for ``ADC-IMPLEMENTS`` markers, computes Parity-
neighbor edges, and writes ``.adc/index/blocks.jsonl`` + ``.adc/index/meta.json``.
Synchronous; no watchers, no hooks, no daemons.
"""
from __future__ import annotations

import dataclasses
import datetime
import json
import os
import pathlib
import time

from ..sandbox import SandboxedEnvironment
from .marker_scan import scan_implements_markers
from .models import BlockRecord, IndexBuildReport, ParseError
from .neighbors import expand_neighbors
from .parser import discover_blocks


BUILD_TIMEOUT_S: int = 60
"""Wall-clock budget for a single rebuild invocation (seconds)."""


# ADC-IMPLEMENTS: adc-harness-blockindex-tool-02
# ADC-IMPLEMENTS: adc-harness-blockindex-cons-02
def rebuild_block_index(
    workspace: pathlib.Path,
    sandbox: SandboxedEnvironment | None = None,
) -> IndexBuildReport:
    """Rebuild the block index in ``workspace``.

    1. Collect ``*.md`` files under ``<workspace>/contracts/`` recursively.
    2. Discover ``BlockRecord``s and Parity paths via heading regex.
    3. Scan Parity-referenced source/test files for ``ADC-IMPLEMENTS`` markers.
    4. Compute Parity-neighbor edges (depth=1).
    5. Atomically write ``.adc/index/blocks.jsonl`` and ``.adc/index/meta.json``.

    The function never raises across its boundary except for fatal I/O errors.
    Per-file parse errors are accumulated into ``IndexBuildReport.parse_errors``.
    """
    started = time.monotonic()
    workspace = pathlib.Path(workspace).resolve()
    sandbox = sandbox or SandboxedEnvironment()

    contracts_root = workspace / "contracts"
    contract_files = (
        sorted(contracts_root.rglob("*.md")) if contracts_root.exists() else []
    )

    parse_errors: list[ParseError] = []
    raw_records: list[BlockRecord] = []
    deadline = started + BUILD_TIMEOUT_S
    for path in contract_files:
        if time.monotonic() > deadline:
            parse_errors.append(
                ParseError(
                    path=path,
                    lineno=0,
                    message="rebuild timed out before this file was indexed",
                )
            )
            continue
        try:
            blocks = discover_blocks(path, workspace_root=workspace)
        except (OSError, UnicodeDecodeError) as exc:
            parse_errors.append(
                ParseError(path=path, lineno=0, message=f"read failed: {exc}")
            )
            continue
        raw_records.extend(blocks)

    # Marker scan: bind ADC-IMPLEMENTS markers and free-text test references.
    scan_result = scan_implements_markers(
        tuple(raw_records), workspace_root=workspace, sandbox=sandbox
    )
    bound = list(scan_result.records)
    parse_errors.extend(scan_result.parse_errors)

    # Neighbor expansion: depth=1 build-time pass.
    bound_tuple = tuple(bound)
    enriched = tuple(
        dataclasses.replace(
            r,
            parity_neighbors=expand_neighbors(
                r, bound_tuple, depth=1, visited=set()
            ),
        )
        for r in bound
    )

    # Atomic write to .adc/index/.
    head_sha = _read_head_sha(workspace, sandbox)
    index_dir = workspace / ".adc" / "index"
    index_dir.mkdir(parents=True, exist_ok=True)
    blocks_path = index_dir / "blocks.jsonl"
    blocks_tmp = index_dir / "blocks.jsonl.tmp"
    meta_path = index_dir / "meta.json"

    with blocks_tmp.open("w", encoding="utf-8") as f:
        for record in enriched:
            f.write(record.to_jsonl())
            f.write("\n")
    os.replace(blocks_tmp, blocks_path)

    meta_payload = {
        "built_at_sha": head_sha,
        "built_at_time": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "block_count": len(enriched),
    }
    meta_tmp = meta_path.with_suffix(".json.tmp")
    meta_tmp.write_text(json.dumps(meta_payload, indent=2))
    os.replace(meta_tmp, meta_path)

    duration_ms = int((time.monotonic() - started) * 1000)
    return IndexBuildReport(
        built_at_sha=head_sha,
        block_count=len(enriched),
        marker_count=scan_result.marker_count,
        parse_errors=tuple(parse_errors),
        duration_ms=duration_ms,
    )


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


__all__ = ["BUILD_TIMEOUT_S", "rebuild_block_index"]
