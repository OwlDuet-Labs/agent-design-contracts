"""Tests for src/adc_harness/sandbox.py — Phase 2 paranoid sandbox.

Validates Parity for:
- adc-harness-core-tool-02       (SandboxedEnvironment)
- adc-harness-core-algo-03       (truncate_bottom)
- adc-harness-core-constraint-05 (Paranoid I/O)
"""
from __future__ import annotations

import os
import sys
import time

import pytest

from src.adc_harness.sandbox import (
    SandboxResult,
    SandboxedEnvironment,
    truncate_bottom,
)


# adc-harness-core-algo-03
def test_truncate_bottom_keeps_tail() -> None:
    payload = "x" * 5000
    truncated, did = truncate_bottom(payload, limit=2000)
    assert did is True
    assert truncated.startswith("[…truncated 3000 chars…]\n")
    # The tail (last 2000 chars) is preserved verbatim.
    assert truncated.endswith("x" * 2000)


def test_truncate_bottom_passthrough_under_limit() -> None:
    payload = "small output"
    truncated, did = truncate_bottom(payload, limit=2000)
    assert did is False
    assert truncated == payload


def test_truncate_bottom_passthrough_at_exact_limit() -> None:
    payload = "y" * 2000
    truncated, did = truncate_bottom(payload, limit=2000)
    assert did is False
    assert truncated == payload


# adc-harness-core-tool-02
def test_exit_code_propagated(tmp_path) -> None:
    sandbox = SandboxedEnvironment()
    result = sandbox.run([sys.executable, "-c", "import sys; sys.exit(7)"], cwd=str(tmp_path))
    assert isinstance(result, SandboxResult)
    assert result.exit_code == 7
    assert result.killed_for_stdin is False


def test_exit_zero_command(tmp_path) -> None:
    sandbox = SandboxedEnvironment()
    result = sandbox.run([sys.executable, "-c", "print('ok')"], cwd=str(tmp_path))
    assert result.exit_code == 0
    assert "ok" in result.output


def test_stdin_request_is_killed(tmp_path) -> None:
    """A child that does ``input()`` MUST not block; sandbox kills it within timeout.

    The PTY is wired so the child sees a TTY but its master fd never receives
    data; ``input()`` reads EOF (or, in some libc implementations, hangs until
    the wall-clock timeout fires). Either path produces a bounded outcome.
    """
    sandbox = SandboxedEnvironment(default_timeout_s=2)
    started = time.monotonic()
    result = sandbox.run(
        [sys.executable, "-c", "x = input('password: '); print('GOT', x)"],
        cwd=str(tmp_path),
        timeout_s=2,
    )
    elapsed = time.monotonic() - started
    # Either the child saw EOF and exited promptly, or the deadline killed it.
    # In both cases we are NOT blocked indefinitely.
    assert elapsed < 2 * 2 + 1, "sandbox blocked past 2*timeout"
    # The result is a typed SandboxResult either way.
    assert isinstance(result, SandboxResult)
    if result.killed_for_stdin:
        assert result.exit_code < 0  # signal-style negative exit code
    else:
        # EOF-on-stdin path: Python raised EOFError, child exits non-zero.
        assert result.exit_code != 0


def test_output_truncated_to_bottom_2000(tmp_path) -> None:
    """100KB stream truncates to last 2000 chars with the marker prefix."""
    sandbox = SandboxedEnvironment()
    # Print 100K x's. Use a single sys.stdout.write to keep the buffer simple.
    script = (
        "import sys\n"
        "sys.stdout.write('x' * 100000)\n"
        "sys.stdout.flush()\n"
    )
    result = sandbox.run([sys.executable, "-c", script], cwd=str(tmp_path))
    assert result.exit_code == 0
    assert result.truncated is True
    # The output begins with the truncation marker and ends with a tail of x's.
    assert result.output.startswith("[…truncated ")
    # Final 2000 chars are all x.
    assert result.output[-2000:] == "x" * 2000


def test_timeout_terminates_child(tmp_path) -> None:
    """A sleeping child is killed at the wall-clock deadline."""
    sandbox = SandboxedEnvironment()
    started = time.monotonic()
    result = sandbox.run(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        cwd=str(tmp_path),
        timeout_s=1,
    )
    elapsed = time.monotonic() - started
    # The deadline is 1s; the kill grace is ~2s; allow a generous slack.
    assert elapsed < 8.0, f"sandbox timeout-kill took too long: {elapsed:.2f}s"
    assert result.killed_for_stdin is True
    assert result.exit_code < 0


def test_empty_command_rejected(tmp_path) -> None:
    sandbox = SandboxedEnvironment()
    with pytest.raises(ValueError):
        sandbox.run([], cwd=str(tmp_path))


def test_unknown_executable_returns_127(tmp_path) -> None:
    """A binary that does not exist exits with the conventional 127."""
    sandbox = SandboxedEnvironment()
    result = sandbox.run(["definitely-not-a-real-command-xyzzy"], cwd=str(tmp_path))
    # The child path of pty.fork() raises FileNotFoundError and we exit 127.
    assert result.exit_code == 127


# -----------------------------------------------------------------------------
# Phase 8.5.1 Fix D — env propagation + secret scrubbing
# adc-harness-core-tool-02 / adc-harness-core-constraint-05
# -----------------------------------------------------------------------------


def test_path_inherited_to_child(tmp_path) -> None:
    """The sandbox child inherits PATH so ``which uv`` resolves.

    Phase 8.5.1 Fix D: the prior sandbox passed ``env=None`` to ``execvp``
    which inherited the full env. We now explicitly scrub-and-pass via
    ``execvpe``; PATH must still flow through or LLM-issued ``uv add ...``
    commands fail with "command not found".
    """
    import shutil as _shutil

    # Skip if uv isn't available in the test env (the bench's uv is at
    # /opt/homebrew/bin/uv on macOS; CI may not have it).
    if not _shutil.which("uv"):
        pytest.skip("uv not on PATH; cannot prove inheritance without it")

    sandbox = SandboxedEnvironment()
    result = sandbox.run(
        ["bash", "-c", "command -v uv && echo FOUND_UV"],
        cwd=str(tmp_path),
    )
    assert result.exit_code == 0, f"expected uv to resolve in child; got: {result.output!r}"
    assert "FOUND_UV" in result.output


def test_secrets_not_leaked_to_child(tmp_path, monkeypatch) -> None:
    """Secret-shaped env names MUST be filtered from the sandboxed child.

    Sets a fake ``ANTHROPIC_API_KEY`` in the parent and asserts the child
    cannot see it. Same for ``FAKE_API_KEY`` (suffix-matched).
    """
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-secret-001")
    monkeypatch.setenv("FAKE_API_KEY", "fake-secret-002")
    monkeypatch.setenv("MY_TOKEN", "tok-secret-003")
    monkeypatch.setenv("DB_PASSWORD", "pw-secret-004")
    # And a non-secret env var that MUST pass through.
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    monkeypatch.setenv("UV_LINK_MODE", "copy")

    sandbox = SandboxedEnvironment()
    # ``env`` lists everything; we grep for our markers.
    result = sandbox.run(
        [
            "bash",
            "-c",
            "env | grep -E '^(ANTHROPIC_API_KEY|FAKE_API_KEY|MY_TOKEN|DB_PASSWORD|LANG|UV_LINK_MODE)='",
        ],
        cwd=str(tmp_path),
    )
    output = result.output
    assert "ANTHROPIC_API_KEY=" not in output, "ANTHROPIC_API_KEY leaked to sandboxed child"
    assert "FAKE_API_KEY=" not in output, "FAKE_API_KEY (suffix-matched) leaked"
    assert "MY_TOKEN=" not in output, "MY_TOKEN (suffix-matched) leaked"
    assert "DB_PASSWORD=" not in output, "DB_PASSWORD (suffix-matched) leaked"
    # Non-secret env passes through.
    assert "LANG=en_US.UTF-8" in output, "LANG dropped (should pass through)"
    assert "UV_LINK_MODE=copy" in output, "UV_LINK_MODE dropped (uv-related, should pass through)"


def test_filter_env_for_child_unit() -> None:
    """Direct unit test on the env-filter (no subprocess overhead)."""
    from src.adc_harness.sandbox import _filter_env_for_child

    parent = {
        "PATH": "/usr/bin:/bin",
        "HOME": "/home/test",
        "ANTHROPIC_API_KEY": "sk-secret",
        "ANTHROPIC_ITERATE_BENCH_API_KEY": "sk-also-secret",
        "OPENAI_API_KEY": "sk-openai",
        "GITHUB_TOKEN": "ghp_secret",
        "MY_PASSWORD": "shhh",
        "SOME_SECRET": "hidden",
        "USER_CREDENTIALS": "creds",
        "UV_LINK_MODE": "copy",
        "LANG": "C.UTF-8",
    }
    out = _filter_env_for_child(parent)
    assert "PATH" in out and out["PATH"] == "/usr/bin:/bin"
    assert "HOME" in out
    assert "UV_LINK_MODE" in out
    assert "LANG" in out
    assert "ANTHROPIC_API_KEY" not in out
    assert "ANTHROPIC_ITERATE_BENCH_API_KEY" not in out
    assert "OPENAI_API_KEY" not in out
    assert "GITHUB_TOKEN" not in out
    assert "MY_PASSWORD" not in out
    assert "SOME_SECRET" not in out
    assert "USER_CREDENTIALS" not in out


def test_pytest_scoped_to_workspace_when_pyproject_present(tmp_path) -> None:
    """Phase 8.5.1 Fix C: pyproject's testpaths confines pytest to workspace.

    Build a workspace with its own ``tests/`` AND a sibling ``tests/``
    in the parent dir. With our pyproject.toml in place, pytest must
    only collect from the workspace's ``tests/``. Without it, pytest's
    rootdir auto-detection would walk up and collect both.

    Skipped if pytest isn't installed in the env (always present in dev,
    but defensive for CI).
    """
    import shutil as _shutil

    if not _shutil.which("pytest"):
        pytest.skip("pytest not on PATH for sandbox subprocess")

    # Parent-level tests dir (must NOT be collected).
    parent_tests = tmp_path / "tests"
    parent_tests.mkdir()
    (parent_tests / "__init__.py").write_text("")
    (parent_tests / "test_parent_should_not_collect.py").write_text(
        "def test_should_not_be_collected(): assert False, 'parent test was collected'\n"
    )

    # Workspace under parent.
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "pyproject.toml").write_text(
        '[project]\n'
        'name = "scope-test"\n'
        'version = "0.0.0"\n'
        'requires-python = ">=3.10"\n'
        'dependencies = []\n'
        '\n'
        '[tool.pytest.ini_options]\n'
        'testpaths = ["tests"]\n'
        'rootdir = "."\n'
    )
    ws_tests = workspace / "tests"
    ws_tests.mkdir()
    (ws_tests / "__init__.py").write_text("")
    (ws_tests / "test_ws_only.py").write_text(
        "def test_passes(): assert True\n"
    )

    sandbox = SandboxedEnvironment(default_timeout_s=60)
    result = sandbox.run(
        ["pytest", "--collect-only", "-q"],
        cwd=str(workspace),
    )
    # The parent's failing test must NOT appear in the collection.
    assert "test_parent_should_not_collect" not in result.output, (
        f"pytest leaked into parent tests/; output:\n{result.output}"
    )
    assert "test_ws_only" in result.output or "test_passes" in result.output, (
        f"pytest didn't find the workspace's own tests; output:\n{result.output}"
    )
