"""Tests for the read-only bash semantic validator.

Validates Parity for:
- adc-harness-dispatcher-algo-02 (ReadOnlyBashSemantics)
- adc-harness-dispatcher-test-07 (ReadOnlyBash Composition Cases)

Tests are organized one-per-rule plus a parameterized ``test_composition_cases``
that exercises the canonical 8 rows from the contract's TestScenario table.
"""
from __future__ import annotations

import pathlib

import pytest

from src.adc_harness.dispatcher.bash_validator import (
    ValidationOutcome,
    validate_readonly_bash,
)
from src.adc_harness.dispatcher.readonly_bash import (
    DEFAULT_ALLOWLIST,
    DEFAULT_ENV_VAR_ALLOWLIST,
)


@pytest.fixture
def python_glob_fixture(tmp_path) -> pathlib.Path:
    """Create a directory containing ``*.py`` files for glob-expansion tests."""
    (tmp_path / "a.py").write_text("")
    (tmp_path / "b.py").write_text("")
    (tmp_path / "c.txt").write_text("")
    return tmp_path


# Rule 1: pipelines — all segments must be allowlisted.
def test_pipeline_all_segments_allowlisted_passes() -> None:
    out = validate_readonly_bash("git log --oneline | head -20")
    assert out.valid is True
    assert out.error == ""


def test_pipeline_one_segment_unallowlisted_rejected() -> None:
    out = validate_readonly_bash("git log | rm -rf /")
    assert out.valid is False
    assert "not allowlisted" in out.error


def test_pipeline_three_segments_all_allowlisted_passes() -> None:
    out = validate_readonly_bash("git log | grep foo | head -5")
    assert out.valid is True


# Rule 2: output redirects (banned).
def test_output_redirect_rejected() -> None:
    out = validate_readonly_bash("git log > /tmp/out")
    assert out.valid is False
    assert "redirect" in out.error


def test_append_output_redirect_rejected() -> None:
    out = validate_readonly_bash("git log >> /tmp/out")
    assert out.valid is False


# Rule 3: input redirect (allowed).
def test_input_redirect_allowed() -> None:
    """``cat < /etc/hostname`` style commands pass — they are read-only."""
    out = validate_readonly_bash("cat < /etc/hostname")
    assert out.valid is True


# Rule 4: command substitution (banned).
def test_command_substitution_rejected() -> None:
    out = validate_readonly_bash("cat $(echo .env)")
    assert out.valid is False
    assert "substitution" in out.error


def test_backtick_substitution_rejected() -> None:
    out = validate_readonly_bash("cat `echo .env`")
    assert out.valid is False
    assert "substitution" in out.error


def test_quoted_dollar_paren_allowed() -> None:
    """Inside single-quotes, ``$(`` is literal text and is NOT substitution."""
    out = validate_readonly_bash("cat 'literal_with_$(text)'")
    # The validator blanks single-quoted text before scanning for $(. So this
    # should NOT be rejected as substitution.
    # cat is allowlisted; argument is harmless.
    assert out.valid is True


# Rule 5: env var allowlist.
def test_allowlisted_env_var_allowed() -> None:
    out = validate_readonly_bash("cat $HOME/.config")
    assert out.valid is True


def test_unallowlisted_env_var_rejected() -> None:
    out = validate_readonly_bash("cat $SECRET_KEY")
    assert out.valid is False
    assert "SECRET_KEY" in out.error


def test_env_var_braces_allowlisted() -> None:
    out = validate_readonly_bash("cat ${HOME}/.config")
    assert out.valid is True


def test_env_var_braces_unallowlisted_rejected() -> None:
    out = validate_readonly_bash("cat ${SECRET_KEY}")
    assert out.valid is False
    assert "SECRET_KEY" in out.error


# Rule 6: sequential / background operators (banned).
def test_sequential_operator_rejected() -> None:
    out = validate_readonly_bash("ls && rm -rf /")
    assert out.valid is False
    assert "sequential" in out.error or "background" in out.error


def test_or_operator_rejected() -> None:
    out = validate_readonly_bash("ls || cat /etc/passwd")
    assert out.valid is False


def test_semicolon_rejected() -> None:
    out = validate_readonly_bash("ls; cat /etc/passwd")
    assert out.valid is False


def test_background_operator_rejected() -> None:
    out = validate_readonly_bash("ls &")
    assert out.valid is False


# Rule 7: globs (allowed; empty fails closed).
def test_glob_expansion_allowed(python_glob_fixture) -> None:
    out = validate_readonly_bash(
        "git log -- *.py", cwd=str(python_glob_fixture)
    )
    assert out.valid is True


def test_empty_glob_fails_closed(python_glob_fixture) -> None:
    out = validate_readonly_bash(
        "git log -- *.nonexistent", cwd=str(python_glob_fixture)
    )
    assert out.valid is False
    assert "empty glob" in out.error


# --- Custom allowlist support ---


def test_custom_allowlist_overrides_default() -> None:
    out = validate_readonly_bash("ls", allowlist=("git log",))
    assert out.valid is False  # ``ls`` no longer in allowlist


def test_custom_env_var_allowlist() -> None:
    out = validate_readonly_bash(
        "cat $MY_VAR", env_var_allowlist=("MY_VAR",)
    )
    assert out.valid is True


# --- Edge cases ---


def test_empty_command_rejected() -> None:
    out = validate_readonly_bash("   ")
    assert out.valid is False
    assert "empty" in out.error


def test_non_string_input_raises() -> None:
    with pytest.raises(TypeError):
        validate_readonly_bash(123)  # type: ignore[arg-type]


def test_outcome_is_frozen() -> None:
    out = ValidationOutcome(valid=True, error="")
    with pytest.raises((AttributeError, TypeError)):
        out.valid = False  # type: ignore[misc]


# --- Canonical TestScenario rows ---


# adc-harness-dispatcher-test-07
@pytest.mark.parametrize(
    "command, expected_valid, error_contains",
    [
        ("git log --oneline | head -20", True, ""),
        ("git log > /tmp/out", False, "redirect"),
        ("cat $(echo .env)", False, "substitution"),
        ("ls && rm -rf /", False, "sequential"),
        ("cat $HOME/.config", True, ""),
        ("echo $SECRET_KEY", False, ""),  # SECRET_KEY not allowlisted; echo unallowlisted
        ("git log -- *.py", True, ""),       # cwd has .py files (fixture below)
        ("git log -- *.nonexistent", False, "empty glob"),
    ],
)
def test_composition_cases(
    command: str,
    expected_valid: bool,
    error_contains: str,
    python_glob_fixture,
) -> None:
    out = validate_readonly_bash(command, cwd=str(python_glob_fixture))
    assert out.valid == expected_valid, (
        f"{command!r}: expected valid={expected_valid}, got {out!r}"
    )
    if error_contains:
        assert error_contains in out.error.lower() or error_contains in out.error
