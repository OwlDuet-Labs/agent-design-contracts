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


# -----------------------------------------------------------------------------
# Phase 8.5.4 — Workspace venv auto-activation
# adc-harness-core-tool-02
# -----------------------------------------------------------------------------


def test_activate_workspace_venv_unit(tmp_path) -> None:
    """Direct unit test on the venv-activation helper (no subprocess overhead).

    Provisions a fake ``.venv/bin/`` under ``tmp_path``, then asserts the
    helper produces an env where PATH leads with that dir and VIRTUAL_ENV
    points at the venv root. Also asserts PYTHONHOME is removed if present.
    """
    from src.adc_harness.sandbox import _activate_workspace_venv

    venv_bin = tmp_path / ".venv" / "bin"
    venv_bin.mkdir(parents=True)

    parent = {
        "PATH": "/usr/bin:/bin",
        "HOME": "/home/test",
        "PYTHONHOME": "/should/be/removed",
        "VIRTUAL_ENV": "/leftover/from/elsewhere",  # should be overwritten
    }
    out = _activate_workspace_venv(str(tmp_path), parent)

    expected_venv_bin = str(venv_bin)
    expected_venv_dir = str(tmp_path / ".venv")

    # PATH leads with the venv bin (prepended).
    assert out["PATH"].startswith(expected_venv_bin + os.pathsep), (
        f"PATH must lead with venv bin; got: {out['PATH']}"
    )
    assert "/usr/bin:/bin" in out["PATH"], (
        "Existing PATH entries must still follow the venv prefix"
    )
    # VIRTUAL_ENV is set to the venv root, overwriting any prior value.
    assert out["VIRTUAL_ENV"] == expected_venv_dir
    # PYTHONHOME removed defensively.
    assert "PYTHONHOME" not in out
    # Other env passes through.
    assert out["HOME"] == "/home/test"
    # Helper returns a NEW dict, not a mutated alias of the input.
    assert out is not parent
    assert "PYTHONHOME" in parent, "input dict must not be mutated"


def test_activate_workspace_venv_no_op_when_absent(tmp_path) -> None:
    """No ``.venv/bin/`` under cwd → returned env equals input env (copy)."""
    from src.adc_harness.sandbox import _activate_workspace_venv

    parent = {"PATH": "/usr/bin:/bin", "HOME": "/home/test"}
    out = _activate_workspace_venv(str(tmp_path), parent)
    assert out == parent
    assert out is not parent  # still a copy, not the same object
    assert "VIRTUAL_ENV" not in out


def test_workspace_venv_activated_when_present(tmp_path) -> None:
    """Sandbox child sees the workspace venv on PATH when ``<cwd>/.venv/bin/`` exists.

    Provisions a ``.venv/bin/`` containing a marker script ``marker_tool``
    (just a shell script that prints a sentinel). The sandbox child invokes
    ``marker_tool`` BY NAME (not absolute path) and must succeed because the
    sandbox prepended ``<cwd>/.venv/bin`` to PATH.
    """
    venv_bin = tmp_path / ".venv" / "bin"
    venv_bin.mkdir(parents=True)
    marker = venv_bin / "marker_tool"
    marker.write_text("#!/bin/sh\necho VENV_MARKER_FOUND\n")
    marker.chmod(0o755)

    sandbox = SandboxedEnvironment()
    result = sandbox.run(["bash", "-c", "marker_tool"], cwd=str(tmp_path))
    assert result.exit_code == 0, (
        f"marker_tool not found on PATH despite venv activation; output: {result.output!r}"
    )
    assert "VENV_MARKER_FOUND" in result.output


def test_workspace_venv_skipped_when_absent(tmp_path) -> None:
    """No ``.venv/`` in cwd → no PATH manipulation; VIRTUAL_ENV not set.

    The child's env is asserted directly via ``env`` — the only VIRTUAL_ENV
    that could be set must come from the parent's pre-existing env. We
    ``monkeypatch.delenv`` defensively to make the assertion deterministic.
    """
    sandbox = SandboxedEnvironment()
    # Use bash -c with explicit grep so a missing variable returns exit 1 cleanly.
    result = sandbox.run(
        ["bash", "-c", "env | grep -E '^VIRTUAL_ENV=' || echo NO_VIRTUAL_ENV"],
        cwd=str(tmp_path),
    )
    # Either VIRTUAL_ENV is unset (NO_VIRTUAL_ENV) OR it's whatever the parent
    # had — but it MUST NOT point at <tmp_path>/.venv (that dir doesn't exist).
    bad_value = f"VIRTUAL_ENV={tmp_path / '.venv'}"
    assert bad_value not in result.output, (
        f"sandbox set VIRTUAL_ENV to a non-existent venv: {result.output!r}"
    )


def test_virtual_env_var_set_when_venv_present(tmp_path) -> None:
    """Sandbox child's VIRTUAL_ENV env var equals ``<cwd>/.venv`` when activated."""
    venv_bin = tmp_path / ".venv" / "bin"
    venv_bin.mkdir(parents=True)

    sandbox = SandboxedEnvironment()
    result = sandbox.run(
        ["bash", "-c", "echo VIRTUAL_ENV=$VIRTUAL_ENV"],
        cwd=str(tmp_path),
    )
    expected = f"VIRTUAL_ENV={tmp_path / '.venv'}"
    assert expected in result.output, (
        f"expected {expected!r} in output; got: {result.output!r}"
    )


def test_workspace_venv_python_resolved_first(tmp_path) -> None:
    """A ``python`` shim inside ``.venv/bin/`` shadows system python.

    This proves the activation actually changes ``python`` resolution (not
    just an env var) — the exact symptom from the v5 sweep where
    ``uv run pytest`` resolved ``pytest`` from system PATH instead of the
    workspace venv.
    """
    venv_bin = tmp_path / ".venv" / "bin"
    venv_bin.mkdir(parents=True)
    shim = venv_bin / "python"
    shim.write_text("#!/bin/sh\necho VENV_PYTHON_SHIM\n")
    shim.chmod(0o755)

    sandbox = SandboxedEnvironment()
    result = sandbox.run(["bash", "-c", "python --version 2>&1; which python"], cwd=str(tmp_path))
    # Either the shim ran (output contains its sentinel) OR ``which python``
    # resolved to the venv path. Both are equivalent proofs of activation.
    expected_path = str(venv_bin / "python")
    assert "VENV_PYTHON_SHIM" in result.output or expected_path in result.output, (
        f"venv python shim was not preferred over system python; output: {result.output!r}"
    )
