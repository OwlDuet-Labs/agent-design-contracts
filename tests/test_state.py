"""Tests for src/adc_harness/state.py — Phase 3 linear workspace.

Validates Parity for:
- adc-harness-core-tool-03       (WorkspaceManager)
- adc-harness-core-algo-01       (Snapshot Semantics)
- adc-harness-core-algo-02       (Rollback Semantics)
- adc-harness-core-constraint-04 (Linear Workspace)

These tests use real git operations in tmp_path per the roadmap's "no mocks
for git or subprocess in core tests" rule.
"""
from __future__ import annotations

import os
import subprocess

import pytest

from src.adc_harness.sandbox import SandboxedEnvironment
from src.adc_harness.state import (
    WorkspaceCorruptedError,
    WorkspaceManager,
    compute_workspace_hash,
)


def _git(*args: str, cwd: str) -> subprocess.CompletedProcess:
    """Helper to run plain git commands in tests (real git, no mocks)."""
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )


def _init_repo(path) -> WorkspaceManager:
    cwd = str(path)
    _git("init", "-b", "main", cwd=cwd)
    _git("config", "user.email", "test@example.com", cwd=cwd)
    _git("config", "user.name", "Test", cwd=cwd)
    _git("config", "commit.gpgsign", "false", cwd=cwd)
    (path / "seed.txt").write_text("seed content\n")
    _git("add", "seed.txt", cwd=cwd)
    _git("commit", "-m", "seed commit", cwd=cwd)
    return WorkspaceManager(repo_root=cwd, sandbox=SandboxedEnvironment())


# adc-harness-core-algo-01
def test_snapshot_returns_head_sha(tmp_path) -> None:
    workspace = _init_repo(tmp_path)
    sha = workspace.snapshot()
    expected = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=str(tmp_path), capture_output=True, text=True
    ).stdout.strip()
    assert sha == expected
    assert len(sha) == 40  # full git SHA


def test_snapshot_is_pure(tmp_path) -> None:
    """Calling snapshot twice yields the same SHA and does not mutate the tree."""
    workspace = _init_repo(tmp_path)
    sha_a = workspace.snapshot()
    # status must be clean.
    porcelain = subprocess.run(
        ["git", "status", "--porcelain"], cwd=str(tmp_path), capture_output=True, text=True
    ).stdout.strip()
    assert porcelain == ""
    sha_b = workspace.snapshot()
    assert sha_a == sha_b


# adc-harness-core-algo-02
def test_rollback_restores_clean_tree(tmp_path) -> None:
    workspace = _init_repo(tmp_path)
    sha = workspace.snapshot()
    # Modify a tracked file.
    (tmp_path / "seed.txt").write_text("MUTATED\n")
    # Confirm the working tree is dirty.
    porcelain = subprocess.run(
        ["git", "status", "--porcelain"], cwd=str(tmp_path), capture_output=True, text=True
    ).stdout.strip()
    assert porcelain  # non-empty before rollback
    workspace.rollback(sha)
    # Tree is now clean and matches sha.
    porcelain_after = subprocess.run(
        ["git", "status", "--porcelain"], cwd=str(tmp_path), capture_output=True, text=True
    ).stdout.strip()
    assert porcelain_after == ""
    assert (tmp_path / "seed.txt").read_text() == "seed content\n"


def test_rollback_clears_untracked_files(tmp_path) -> None:
    workspace = _init_repo(tmp_path)
    sha = workspace.snapshot()
    # Add an untracked file. git reset --hard alone leaves these in place;
    # rollback must also run git clean -fd.
    (tmp_path / "untracked.txt").write_text("garbage\n")
    workspace.rollback(sha)
    assert not (tmp_path / "untracked.txt").exists()
    porcelain = subprocess.run(
        ["git", "status", "--porcelain"], cwd=str(tmp_path), capture_output=True, text=True
    ).stdout.strip()
    assert porcelain == ""


def test_rollback_is_atomic(tmp_path) -> None:
    """Round-trip: snapshot, mutate + add untracked, rollback ⇒ porcelain empty."""
    workspace = _init_repo(tmp_path)
    sha = workspace.snapshot()
    (tmp_path / "seed.txt").write_text("changed\n")
    (tmp_path / "extra.txt").write_text("new\n")
    workspace.rollback(sha)
    porcelain = subprocess.run(
        ["git", "status", "--porcelain"], cwd=str(tmp_path), capture_output=True, text=True
    ).stdout.strip()
    assert porcelain == ""
    head_after = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=str(tmp_path), capture_output=True, text=True
    ).stdout.strip()
    assert head_after == sha


def test_rollback_to_unknown_sha_raises(tmp_path) -> None:
    workspace = _init_repo(tmp_path)
    bogus = "0" * 40
    with pytest.raises(WorkspaceCorruptedError):
        workspace.rollback(bogus)


def test_rollback_empty_sha_raises(tmp_path) -> None:
    workspace = _init_repo(tmp_path)
    with pytest.raises(WorkspaceCorruptedError):
        workspace.rollback("")


# adc-harness-core-tool-03 commit
def test_commit_advances_head(tmp_path) -> None:
    workspace = _init_repo(tmp_path)
    sha_before = workspace.snapshot()
    (tmp_path / "newfile.txt").write_text("new content\n")
    sha_after = workspace.commit("adc-harness: test commit")
    assert sha_after != sha_before
    # The HEAD now contains newfile.txt.
    assert (tmp_path / "newfile.txt").exists()
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=str(tmp_path), capture_output=True, text=True
    ).stdout.strip()
    assert head == sha_after


def test_commit_with_no_changes_returns_head(tmp_path) -> None:
    workspace = _init_repo(tmp_path)
    sha_before = workspace.snapshot()
    sha_after = workspace.commit("adc-harness: empty step")
    assert sha_after == sha_before


def test_commit_empty_message_raises(tmp_path) -> None:
    workspace = _init_repo(tmp_path)
    with pytest.raises(WorkspaceCorruptedError):
        workspace.commit("")


# -----------------------------------------------------------------------------
# Phase 8.5.2 — compute_workspace_hash
# adc-harness-runtime-algo-01 (companion to detect_thrashing two-signal AND)
# -----------------------------------------------------------------------------


def test_compute_workspace_hash_stable_when_unchanged(tmp_path) -> None:
    """Two successive hash computations on an unmodified tree return the same SHA.

    On a clean tree, the SHA-256 digest is computed from HEAD SHA + an
    empty porcelain output → deterministic across calls.
    """
    workspace = _init_repo(tmp_path)
    h1 = compute_workspace_hash(workspace.repo_root, workspace.sandbox)
    h2 = compute_workspace_hash(workspace.repo_root, workspace.sandbox)
    assert h1 == h2
    assert h1  # non-empty


def test_compute_workspace_hash_changes_on_file_write(tmp_path) -> None:
    """Writing a new (untracked) file changes the workspace hash.

    The chosen mechanism (porcelain + per-file hash-object) sees untracked
    files via ``-uall``; a fresh write yields a distinct content signature
    in the digest.
    """
    workspace = _init_repo(tmp_path)
    h_before = compute_workspace_hash(workspace.repo_root, workspace.sandbox)
    (tmp_path / "new_file.txt").write_text("fresh content\n")
    h_after = compute_workspace_hash(workspace.repo_root, workspace.sandbox)
    assert h_before != h_after
    assert h_after  # non-empty
    # Cleaning up the file restores the prior hash (clean tree again).
    (tmp_path / "new_file.txt").unlink()
    h_restored = compute_workspace_hash(workspace.repo_root, workspace.sandbox)
    assert h_restored == h_before


def test_compute_workspace_hash_changes_on_modification(tmp_path) -> None:
    """Modifying a tracked file changes the workspace hash."""
    workspace = _init_repo(tmp_path)
    h_before = compute_workspace_hash(workspace.repo_root, workspace.sandbox)
    (tmp_path / "seed.txt").write_text("MODIFIED CONTENT\n")
    h_after = compute_workspace_hash(workspace.repo_root, workspace.sandbox)
    assert h_before != h_after


def test_compute_workspace_hash_changes_on_content_only_edit(tmp_path) -> None:
    """Same filename, different content → different hash.

    Catches the failure mode where porcelain alone (just status codes +
    paths) would collide because the path didn't change. The per-file
    hash-object step ensures content is part of the digest.
    """
    workspace = _init_repo(tmp_path)
    new_path = tmp_path / "edit_me.txt"
    new_path.write_text("version-1\n")
    h_v1 = compute_workspace_hash(workspace.repo_root, workspace.sandbox)
    new_path.write_text("version-2\n")
    h_v2 = compute_workspace_hash(workspace.repo_root, workspace.sandbox)
    assert h_v1 != h_v2


def test_compute_workspace_hash_returns_empty_on_non_repo(tmp_path) -> None:
    """A non-git directory yields empty string, not an exception.

    The detector treats empty as 'unknown' and degrades gracefully — that
    is the documented failure mode for this observability primitive.
    """
    non_repo = tmp_path / "not-a-repo"
    non_repo.mkdir()
    h = compute_workspace_hash(str(non_repo), SandboxedEnvironment())
    assert h == ""
