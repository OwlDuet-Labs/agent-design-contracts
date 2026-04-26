"""Unit tests for ``check_staleness``.

Covers:
- Returns stale when meta.json is absent.
- Returns stale when meta sha differs from current HEAD.
- Returns fresh when meta sha matches.
- The check itself never rebuilds (does not touch blocks.jsonl).
"""
from __future__ import annotations

import json
import pathlib
import subprocess

from src.adc_harness.block_index.build import rebuild_block_index
from src.adc_harness.block_index.staleness import check_staleness


def _git(cmd: list[str], cwd: pathlib.Path) -> str:
    return subprocess.run(
        ["git", *cmd], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def test_returns_stale_when_meta_absent(empty_workspace: pathlib.Path) -> None:
    is_stale, head, idx = check_staleness(empty_workspace)
    assert is_stale is True
    assert head  # non-empty HEAD SHA
    assert idx == ""


def test_returns_stale_when_sha_differs(sample_workspace: pathlib.Path) -> None:
    rebuild_block_index(sample_workspace)
    pre_sha = _git(["rev-parse", "HEAD"], sample_workspace)
    # Advance HEAD.
    note = sample_workspace / "X.md"
    note.write_text("x\n")
    subprocess.run(
        ["git", "add", "X.md"], cwd=sample_workspace, check=True, capture_output=True
    )
    subprocess.run(
        ["git", "commit", "-q", "-m", "x"],
        cwd=sample_workspace,
        check=True,
        capture_output=True,
    )
    is_stale, head, idx = check_staleness(sample_workspace)
    assert is_stale is True
    assert idx == pre_sha
    assert head != pre_sha


def test_returns_fresh_when_sha_matches(sample_workspace: pathlib.Path) -> None:
    rebuild_block_index(sample_workspace)
    is_stale, head, idx = check_staleness(sample_workspace)
    assert is_stale is False
    assert head == idx


def test_check_does_not_rebuild(sample_workspace: pathlib.Path) -> None:
    rebuild_block_index(sample_workspace)
    blocks_path = sample_workspace / ".adc" / "index" / "blocks.jsonl"
    pre_mtime = blocks_path.stat().st_mtime_ns
    pre_text = blocks_path.read_text()
    # Force a staleness check.
    check_staleness(sample_workspace)
    post_mtime = blocks_path.stat().st_mtime_ns
    post_text = blocks_path.read_text()
    assert pre_mtime == post_mtime
    assert pre_text == post_text


def test_returns_stale_when_meta_malformed(sample_workspace: pathlib.Path) -> None:
    """A malformed meta.json should be treated as stale (rebuild will fix)."""
    rebuild_block_index(sample_workspace)
    meta_path = sample_workspace / ".adc" / "index" / "meta.json"
    meta_path.write_text("{not valid json")
    is_stale, _head, _idx = check_staleness(sample_workspace)
    assert is_stale is True


def test_meta_built_at_sha_matches_head(sample_workspace: pathlib.Path) -> None:
    rebuild_block_index(sample_workspace)
    meta = json.loads(
        (sample_workspace / ".adc" / "index" / "meta.json").read_text()
    )
    assert meta["built_at_sha"] == _git(["rev-parse", "HEAD"], sample_workspace)
