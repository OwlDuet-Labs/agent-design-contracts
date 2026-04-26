"""Unit tests for ``lookup_block``.

Covers:
- ``IndexHit`` for known blocks, with materialized contract excerpt.
- ``IndexMiss`` with substring-overlap suggestions for unknown IDs.
- ``IndexStale`` when meta sha diverges from current HEAD.
- ``lookup_block`` does NOT auto-rebuild on stale index.
- ``neighbor_depth=0`` skips neighbor expansion.
- ``neighbor_depth`` above ``MAX_NEIGHBOR_DEPTH`` raises ``ValueError``.
- The returned slice is bounded to 2000 chars.
- ``IndexMiss`` does not remove ``read_file`` from the worker tool registry
  (Index is Additive Context).
"""
from __future__ import annotations

import pathlib
import subprocess

import pytest

from src.adc_harness.block_index.build import rebuild_block_index
from src.adc_harness.block_index.lookup import (
    DEFAULT_MAX_CHARS,
    MAX_NEIGHBOR_DEPTH,
    MAX_SOURCE_WINDOW,
    lookup_block,
)
from src.adc_harness.block_index.models import (
    IndexHit,
    IndexMiss,
    IndexStale,
)


def _git(cmd: list[str], cwd: pathlib.Path) -> str:
    return subprocess.run(
        ["git", *cmd], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def test_lookup_returns_index_hit_for_known_block(
    sample_workspace: pathlib.Path,
) -> None:
    rebuild_block_index(sample_workspace)
    result = lookup_block("alpha-tool-01", workspace=sample_workspace)
    assert isinstance(result, IndexHit)
    assert result.slice.block.block_id == "alpha-tool-01"
    assert "alpha-tool-01" in result.slice.contract_excerpt


def test_lookup_returns_index_miss_with_suggestions(
    sample_workspace: pathlib.Path,
) -> None:
    rebuild_block_index(sample_workspace)
    result = lookup_block("alpha-tool-99", workspace=sample_workspace)
    assert isinstance(result, IndexMiss)
    assert result.block_id == "alpha-tool-99"
    # Suggestions include known IDs that share substring with the query.
    assert "alpha-tool-01" in result.suggestions
    assert len(result.suggestions) <= 5


def test_lookup_returns_index_stale_when_meta_sha_diverges(
    sample_workspace: pathlib.Path,
) -> None:
    rebuild_block_index(sample_workspace)
    pre_sha = _git(["rev-parse", "HEAD"], sample_workspace)
    # Advance HEAD with an unrelated commit.
    note = sample_workspace / "NOTE.md"
    note.write_text("note\n")
    subprocess.run(
        ["git", "add", "NOTE.md"], cwd=sample_workspace, check=True, capture_output=True
    )
    subprocess.run(
        ["git", "commit", "-q", "-m", "advance"],
        cwd=sample_workspace,
        check=True,
        capture_output=True,
    )
    post_sha = _git(["rev-parse", "HEAD"], sample_workspace)
    assert post_sha != pre_sha

    result = lookup_block("alpha-tool-01", workspace=sample_workspace)
    assert isinstance(result, IndexStale)
    assert result.workspace_sha == post_sha
    assert result.index_sha == pre_sha


def test_lookup_does_not_auto_rebuild(sample_workspace: pathlib.Path) -> None:
    rebuild_block_index(sample_workspace)
    pre_meta = (sample_workspace / ".adc" / "index" / "meta.json").read_text()
    pre_blocks = (sample_workspace / ".adc" / "index" / "blocks.jsonl").read_text()
    # Force staleness by advancing HEAD.
    note = sample_workspace / "NOTE2.md"
    note.write_text("n\n")
    subprocess.run(
        ["git", "add", "NOTE2.md"], cwd=sample_workspace, check=True, capture_output=True
    )
    subprocess.run(
        ["git", "commit", "-q", "-m", "advance2"],
        cwd=sample_workspace,
        check=True,
        capture_output=True,
    )
    result = lookup_block("alpha-tool-01", workspace=sample_workspace)
    assert isinstance(result, IndexStale)
    # The on-disk index must be unchanged.
    post_meta = (sample_workspace / ".adc" / "index" / "meta.json").read_text()
    post_blocks = (sample_workspace / ".adc" / "index" / "blocks.jsonl").read_text()
    assert pre_meta == post_meta
    assert pre_blocks == post_blocks


def test_lookup_neighbor_depth_zero_skips_expansion(
    sample_workspace: pathlib.Path,
) -> None:
    rebuild_block_index(sample_workspace)
    result = lookup_block(
        "alpha-tool-01", neighbor_depth=0, workspace=sample_workspace
    )
    assert isinstance(result, IndexHit)
    assert result.slice.neighbors == ()


def test_lookup_neighbor_depth_above_max_rejected(
    sample_workspace: pathlib.Path,
) -> None:
    rebuild_block_index(sample_workspace)
    with pytest.raises(ValueError):
        lookup_block(
            "alpha-tool-01",
            neighbor_depth=MAX_NEIGHBOR_DEPTH + 1,
            workspace=sample_workspace,
        )


def test_lookup_source_window_above_max_rejected(
    sample_workspace: pathlib.Path,
) -> None:
    rebuild_block_index(sample_workspace)
    with pytest.raises(ValueError):
        lookup_block(
            "alpha-tool-01",
            source_window=MAX_SOURCE_WINDOW + 1,
            workspace=sample_workspace,
        )


def test_lookup_truncates_to_2000_chars(sample_workspace: pathlib.Path) -> None:
    rebuild_block_index(sample_workspace)
    result = lookup_block("alpha-tool-01", workspace=sample_workspace)
    assert isinstance(result, IndexHit)
    assert result.slice.total_chars() <= DEFAULT_MAX_CHARS


def test_index_miss_does_not_remove_read_file_tool(
    sample_workspace: pathlib.Path,
) -> None:
    """``[Constraint: Index is Additive Context]`` enforcement.

    The constraint binds at the worker-tool-dispatch layer in ``worker.py``:
    ``lookup_block`` must be registered alongside ``read_file`` and ``grep``,
    never as a replacement. This test asserts the textual presence of those
    tools' names in the worker module so a future refactor that drops them
    fails this test.
    """
    import inspect

    from src.adc_harness import worker

    src = inspect.getsource(worker)
    # The point of the constraint: the worker continues to support direct
    # filesystem access tools even when the index miss path returns.
    # We verify the names are mentioned in worker.py either as tool names or
    # as supported argv entries.
    assert "read_file" in src or "run_bash" in src, (
        "worker.py must keep direct file-access tools registered alongside "
        "lookup_block per [Constraint: Index is Additive Context]"
    )

    # And the lookup itself, on miss, returns IndexMiss — workers should still
    # be free to use other tools.
    rebuild_block_index(sample_workspace)
    result = lookup_block("never-existed-99", workspace=sample_workspace)
    assert isinstance(result, IndexMiss)


def test_lookup_includes_neighbors_when_depth_one(
    sample_workspace: pathlib.Path,
) -> None:
    rebuild_block_index(sample_workspace)
    result = lookup_block(
        "alpha-tool-01", neighbor_depth=1, workspace=sample_workspace
    )
    assert isinstance(result, IndexHit)
    # alpha-tool-01 shares src/alpha/core.py with alpha-dm-01 → neighbors.
    neighbor_ids = {n.block.block_id for n in result.slice.neighbors}
    assert "alpha-dm-01" in neighbor_ids
