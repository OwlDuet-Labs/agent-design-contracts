"""Static enforcement of match-exhaustiveness on ``IndexLookupResult``.

Implements:
- TestScenario adc-harness-blockindex-test-07

Validates that ``MatchExhaustivenessChecker`` (Phase 7) covers the
``IndexLookupResult`` Coproduct via its default ``variant_registry``, and that:

- Every match-statement in ``src/adc_harness/worker.py`` and
  ``src/adc_harness/runtime.py`` over an ``IndexLookupResult`` subject is
  exhaustive (or absent — both are valid).
- The integration tests' own match-statements over ``IndexLookupResult``
  are exhaustive.
- A negative-case fixture deliberately missing one variant produces a
  non-empty violation list including the missing variant.
- A non-raising ``case _:`` over an ``IndexLookupResult`` is flagged.
"""
from __future__ import annotations

import pathlib
import textwrap

from src.adc_harness._test_utils.match_check import (
    DEFAULT_VARIANT_REGISTRY,
    check_match_exhaustiveness,
)


def test_default_registry_includes_index_lookup_result() -> None:
    assert "IndexLookupResult" in DEFAULT_VARIANT_REGISTRY
    assert DEFAULT_VARIANT_REGISTRY["IndexLookupResult"] == (
        "IndexHit",
        "IndexMiss",
        "IndexStale",
    )


def test_match_exhaustiveness_on_index_lookup_result() -> None:
    """Worker and runtime must not contain a non-exhaustive match over IndexLookupResult."""
    repo_root = pathlib.Path(__file__).resolve().parents[2]
    candidates = [
        repo_root / "src" / "adc_harness" / "worker.py",
        repo_root / "src" / "adc_harness" / "runtime.py",
    ]
    for path in candidates:
        violations = check_match_exhaustiveness(path, sum_type="IndexLookupResult")
        # Empty list is the contract-required pass criterion.
        assert violations == [], (
            f"non-exhaustive IndexLookupResult match in {path}: {violations}"
        )


def test_integration_tests_match_exhaustiveness() -> None:
    """The integration tests in this package use match-statements explicitly.

    They must themselves be exhaustive — the test file is part of the
    contract's static-discipline surface.
    """
    integration = (
        pathlib.Path(__file__).resolve().parent / "test_integration.py"
    )
    violations = check_match_exhaustiveness(
        integration, sum_type="IndexLookupResult"
    )
    assert violations == [], violations


def test_negative_case_missing_variant_flagged(tmp_path: pathlib.Path) -> None:
    """A deliberately incomplete match must produce a violation."""
    fixture = tmp_path / "incomplete.py"
    fixture.write_text(
        textwrap.dedent(
            """\
            from src.adc_harness.block_index.models import IndexLookupResult, IndexHit, IndexMiss

            def handle(result: IndexLookupResult) -> str:
                match result:
                    case IndexHit():
                        return "hit"
                    case IndexMiss():
                        return "miss"
            """
        )
    )
    violations = check_match_exhaustiveness(fixture, sum_type="IndexLookupResult")
    assert violations, "expected at least one violation"
    missing = set()
    for v in violations:
        missing.update(v.missing_variants)
    # IndexStale is not handled.
    assert "IndexStale" in missing


def test_non_raising_wildcard_flagged(tmp_path: pathlib.Path) -> None:
    """A non-raising ``case _:`` is forbidden by [Constraint: Coproducts Only]."""
    fixture = tmp_path / "wildcard.py"
    fixture.write_text(
        textwrap.dedent(
            """\
            from src.adc_harness.block_index.models import IndexLookupResult, IndexHit

            def handle(result: IndexLookupResult) -> str:
                match result:
                    case IndexHit():
                        return "hit"
                    case _:
                        return "anything"  # silent absorber — forbidden
            """
        )
    )
    violations = check_match_exhaustiveness(fixture, sum_type="IndexLookupResult")
    assert violations, "non-raising wildcard must be flagged"


def test_raising_wildcard_accepted(tmp_path: pathlib.Path) -> None:
    """A raising ``case _:`` is treated as a defensive guard, not a silent absorber."""
    fixture = tmp_path / "wildcard_raise.py"
    fixture.write_text(
        textwrap.dedent(
            """\
            from src.adc_harness.block_index.models import IndexLookupResult, IndexHit

            def handle(result: IndexLookupResult) -> str:
                match result:
                    case IndexHit():
                        return "hit"
                    case _:
                        raise TypeError("unreachable")
            """
        )
    )
    violations = check_match_exhaustiveness(fixture, sum_type="IndexLookupResult")
    assert violations == []
