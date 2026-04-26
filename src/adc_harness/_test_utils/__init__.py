"""Internal test utilities for the harness.

These modules support test-only static checks (e.g., AST scans) and are not
part of the harness runtime API. They live under ``src/`` so that production
code can import them when invoked via ``MatchExhaustivenessChecker`` from
production tests, but are exempt from the "no test code under src" guideline
because the contract explicitly places them here.
"""
