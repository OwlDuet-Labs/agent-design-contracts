"""Read-only bash allowlist constants.

Implements (constants for):
- ADC-IMPLEMENTS: adc-harness-dispatcher-cons-03 (Read-Only Analyst — bash subset)
- ADC-IMPLEMENTS: adc-harness-dispatcher-algo-02 (ReadOnlyBashSemantics — defaults)

The validator (`bash_validator.py`) consumes these tuples; concrete adapters
import them when registering the Analyst's tool envelope.
"""
from __future__ import annotations


# Allowlisted command head-tokens (one or two whitespace-separated tokens).
# Two-token heads (``git log``) are required to disambiguate from forbidden
# git subcommands (``git commit``, ``git checkout``, …). The validator
# consumes this tuple in order: the longest matching prefix wins.
DEFAULT_ALLOWLIST: tuple[str, ...] = (
    "git log",
    "git diff",
    "git show",
    "git status",
    "ls",
    "cat",
    "head",
    "tail",
    "grep",
    "rg",
    "find",
    "wc",
)

# Allowlisted environment variable names. The validator rejects any
# ``$VAR`` / ``${VAR}`` whose name is not in this tuple.
DEFAULT_ENV_VAR_ALLOWLIST: tuple[str, ...] = ("PATH", "HOME", "USER", "PWD")


__all__ = ["DEFAULT_ALLOWLIST", "DEFAULT_ENV_VAR_ALLOWLIST"]
