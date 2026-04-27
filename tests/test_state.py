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
    compute_workspace_minhash,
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


# -----------------------------------------------------------------------------
# Phase 8.5.6 — compute_workspace_minhash
# adc-harness-runtime-algo-01 (companion to detect_thrashing four-signal AND)
# -----------------------------------------------------------------------------


def test_compute_workspace_minhash_empty_returns_empty(tmp_path) -> None:
    """An empty workspace (no .py files) returns an empty MinHash.

    Per datasketch semantics, an empty MinHash compared against another empty
    MinHash returns Jaccard 1.0 — but this is the harness's expected behavior:
    "no Python content yet" turn-over-turn maps to 1.0 (no novelty), and the
    detector's other signals (errors, write counter) provide the actual gating.
    """
    mh = compute_workspace_minhash(tmp_path)
    # No .update calls happened → permutations are at initial state.
    assert mh.jaccard(mh) == 1.0  # idempotent self-jaccard
    other = compute_workspace_minhash(tmp_path)
    assert mh.jaccard(other) == 1.0  # two empty workspaces overlap totally


def test_compute_workspace_minhash_identical_files_jaccard_one(tmp_path) -> None:
    """Two workspaces with identical .py file content produce Jaccard ~1.0."""
    src_a = tmp_path / "a"
    src_b = tmp_path / "b"
    src_a.mkdir()
    src_b.mkdir()
    content = "def foo():\n    return 42\n\nclass Bar:\n    pass\n"
    (src_a / "module.py").write_text(content)
    (src_b / "module.py").write_text(content)
    mh_a = compute_workspace_minhash(src_a)
    mh_b = compute_workspace_minhash(src_b)
    # Identical line shingles → Jaccard 1.0 (within MinHash estimation noise).
    assert mh_a.jaccard(mh_b) >= 0.99


def test_compute_workspace_minhash_disjoint_files_jaccard_zero(tmp_path) -> None:
    """Two workspaces whose .py files share no lines produce Jaccard ~0.0."""
    src_a = tmp_path / "a"
    src_b = tmp_path / "b"
    src_a.mkdir()
    src_b.mkdir()
    (src_a / "alpha.py").write_text(
        "import alpha\nimport beta\nimport gamma\n"
        "def alpha_func_one():\n    return 1\n"
        "def alpha_func_two():\n    return 2\n"
    )
    (src_b / "omega.py").write_text(
        "import zeta\nimport eta\nimport theta\n"
        "def omega_func_one():\n    return 100\n"
        "def omega_func_two():\n    return 200\n"
    )
    mh_a = compute_workspace_minhash(src_a)
    mh_b = compute_workspace_minhash(src_b)
    # Totally disjoint line content → Jaccard at or near 0.0
    # (MinHash with num_perm=128 has ~0.07 estimation error).
    assert mh_a.jaccard(mh_b) <= 0.1


def test_compute_workspace_minhash_excludes_venv_and_git(tmp_path) -> None:
    """Files inside excluded directories (.venv, .git, __pycache__, .adc) MUST be ignored.

    Otherwise the signature would be dominated by environment / VCS internals
    and would never differ across turns in a real harness run.
    """
    # Real .py file at workspace root.
    (tmp_path / "real_module.py").write_text("x = 1\n")

    # Garbage in excluded dirs that must NOT contribute.
    for excluded in (".venv", ".git", "__pycache__", ".adc"):
        ed = tmp_path / excluded
        ed.mkdir()
        (ed / "noise.py").write_text(
            "# very-distinctive-line-that-must-not-appear\n" * 20
        )

    mh_with_excluded = compute_workspace_minhash(tmp_path)

    # Compare against a clean workspace with only the real file.
    clean_path = tmp_path / "clean_dir"
    clean_path.mkdir()
    (clean_path / "real_module.py").write_text("x = 1\n")
    mh_clean = compute_workspace_minhash(clean_path)

    # Excluded dirs are ignored → both MinHashes see only `x = 1` → Jaccard ~1.0.
    assert mh_with_excluded.jaccard(mh_clean) >= 0.99


def test_compute_workspace_minhash_partial_overlap_intermediate_jaccard(
    tmp_path,
) -> None:
    """A workspace that shares half its lines with another produces an intermediate Jaccard.

    Concretely: workspace A has lines [L1..L10]; workspace B has lines [L1..L5, M1..M5].
    Half the line shingles overlap → Jaccard around 0.33 (5 common / 15 union).
    The exact value depends on MinHash estimation noise; assert it's in the
    productive-iteration band: clearly between 0.1 and 0.7.
    """
    src_a = tmp_path / "a"
    src_b = tmp_path / "b"
    src_a.mkdir()
    src_b.mkdir()
    common = "\n".join(f"line_{i} = {i}" for i in range(1, 6))  # L1..L5
    a_only = "\n".join(f"alpha_extra_{i} = {i}" for i in range(1, 6))  # L6..L10 in A
    b_only = "\n".join(f"beta_extra_{i} = {i}" for i in range(1, 6))   # M1..M5 in B
    (src_a / "x.py").write_text(common + "\n" + a_only + "\n")
    (src_b / "x.py").write_text(common + "\n" + b_only + "\n")
    mh_a = compute_workspace_minhash(src_a)
    mh_b = compute_workspace_minhash(src_b)
    j = mh_a.jaccard(mh_b)
    # Expected Jaccard: 5 / 15 = 0.333. Allow generous noise band given
    # num_perm=128's estimation error.
    assert 0.1 < j < 0.7, (
        f"partial-overlap Jaccard out of band [0.1, 0.7]: got {j}"
    )
