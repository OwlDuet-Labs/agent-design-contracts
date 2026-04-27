"""Static match-exhaustiveness checks for the TraceEvent Coproduct.

Validates Parity for:
- adc-harness-tracing-test-05 (Match Exhaustiveness on TraceEvent)
"""
from __future__ import annotations

import pathlib
import textwrap

import pytest

from src.adc_harness._test_utils.match_check import (
    DEFAULT_VARIANT_REGISTRY,
    check_match_exhaustiveness,
)


# adc-harness-tracing-test-05
def test_default_registry_has_trace_event() -> None:
    """The default registry knows about TraceEvent's 10 variants.

    Phase 8.5.2: the cardinality grew from 9 to 10 with the addition of
    ``WorkspaceUnchanged`` (companion to the two-signal thrashing detector).
    """
    assert "TraceEvent" in DEFAULT_VARIANT_REGISTRY
    expected = {
        "BlockStarted", "BlockEnded", "TurnStarted", "TurnEnded",
        "ToolCalled", "ToolReturned", "ThrashingDetected", "RollbackPerformed",
        "WorkspaceUnchanged", "LLMUsage",
    }
    assert set(DEFAULT_VARIANT_REGISTRY["TraceEvent"]) == expected


def test_match_exhaustiveness_on_trace_event() -> None:
    """summary.py's match over TraceEvent is exhaustive."""
    summary_path = pathlib.Path("src/adc_harness/tracing/summary.py")
    violations = check_match_exhaustiveness(summary_path, sum_type="TraceEvent")
    assert violations == [], f"unexpected match violations: {violations}"


def test_negative_case_incomplete_match_yields_violation(tmp_path: pathlib.Path) -> None:
    """A deliberately incomplete match over TraceEvent is flagged."""
    src = tmp_path / "incomplete.py"
    src.write_text(textwrap.dedent('''
        from src.adc_harness.tracing.events import TraceEvent, BlockStarted

        def consume(event: TraceEvent) -> None:
            match event:
                case BlockStarted():
                    print("started")
                # MISSING: every other variant.
    '''))
    violations = check_match_exhaustiveness(src, sum_type="TraceEvent")
    assert len(violations) >= 1
    missing = set(violations[0].missing_variants)
    # All non-BlockStarted variants should be flagged.
    assert "BlockEnded" in missing
    assert "LLMUsage" in missing


def test_negative_case_non_raising_wildcard_yields_violation(
    tmp_path: pathlib.Path,
) -> None:
    """A ``case _:`` that doesn't raise is forbidden over TraceEvent."""
    src = tmp_path / "wildcard.py"
    src.write_text(textwrap.dedent('''
        from src.adc_harness.tracing.events import TraceEvent

        def consume(event: TraceEvent) -> None:
            match event:
                case _:
                    print("anything")
    '''))
    violations = check_match_exhaustiveness(src, sum_type="TraceEvent")
    assert len(violations) >= 1


def test_raising_wildcard_treated_as_exhaustive(tmp_path: pathlib.Path) -> None:
    """A ``case _:`` that raises is OK — defensive guard."""
    src = tmp_path / "raising.py"
    src.write_text(textwrap.dedent('''
        from src.adc_harness.tracing.events import TraceEvent, BlockStarted

        def consume(event: TraceEvent) -> None:
            match event:
                case BlockStarted():
                    print("started")
                case _:
                    raise NotImplementedError(event)
    '''))
    violations = check_match_exhaustiveness(src, sum_type="TraceEvent")
    assert violations == []
