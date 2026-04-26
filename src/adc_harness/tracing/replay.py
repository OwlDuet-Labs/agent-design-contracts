"""TraceReplay — read JSONL trace files back into a RunTimeline.

Implements:
- ADC-IMPLEMENTS: adc-harness-tracing-tool-02  (TraceReplay + RunTimeline)

Robust to corrupted lines: invalid JSON, unknown event_type, or missing
required fields cause that line to be skipped (with a one-line warning to
stderr); the rest of the file is preserved. This honors the additive
observability principle — a partial trace is more useful than no trace.
"""
from __future__ import annotations

import json
import pathlib
import sys
from dataclasses import dataclass

from .events import (
    BlockEnded,
    BlockStarted,
    LLMUsage,
    TraceEvent,
    event_from_dict,
)


# ADC-IMPLEMENTS: adc-harness-tracing-tool-02
@dataclass(frozen=True, slots=True)
class RunTimeline:
    """An ordered tuple of TraceEvents plus computed properties.

    The source of truth is ``events``. The methods are pure derivations.
    """

    events: tuple[TraceEvent, ...] = ()

    def per_block_durations_ms(self) -> dict[str, int]:
        """Map block_id → total duration in ms across BlockStarted/BlockEnded pairs.

        If a block has multiple Started events (re-entry), the latest Ended
        event's ``duration_ms`` wins. If a block has Started but no Ended,
        it is omitted from the map.
        """
        result: dict[str, int] = {}
        for event in self.events:
            if isinstance(event, BlockEnded):
                result[event.block_id] = event.duration_ms
        return result

    def total_cost_usd(self) -> float:
        """Sum of LLMUsage.cost_usd across all events."""
        return sum(e.cost_usd for e in self.events if isinstance(e, LLMUsage))

    def total_tokens(self) -> tuple[int, int]:
        """Return ``(total_input_tokens, total_output_tokens)``."""
        in_total = sum(e.input_tokens for e in self.events if isinstance(e, LLMUsage))
        out_total = sum(e.output_tokens for e in self.events if isinstance(e, LLMUsage))
        return in_total, out_total

    def block_starts(self) -> tuple[BlockStarted, ...]:
        """Return only BlockStarted events in order."""
        return tuple(e for e in self.events if isinstance(e, BlockStarted))

    def block_ends(self) -> tuple[BlockEnded, ...]:
        """Return only BlockEnded events in order."""
        return tuple(e for e in self.events if isinstance(e, BlockEnded))


# ADC-IMPLEMENTS: adc-harness-tracing-tool-02
def replay(trace_path: pathlib.Path) -> RunTimeline:
    """Read a JSONL trace file into a RunTimeline.

    Behavior:
    1. If ``trace_path`` does not exist, return ``RunTimeline(events=())``.
    2. Read line by line, ``json.loads`` each, dispatch via ``event_from_dict``.
    3. Corrupted lines (invalid JSON, unknown event_type, etc.) are skipped
       with a one-line warning to stderr; the rest of the file is preserved.
    """
    path = pathlib.Path(trace_path)
    if not path.exists():
        return RunTimeline(events=())
    events: list[TraceEvent] = []
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, IOError, UnicodeError) as exc:
        sys.stderr.write(f"[replay] failed to read {path}: {exc}\n")
        return RunTimeline(events=())
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            sys.stderr.write(f"[replay] line {lineno} invalid JSON: {exc}\n")
            continue
        if not isinstance(payload, dict):
            sys.stderr.write(f"[replay] line {lineno} not an object: {payload!r}\n")
            continue
        try:
            event = event_from_dict(payload)
        except (ValueError, TypeError) as exc:
            sys.stderr.write(f"[replay] line {lineno} unrecognized event: {exc}\n")
            continue
        events.append(event)
    return RunTimeline(events=tuple(events))


__all__ = [
    "RunTimeline",
    "replay",
]
