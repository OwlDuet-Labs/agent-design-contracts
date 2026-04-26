"""Tests for the Analyst agent registration and tool envelope.

Validates Parity for:
- adc-harness-dispatcher-agent-02 (Analyst)
- adc-harness-dispatcher-cons-03  (Read-Only Analyst)

The Analyst's tool envelope is locked at registration time. These tests
exercise the registration discipline and the read-only invariants.
"""
from __future__ import annotations

import pathlib

import pytest

from src.adc_harness.dispatcher.analyst import (
    ANALYST_READONLY_TOOLSET,
    AnalystSession,
    AnalystToolRegistrationError,
    MUTATION_TOOLS,
    ReadOnlyBashRejection,
    read_dir,
    read_file,
    register_analyst,
    run_bash_readonly,
)
from src.adc_harness.sandbox import SandboxedEnvironment


# adc-harness-dispatcher-agent-02
def test_register_analyst_returns_session_with_readonly_tools() -> None:
    session = register_analyst()
    assert isinstance(session, AnalystSession)
    assert session.tools == ANALYST_READONLY_TOOLSET


def test_analyst_toolset_excludes_mutation_tools() -> None:
    """The Analyst toolset MUST NOT contain any known mutation tool."""
    session = register_analyst()
    for forbidden in MUTATION_TOOLS:
        assert forbidden not in session.tools, (
            f"Analyst toolset should never contain mutation tool {forbidden}"
        )


# adc-harness-dispatcher-cons-03
def test_register_analyst_rejects_mutation_tools() -> None:
    """Adapters that try to attach mutation tools at registration time are refused."""
    for forbidden in ("write_file", "git_commit", "invoke_adc_compiler"):
        with pytest.raises(AnalystToolRegistrationError):
            register_analyst(extra_tools=[forbidden])


def test_register_analyst_rejects_unknown_tools() -> None:
    """Even unknown tools are refused — the toolset is exactly the read-only set."""
    with pytest.raises(AnalystToolRegistrationError):
        register_analyst(extra_tools=["wave_a_magic_wand"])


def test_register_analyst_accepts_redundant_readonly_tools() -> None:
    """Passing a tool already in the read-only set is a no-op (no error)."""
    session = register_analyst(extra_tools=["read_file", "search_codebase"])
    assert session.tools == ANALYST_READONLY_TOOLSET


def test_analyst_toolset_immutable_after_registration() -> None:
    """Once constructed, the AnalystSession's tool envelope cannot grow."""
    session = register_analyst()
    with pytest.raises(AnalystToolRegistrationError):
        session.register_tool("write_file")
    with pytest.raises(AnalystToolRegistrationError):
        session.register_tool("invoke_adc_compiler")
    # Even allowed names raise — the envelope is locked.
    with pytest.raises(AnalystToolRegistrationError):
        session.register_tool("read_file")


def test_analyst_session_is_frozen() -> None:
    """``AnalystSession`` is a frozen dataclass — direct attribute writes raise."""
    session = register_analyst()
    with pytest.raises((AttributeError, TypeError)):
        session.tools = ()  # type: ignore[misc]


# adc-harness-dispatcher-agent-02: Analyst answers query without mutation
def test_analyst_run_bash_rejects_non_allowlisted_command(tmp_path) -> None:
    """A command outside the allowlist raises before any subprocess runs."""
    with pytest.raises(ReadOnlyBashRejection):
        run_bash_readonly("rm -rf /tmp/nonexistent_test", cwd=str(tmp_path))


def test_analyst_run_bash_accepts_allowlisted_command(tmp_path) -> None:
    """An allowlisted command ``ls`` runs through the sandbox."""
    # Create a fixture file so ``ls`` has output.
    (tmp_path / "x.txt").write_text("hi")
    sandbox = SandboxedEnvironment()
    result = run_bash_readonly("ls", sandbox=sandbox, cwd=str(tmp_path))
    assert result.exit_code == 0
    assert "x.txt" in result.output


def test_analyst_run_bash_real_subprocess_pipeline(tmp_path) -> None:
    """A real allowlisted pipeline (``cat | head``) executes via the sandbox."""
    target = tmp_path / "lines.txt"
    target.write_text("\n".join(f"line-{i}" for i in range(10)))
    sandbox = SandboxedEnvironment()
    result = run_bash_readonly(
        f"cat {target.as_posix()} | head -3",
        sandbox=sandbox,
        cwd=str(tmp_path),
    )
    assert result.exit_code == 0
    assert "line-0" in result.output
    assert "line-3" not in result.output


def test_analyst_read_file_returns_text(tmp_path) -> None:
    target = tmp_path / "hello.txt"
    target.write_text("hello, world")
    assert read_file(str(target)) == "hello, world"


def test_analyst_read_dir_lists_children(tmp_path) -> None:
    (tmp_path / "a.txt").write_text("")
    (tmp_path / "b.txt").write_text("")
    children = read_dir(str(tmp_path))
    assert "a.txt" in children
    assert "b.txt" in children


# adc-harness-dispatcher-agent-02: Analyst session terminates with user message
# (architectural: the analyst is a role-prompt + this Python helper; the
# helper exposes only read tools so the role's terminal output is
# necessarily user-directed text — no mutation primitives are reachable)
def test_analyst_terminates_with_user_message() -> None:
    """The Analyst's tool envelope contains zero handoff/mutation primitives.

    The role-prompt's terminal action can therefore only be a natural-language
    user-directed message. We assert this structurally by checking the
    envelope.
    """
    session = register_analyst()
    # ``handoff_to_agent`` MUST NOT be in the analyst toolset — the analyst
    # always terminates with a user message, never with a handoff.
    assert "handoff_to_agent" not in session.tools
    # No mutation primitives reachable.
    for tool in session.tools:
        assert tool not in MUTATION_TOOLS
