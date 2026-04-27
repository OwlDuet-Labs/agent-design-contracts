"""Paranoid I/O sandbox.

Implements:
- ADC-IMPLEMENTS: adc-harness-core-tool-02       (SandboxedEnvironment)
- ADC-IMPLEMENTS: adc-harness-core-algo-03       (truncate_bottom)
- ADC-IMPLEMENTS: adc-harness-core-constraint-05 (Paranoid I/O)

Subprocess discipline:
1. PTY-wrapped child so any blocking ``stdin`` request is intercepted, not waited on.
2. Strict wall-clock timeout enforced via ``select.select`` with deadline arithmetic;
   on expiry SIGTERM, then SIGKILL after a grace period.
3. Output is bottom-truncated to 2000 chars with a leading marker if dropped.
4. The parent's stdin is never passed through; output is never tee'd.
"""
from __future__ import annotations

import errno
import os
import pathlib
import pty
import select
import signal
import time
from dataclasses import dataclass
from typing import Sequence


_DEFAULT_TIMEOUT_S: int = 120
_TRUNCATION_LIMIT: int = 2000
_KILL_GRACE_S: float = 2.0
_READ_CHUNK: int = 4096

# -----------------------------------------------------------------------------
# Phase 8.5.1 Fix D — secret-scrubbing env filter for sandbox child processes.
# -----------------------------------------------------------------------------
# The sandbox runs LLM-issued bash commands. We MUST NOT propagate the
# harness's own LLM API key into those commands' env (the LLM should never see
# its own credentials in any tool output). PATH and uv-related env are
# explicitly preserved so ``uv run pytest`` works inside the sandboxed shell.
#
# Policy: deny-list shaped names (anything matching *_KEY / *_TOKEN /
# *_SECRET / *_PASSWORD / *_API_KEY suffixes), in addition to a small
# explicit known-bad list. Everything else passes through.

_SECRET_NAME_SUFFIXES: tuple[str, ...] = (
    "_KEY",
    "_TOKEN",
    "_SECRET",
    "_PASSWORD",
    "_PASSWD",
    "_API_KEY",
    "_CREDENTIALS",
    "_CREDENTIAL",
    "_PRIVATE_KEY",
)

_SECRET_NAME_EXACT: frozenset[str] = frozenset(
    {
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_ITERATE_BENCH_API_KEY",
        "OPENAI_API_KEY",
        "GOOGLE_API_KEY",
        "GEMINI_API_KEY",
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
        "GITHUB_TOKEN",
        "HF_TOKEN",
        "HUGGINGFACE_TOKEN",
    }
)


def _filter_env_for_child(parent_env: dict[str, str]) -> dict[str, str]:
    """Return a copy of ``parent_env`` with secret-shaped names removed.

    Phase 8.5.1 Fix D: previously the sandbox passed ``env=None`` to
    ``execvp``, which inherited the FULL parent env including
    ``ANTHROPIC_API_KEY``. The LLM-issued bash command (running under the
    sandbox) could see and echo the harness's own credentials. We scrub
    here. PATH, HOME, LANG, LC_*, UV_*, VIRTUAL_ENV all pass through —
    that's what ``uv add`` / ``uv run pytest`` need.
    """
    filtered: dict[str, str] = {}
    for name, value in parent_env.items():
        upper = name.upper()
        if upper in _SECRET_NAME_EXACT:
            continue
        if any(upper.endswith(suffix) for suffix in _SECRET_NAME_SUFFIXES):
            continue
        filtered[name] = value
    return filtered


# -----------------------------------------------------------------------------
# Phase 8.5.4 — Workspace venv auto-activation.
# -----------------------------------------------------------------------------
# When ``cwd`` contains a ``.venv/bin/`` directory, the sandbox prepends it to
# PATH and sets ``VIRTUAL_ENV=<cwd>/.venv`` in the child's env. This is the
# standard "activate the venv" semantic, applied as sandbox discipline rather
# than per-call wrapper boilerplate.
#
# Motivation (Phase 8.5 v5 sweep): the iterate-bench adapter pre-provisions
# ``workspace/.venv`` via ``uv venv && uv sync``. The LLM then ``uv add``'s
# packages into it. But the verifier's ``uv run pytest`` invocations and the
# worker's bash tool calls inherited PATH from the harness CLI's parent env,
# which did NOT include the workspace venv. ``uv run`` resolved entrypoints
# (e.g. ``pytest``) from system PATH (Python 3.14 globally) instead of the
# workspace venv (Python 3.12), causing ``ModuleNotFoundError: No module
# named 'bs4'`` even though ``uv add bs4`` had succeeded in turn 1.
#
# Auto-activation here fixes both the worker tool-call path and the verifier
# success_command path with a single code change. The harness layer remains
# Python-tooling-agnostic; auto-activation is keyed only on the well-known
# ``.venv/bin/`` directory layout convention shared by ``python -m venv``,
# ``uv venv``, and ``virtualenv``.

_VENV_DIR_NAME: str = ".venv"
_VENV_BIN_SUBDIR: str = "bin"  # POSIX; Windows uses "Scripts" but harness is Unix-only.


def _activate_workspace_venv(cwd: str, env: dict[str, str]) -> dict[str, str]:
    """Return a copy of ``env`` with workspace ``.venv`` activated, if present.

    When ``<cwd>/.venv/bin/`` exists:
      - PATH gets ``<cwd>/.venv/bin`` prepended (so ``python``, ``pytest``,
        and any other entrypoint resolves to the venv first).
      - ``VIRTUAL_ENV`` is set to ``<cwd>/.venv`` (the activation marker that
        ``uv run`` and other tools honor for venv selection).
      - ``PYTHONHOME`` is removed if present (defensive: PYTHONHOME overrides
        the venv's Python lookup and would defeat activation; the activation
        convention is "no PYTHONHOME inside a venv").

    No-op when ``.venv/bin/`` is absent — the returned dict is identical to
    the input (a copy, never the same object). This preserves the behavior
    for callers that have not provisioned a venv.

    Returns a NEW dict so the caller can mutate freely; never modifies the
    input.
    """
    activated = dict(env)
    venv_dir = pathlib.Path(cwd) / _VENV_DIR_NAME
    venv_bin = venv_dir / _VENV_BIN_SUBDIR
    if not venv_bin.is_dir():
        return activated
    venv_bin_str = str(venv_bin)
    venv_dir_str = str(venv_dir)
    # Prepend venv bin to PATH. Existing PATH wins for system tools the
    # venv hasn't installed (e.g. uv itself, git) — venv bin only shadows
    # entrypoints the venv actually contains.
    existing_path = activated.get("PATH", "")
    if existing_path:
        activated["PATH"] = f"{venv_bin_str}{os.pathsep}{existing_path}"
    else:
        activated["PATH"] = venv_bin_str
    activated["VIRTUAL_ENV"] = venv_dir_str
    # PYTHONHOME defeats venv activation; drop it.
    activated.pop("PYTHONHOME", None)
    return activated


# ADC-IMPLEMENTS: adc-harness-core-algo-03
def truncate_bottom(output: str, limit: int = _TRUNCATION_LIMIT) -> tuple[str, bool]:
    """Reduce ``output`` to at most ``limit`` characters from the bottom.

    Returns ``(truncated_output, did_truncate)``. When truncation occurs the
    returned text begins with ``[…truncated N chars…]\n`` followed by the last
    ``limit`` characters of the original. Mirrors the algorithm in contract 001.
    """
    if len(output) <= limit:
        return output, False
    dropped = len(output) - limit
    return f"[…truncated {dropped} chars…]\n" + output[-limit:], True


@dataclass(frozen=True, slots=True)
class SandboxResult:
    """Outcome of a single sandboxed subprocess invocation."""

    exit_code: int = 0
    output: str = ""
    truncated: bool = False
    killed_for_stdin: bool = False
    duration_s: float = 0.0


# ADC-IMPLEMENTS: adc-harness-core-tool-02
class SandboxedEnvironment:
    """Single I/O boundary for all subprocess execution.

    See ``[Tool: SandboxedEnvironment] <adc-harness-core-tool-02>`` for the
    contract. The implementation uses a real ``pty.openpty()`` master/slave
    pair so the child sees a TTY; the master is closed for write so any
    ``read()`` from the child's stdin returns immediately (intercepted).
    """

    def __init__(self, default_timeout_s: int = _DEFAULT_TIMEOUT_S) -> None:
        self.default_timeout_s = default_timeout_s

    def run(
        self,
        cmd: Sequence[str],
        cwd: str,
        timeout_s: int | None = None,
    ) -> SandboxResult:
        """Execute ``cmd`` in ``cwd`` under PTY discipline. Never raises."""
        if not cmd:
            raise ValueError("SandboxedEnvironment.run requires a non-empty cmd.")
        timeout = self.default_timeout_s if timeout_s is None else timeout_s
        return _run_under_pty(list(cmd), cwd, timeout)


def _run_under_pty(cmd: list[str], cwd: str, timeout_s: int) -> SandboxResult:
    """Spawn ``cmd`` under a PTY, intercept stdin, enforce timeout.

    The implementation uses ``pty.fork()`` so the child inherits a real TTY.
    The parent reads the master fd via ``select.select`` until the child exits
    or the wall-clock deadline expires.
    """
    started = time.monotonic()
    deadline = started + timeout_s

    # Pre-compute the scrubbed env BEFORE fork — fork inherits whatever the
    # parent built, so doing the dict scan parent-side is cheaper than
    # repeating it across child processes and keeps the post-fork window
    # async-signal-safe.
    # Phase 8.5.4: after scrubbing secrets, auto-activate any workspace venv
    # at ``<cwd>/.venv/`` so ``uv run pytest`` and tools the LLM ``uv
    # add``'d resolve from the venv rather than from system PATH.
    child_env = _activate_workspace_venv(
        cwd, _filter_env_for_child(dict(os.environ))
    )

    pid, master_fd = pty.fork()
    if pid == 0:
        # Child path: change to cwd, replace process image. Any failure here
        # is signaled via exit code 127.
        # Phase 8.5.1 Fix D: explicitly pass a scrubbed env so secrets do
        # not leak into LLM-issued bash commands.
        try:
            os.chdir(cwd)
            os.execvpe(cmd[0], cmd, child_env)
        except FileNotFoundError:
            os._exit(127)
        except Exception:
            os._exit(127)

    # Parent path. Close the slave's stdin write side by NOT writing to master.
    # Any ``read(0)`` from child's stdin will see EOF (intercepted, not waited on).
    output_chunks: list[bytes] = []
    killed_for_stdin = False
    exit_code: int = 0
    child_reaped = False
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                killed_for_stdin = _kill_child(pid)
                exit_code = -signal.SIGKILL
                # Drain whatever is left without blocking.
                _drain_nonblocking(master_fd, output_chunks)
                break
            try:
                rlist, _, _ = select.select([master_fd], [], [], min(remaining, 0.5))
            except (OSError, ValueError):
                rlist = []
            child_closed_pty = False
            if rlist:
                try:
                    chunk = os.read(master_fd, _READ_CHUNK)
                except OSError as exc:
                    # EIO on PTY signals child has closed its end.
                    if exc.errno in (errno.EIO,):
                        chunk = b""
                    else:
                        raise
                if not chunk:
                    child_closed_pty = True
                else:
                    output_chunks.append(chunk)
            # Reap the child without blocking. Loop again if still running.
            try:
                done_pid, status = os.waitpid(pid, os.WNOHANG)
            except ChildProcessError:
                # Already reaped or never existed; treat as exited.
                child_reaped = True
                break
            if done_pid == pid:
                exit_code = _decode_status(status)
                child_reaped = True
                # Drain anything still buffered now that the child exited.
                _drain_nonblocking(master_fd, output_chunks)
                break
            if child_closed_pty:
                # PTY closed but child not yet reaped — block briefly to reap it.
                try:
                    _, status = os.waitpid(pid, 0)
                except ChildProcessError:
                    child_reaped = True
                    break
                exit_code = _decode_status(status)
                child_reaped = True
                break
        # If we killed the child for timeout, ensure it is reaped.
        if killed_for_stdin and not child_reaped:
            try:
                os.waitpid(pid, 0)
            except ChildProcessError:
                pass
    finally:
        try:
            os.close(master_fd)
        except OSError:
            pass

    raw_output = b"".join(output_chunks).decode("utf-8", errors="replace")
    truncated_output, did_truncate = truncate_bottom(raw_output)
    duration = time.monotonic() - started
    return SandboxResult(
        exit_code=exit_code,
        output=truncated_output,
        truncated=did_truncate,
        killed_for_stdin=killed_for_stdin,
        duration_s=duration,
    )


def _kill_child(pid: int) -> bool:
    """SIGTERM, then SIGKILL after a grace. Returns True if a kill happened."""
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return False
    grace_deadline = time.monotonic() + _KILL_GRACE_S
    while time.monotonic() < grace_deadline:
        try:
            done_pid, _ = os.waitpid(pid, os.WNOHANG)
            if done_pid == pid:
                return True
        except ChildProcessError:
            return True
        time.sleep(0.05)
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        return True
    return True


def _drain_nonblocking(fd: int, chunks: list[bytes]) -> None:
    """Read everything currently available on ``fd`` without blocking."""
    while True:
        try:
            rlist, _, _ = select.select([fd], [], [], 0.0)
        except (OSError, ValueError):
            return
        if not rlist:
            return
        try:
            data = os.read(fd, _READ_CHUNK)
        except OSError:
            return
        if not data:
            return
        chunks.append(data)


def _decode_status(status: int) -> int:
    """Convert a ``waitpid`` status into a Python-style exit code."""
    if os.WIFEXITED(status):
        return os.WEXITSTATUS(status)
    if os.WIFSIGNALED(status):
        return -os.WTERMSIG(status)
    return -1


__all__ = [
    "SandboxResult",
    "SandboxedEnvironment",
    "truncate_bottom",
    "_filter_env_for_child",
    "_activate_workspace_venv",
]
