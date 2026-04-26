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
