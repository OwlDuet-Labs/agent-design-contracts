"""Read-only bash semantic validator.

Implements:
- ADC-IMPLEMENTS: adc-harness-dispatcher-algo-02 (ReadOnlyBashSemantics)

Pure-function validator the Analyst's ``run_bash_readonly`` envelope MUST call
before invoking a child process. Returns a frozen ``ValidationOutcome`` that
declares whether the command is shaped correctly for read-only execution.

Composition rules implemented (each is a hard reject on violation):

    1. Pipelines (``|``)              — allowed; every segment must be allowlisted.
    2. Output redirects (``>``, ``>>``) — banned (filesystem mutation).
    3. Input redirect (``<``)         — allowed (read-only by definition).
    4. Command substitution           — banned (``$(...)`` and backticks).
    5. Env-var expansion              — restricted to ``DEFAULT_ENV_VAR_ALLOWLIST``.
    6. Sequential / background ops    — banned (``;``, ``&&``, ``||``, unquoted ``&``).
    7. Globs                          — allowed; empty expansion fails closed.

The validator is independent of the underlying shell. It operates by
walking the command string with a tiny quote-aware tokenizer; it does not
hand the string to ``/bin/sh -c``. Cross-platform behavior is therefore
deterministic.
"""
from __future__ import annotations

import glob
import os
import re
from dataclasses import dataclass
from typing import Iterable

from .readonly_bash import DEFAULT_ALLOWLIST, DEFAULT_ENV_VAR_ALLOWLIST


@dataclass(frozen=True, slots=True)
class ValidationOutcome:
    """Frozen verdict from ``validate_readonly_bash``."""

    valid: bool = False
    error: str = ""


# Public re-exports of the canonical allowlists for callers that don't want
# to depend on ``readonly_bash`` directly.
ALLOWLIST: tuple[str, ...] = DEFAULT_ALLOWLIST
ENV_VAR_ALLOWLIST: tuple[str, ...] = DEFAULT_ENV_VAR_ALLOWLIST


# --------------------------------------------------------------------------
# Quote-aware character walker
# --------------------------------------------------------------------------


def _iter_unquoted_chars(cmd: str) -> Iterable[tuple[int, str]]:
    """Yield ``(index, char)`` pairs for every UNquoted character in ``cmd``.

    Tracks single-quote, double-quote, and backslash-escape state. Backticks
    are NOT treated as quote characters here (they are command substitution
    and must be rejected by a separate rule).
    """
    in_single = False
    in_double = False
    i = 0
    while i < len(cmd):
        ch = cmd[i]
        if ch == "\\" and not in_single:
            # Escaped char — skip the next character regardless of what it is.
            i += 2
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            i += 1
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            i += 1
            continue
        if not in_single and not in_double:
            yield i, ch
        i += 1


def _unquoted_text(cmd: str) -> str:
    """Return ``cmd`` with quoted runs blanked out (whitespace placeholder).

    Useful for substring scans that must avoid matching characters inside
    quotes. Length is preserved so re/find offsets line up.
    """
    out = list(cmd)
    in_single = False
    in_double = False
    i = 0
    while i < len(out):
        ch = out[i]
        if ch == "\\" and not in_single:
            # Blank both the backslash and the escaped char (cannot trigger ops).
            if i + 1 < len(out):
                out[i] = " "
                out[i + 1] = " "
                i += 2
                continue
            out[i] = " "
            i += 1
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            out[i] = " "
            i += 1
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            out[i] = " "
            i += 1
            continue
        if in_single or in_double:
            out[i] = " "
        i += 1
    return "".join(out)


# --------------------------------------------------------------------------
# Substitution rejections (backticks and $(...) — rule 4)
# --------------------------------------------------------------------------


def _has_command_substitution(cmd: str) -> bool:
    """Return True if ``cmd`` contains an unquoted ``$(`` or backtick."""
    blanked = _unquoted_text(cmd)
    if "$(" in blanked:
        return True
    if "`" in blanked:
        return True
    return False


# --------------------------------------------------------------------------
# Sequential / background operator rejection (rule 6)
# --------------------------------------------------------------------------


def _has_sequential_or_background(cmd: str) -> bool:
    """Return True if any of ``;``, ``&&``, ``||``, or unquoted ``&`` appear."""
    blanked = _unquoted_text(cmd)
    if ";" in blanked:
        return True
    if "&&" in blanked:
        return True
    if "||" in blanked:
        return True
    # An unquoted ``&`` not followed/preceded by another ``&`` is background.
    # We already returned True for ``&&`` above; any remaining ``&`` is
    # background.
    if "&" in blanked.replace("&&", "  "):
        return True
    return False


# --------------------------------------------------------------------------
# Output redirect rejection (rule 2)
# --------------------------------------------------------------------------


def _has_output_redirect(cmd: str) -> bool:
    """Return True for any unquoted ``>`` (single or double)."""
    blanked = _unquoted_text(cmd)
    return ">" in blanked


# --------------------------------------------------------------------------
# Env-var expansion check (rule 5)
# --------------------------------------------------------------------------


_ENV_VAR_RE = re.compile(r"\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))")


def _extract_env_var_refs(cmd: str) -> tuple[str, ...]:
    """Return every env-var name referenced via ``$VAR`` or ``${VAR}`` in ``cmd``.

    Quoted runs are blanked first so ``"$HOME"`` and ``"${HOME}"`` are still
    counted (they DO expand inside double quotes — same as the shell). Only
    single-quoted occurrences are skipped, which is what the user intends.
    """
    # Single-quotes suppress expansion; double-quotes do not. Blank single-
    # quoted runs only.
    out = list(cmd)
    in_single = False
    in_double = False
    i = 0
    while i < len(out):
        ch = out[i]
        if ch == "\\" and not in_single:
            if i + 1 < len(out):
                out[i] = " "
                out[i + 1] = " "
                i += 2
                continue
            out[i] = " "
            i += 1
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            out[i] = " "
            i += 1
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            i += 1
            continue
        if in_single:
            out[i] = " "
        i += 1
    text = "".join(out)
    refs: list[str] = []
    for match in _ENV_VAR_RE.finditer(text):
        name = match.group(1) or match.group(2)
        refs.append(name)
    return tuple(refs)


# --------------------------------------------------------------------------
# Pipeline split + segment head-token resolution (rule 1 + allowlist)
# --------------------------------------------------------------------------


def _split_on_pipe(cmd: str) -> tuple[str, ...]:
    """Split ``cmd`` on UNquoted ``|`` characters.

    Returns the trimmed segments. ``||`` is reserved for the sequential-op
    rejection rule (rule 6) and is NOT pipeline-splittable.
    """
    segments: list[str] = []
    last = 0
    blanked = _unquoted_text(cmd)
    i = 0
    while i < len(blanked):
        ch = blanked[i]
        if ch == "|":
            # Skip ``||`` so it isn't treated as a pipe.
            if i + 1 < len(blanked) and blanked[i + 1] == "|":
                i += 2
                continue
            segments.append(cmd[last:i])
            last = i + 1
        i += 1
    segments.append(cmd[last:])
    return tuple(seg.strip() for seg in segments if seg.strip())


def _tokens(segment: str) -> tuple[str, ...]:
    """Tokenize a pipeline segment, respecting single/double quotes.

    Backslash-escape and quote handling matches POSIX-shell semantics
    closely enough for our allowlist purposes.
    """
    tokens: list[str] = []
    current: list[str] = []
    in_single = False
    in_double = False
    i = 0
    while i < len(segment):
        ch = segment[i]
        if ch == "\\" and not in_single:
            if i + 1 < len(segment):
                current.append(segment[i + 1])
                i += 2
                continue
            i += 1
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            i += 1
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            i += 1
            continue
        if not in_single and not in_double and ch.isspace():
            if current:
                tokens.append("".join(current))
                current = []
            i += 1
            continue
        current.append(ch)
        i += 1
    if current:
        tokens.append("".join(current))
    return tuple(tokens)


def _resolve_head(tokens: tuple[str, ...], allowlist: tuple[str, ...]) -> str:
    """Return the longest allowlisted head-token prefix in ``tokens``.

    Two-token heads (``"git log"``) take priority over one-token heads
    (the bare ``"git"`` is NOT allowlisted, only specific subcommands).
    Returns ``""`` if no head is allowlisted.
    """
    if not tokens:
        return ""
    # Try two-token, then one-token.
    if len(tokens) >= 2:
        candidate2 = f"{tokens[0]} {tokens[1]}"
        if candidate2 in allowlist:
            return candidate2
    if tokens[0] in allowlist:
        return tokens[0]
    return ""


# --------------------------------------------------------------------------
# Glob handling (rule 7)
# --------------------------------------------------------------------------


_GLOB_CHARS = set("*?[")


def _has_glob(token: str) -> bool:
    """Return True if ``token`` contains an unquoted glob character."""
    in_single = False
    in_double = False
    i = 0
    while i < len(token):
        ch = token[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            i += 1
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            i += 1
            continue
        if not in_single and not in_double and ch in _GLOB_CHARS:
            return True
        i += 1
    return False


def _strip_quotes(token: str) -> str:
    """Remove enclosing quotes from a token (for glob expansion input)."""
    out: list[str] = []
    in_single = False
    in_double = False
    i = 0
    while i < len(token):
        ch = token[i]
        if ch == "\\" and not in_single:
            if i + 1 < len(token):
                out.append(token[i + 1])
                i += 2
                continue
            i += 1
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            i += 1
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _expand_glob(token: str, cwd: str) -> tuple[str, ...]:
    """Best-effort glob expansion against ``cwd``. Returns matched paths."""
    pattern = _strip_quotes(token)
    if os.path.isabs(pattern):
        matches = glob.glob(pattern)
    else:
        matches = glob.glob(os.path.join(cwd, pattern))
    return tuple(matches)


# --------------------------------------------------------------------------
# Main entry point
# --------------------------------------------------------------------------


# ADC-IMPLEMENTS: adc-harness-dispatcher-algo-02
def validate_readonly_bash(
    cmd: str,
    *,
    allowlist: tuple[str, ...] = DEFAULT_ALLOWLIST,
    env_var_allowlist: tuple[str, ...] = DEFAULT_ENV_VAR_ALLOWLIST,
    cwd: str = ".",
) -> ValidationOutcome:
    """Validate ``cmd`` against the read-only bash composition rules.

    See module docstring for the rule list. The function never raises on
    user input — every rule violation surfaces as a frozen
    ``ValidationOutcome(valid=False, error=...)``. Only programmer errors
    (e.g., a non-string ``cmd``) raise.
    """
    if not isinstance(cmd, str):
        raise TypeError(
            f"validate_readonly_bash: cmd must be str; got {type(cmd).__name__}"
        )
    if not cmd.strip():
        return ValidationOutcome(valid=False, error="empty command")

    # Rule 4: command substitution.
    if _has_command_substitution(cmd):
        return ValidationOutcome(valid=False, error="command substitution forbidden")

    # Rule 6: sequential / background operators.
    if _has_sequential_or_background(cmd):
        return ValidationOutcome(
            valid=False, error="sequential/background operators forbidden"
        )

    # Rule 2: output redirect.
    if _has_output_redirect(cmd):
        return ValidationOutcome(valid=False, error="output redirect forbidden")

    # Rule 5: env-var allowlist.
    for var in _extract_env_var_refs(cmd):
        if var not in env_var_allowlist:
            return ValidationOutcome(
                valid=False, error=f"env var ${var} not allowlisted"
            )

    # Rule 1: pipeline split + per-segment head-token allowlist.
    segments = _split_on_pipe(cmd)
    if not segments:
        return ValidationOutcome(valid=False, error="empty command")
    for segment in segments:
        tokens = _tokens(segment)
        if not tokens:
            return ValidationOutcome(valid=False, error="empty pipeline segment")
        head = _resolve_head(tokens, allowlist)
        if not head:
            displayed = " ".join(tokens[:2]) if len(tokens) >= 2 else tokens[0]
            return ValidationOutcome(
                valid=False, error=f"command head not allowlisted: {displayed}"
            )

    # Rule 7: glob expansion fail-closed.
    for segment in segments:
        for token in _tokens(segment):
            if not _has_glob(token):
                continue
            if _expand_glob(token, cwd) == ():
                return ValidationOutcome(valid=False, error="empty glob expansion")

    return ValidationOutcome(valid=True, error="")


__all__ = [
    "ALLOWLIST",
    "ENV_VAR_ALLOWLIST",
    "ValidationOutcome",
    "validate_readonly_bash",
]
