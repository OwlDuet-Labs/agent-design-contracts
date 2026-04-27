"""TraceSummary and summarize() — collapse a RunTimeline to a bench-compatible row.

Implements:
- ADC-IMPLEMENTS: adc-harness-tracing-dm-04   (TraceSummary)
- ADC-IMPLEMENTS: adc-harness-tracing-tool-03 (trace_summary / summarize)

Walks a RunTimeline of TraceEvents via ``match/case`` and aggregates per
variant. The match is statically enforced exhaustive over the TraceEvent
Coproduct by ``[Tool: MatchExhaustivenessChecker]``.

When a workspace path is supplied, ``adc_implements_marker_count`` is
computed by ripgrep (or fallback grep) over that workspace's source roots.
This is a v1 implementation; when ULL (contract 003) lands, this should
migrate to ``MarkerVerifier.find_markers()``.
"""
from __future__ import annotations

import pathlib
import re
import subprocess
from dataclasses import dataclass

from .events import (
    BlockEnded,
    BlockStarted,
    LLMUsage,
    RollbackPerformed,
    ThrashingDetected,
    ToolCalled,
    ToolReturned,
    TraceEvent,
    TurnEnded,
    TurnStarted,
    WorkspaceUnchanged,
)
from .replay import RunTimeline


# Map BlockEnded.outcome_kind → TraceSummary.outcome string.
_OUTCOME_MAP: dict[str, str] = {
    "proof_success": "success",
    "type_mismatch": "type_mismatch",
    "escalation": "escalation",
}


# ADC-IMPLEMENTS: adc-harness-tracing-dm-04
@dataclass(frozen=True, slots=True)
class TraceSummary:
    """Bench-compatible result row aggregated from a RunTimeline."""

    run_id: str = ""
    contract_id: str = ""
    outcome: str = ""
    total_duration_ms: int = 0
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    total_cache_read_tokens: int = 0
    total_cache_write_tokens: int = 0
    total_cost_usd: float = 0.0
    block_count: int = 0
    turn_count: int = 0
    tool_call_count: int = 0
    rollback_count: int = 0
    thrashing_event_count: int = 0
    models_used: tuple[str, ...] = ()
    adc_implements_marker_count: int = 0
    event_schema_version: str = "1.0"

    def to_iterate_bench_row(self) -> dict:
        """Render as a dict compatible with iterate-bench's IterationResult schema.

        The shape mirrors ``IterationResult.to_dict()`` from
        ``swe_bench_adc/models.py``: ``{task_id, execution, metrics, ...}``.
        Includes additional fields (``models_used``, ``cost_usd``, etc.) that
        iterate-bench's permissive loader either consumes directly or stores
        as extension metadata.
        """
        return {
            "task_id": self.run_id,
            "contract_id": self.contract_id,
            "method": "adc-harness",
            "execution": {
                "status": self.outcome,
                "duration_seconds": self.total_duration_ms // 1000,
                "duration_ms": self.total_duration_ms,
            },
            "metrics": {
                "tokens": {
                    "input": self.total_input_tokens,
                    "output": self.total_output_tokens,
                    "cache_read": self.total_cache_read_tokens,
                    "cache_write": self.total_cache_write_tokens,
                },
                "cost_usd": self.total_cost_usd,
                "blocks": self.block_count,
                "turns": self.turn_count,
                "tool_calls": self.tool_call_count,
                "rollbacks": self.rollback_count,
                "thrashing_events": self.thrashing_event_count,
                "adc_compliance": {
                    "implements_markers": self.adc_implements_marker_count,
                },
            },
            "models_used": list(self.models_used),
            "event_schema_version": self.event_schema_version,
        }


# ADC-IMPLEMENTS: adc-harness-tracing-tool-03
def summarize(
    timeline: RunTimeline,
    *,
    run_id: str = "",
    contract_id: str = "",
    workspace: pathlib.Path | None = None,
) -> TraceSummary:
    """Collapse a RunTimeline into a TraceSummary.

    The match over TraceEvent is statically enforced exhaustive — adding a
    new TraceEvent variant requires adding a case here, or
    MatchExhaustivenessChecker fails the build.
    """
    block_count = 0
    turn_count = 0
    tool_call_count = 0
    rollback_count = 0
    thrashing_event_count = 0
    total_input_tokens = 0
    total_output_tokens = 0
    total_cache_read_tokens = 0
    total_cache_write_tokens = 0
    total_cost_usd = 0.0
    models_used_ordered: list[str] = []
    earliest_started: float = float("inf")
    latest_ended: float = float("-inf")
    last_outcome_kind: str = ""

    event: TraceEvent
    for event in timeline.events:
        match event:
            case BlockStarted(started_at=started_at):
                block_count += 1
                if started_at and started_at < earliest_started:
                    earliest_started = started_at
            case BlockEnded(ended_at=ended_at, outcome_kind=outcome_kind):
                if ended_at and ended_at > latest_ended:
                    latest_ended = ended_at
                if outcome_kind:
                    last_outcome_kind = outcome_kind
            case TurnStarted():
                turn_count += 1
            case TurnEnded():
                pass
            case ToolCalled():
                tool_call_count += 1
            case ToolReturned():
                pass
            case ThrashingDetected():
                thrashing_event_count += 1
            case RollbackPerformed():
                rollback_count += 1
            case WorkspaceUnchanged():
                # Observability-only signal; not aggregated into a metric in
                # v1. The event itself is preserved on the timeline so a
                # bench consumer that needs it can compute a per-block
                # stagnation score by counting events on RunTimeline.
                pass
            case LLMUsage(
                model=model,
                input_tokens=in_tokens,
                output_tokens=out_tokens,
                cache_read_tokens=cache_read,
                cache_write_tokens=cache_write,
                cost_usd=cost,
            ):
                total_input_tokens += in_tokens
                total_output_tokens += out_tokens
                total_cache_read_tokens += cache_read
                total_cache_write_tokens += cache_write
                total_cost_usd += cost
                if model and model not in models_used_ordered:
                    models_used_ordered.append(model)

    if earliest_started == float("inf") or latest_ended == float("-inf"):
        total_duration_ms = 0
    else:
        total_duration_ms = max(0, int((latest_ended - earliest_started) * 1000))

    outcome = _OUTCOME_MAP.get(last_outcome_kind, "")

    marker_count = 0
    if workspace is not None:
        marker_count = _count_implements_markers(workspace)

    return TraceSummary(
        run_id=run_id,
        contract_id=contract_id,
        outcome=outcome,
        total_duration_ms=total_duration_ms,
        total_input_tokens=total_input_tokens,
        total_output_tokens=total_output_tokens,
        total_cache_read_tokens=total_cache_read_tokens,
        total_cache_write_tokens=total_cache_write_tokens,
        total_cost_usd=total_cost_usd,
        block_count=block_count,
        turn_count=turn_count,
        tool_call_count=tool_call_count,
        rollback_count=rollback_count,
        thrashing_event_count=thrashing_event_count,
        models_used=tuple(models_used_ordered),
        adc_implements_marker_count=marker_count,
    )


_MARKER_REGEX = re.compile(r"ADC-IMPLEMENTS:\s*<?[a-zA-Z0-9_-]+>?")
"""Regex matching the canonical ADC-IMPLEMENTS marker form.

Matches both ``# ADC-IMPLEMENTS: <id>`` and the legacy bare ``ADC-IMPLEMENTS: id`` forms.
"""


def _count_implements_markers(workspace: pathlib.Path) -> int:
    """Count ADC-IMPLEMENTS markers under workspace/src and workspace.

    Tries ripgrep first (fast); falls back to a Python walk if ripgrep is not
    available. Returns 0 if the workspace does not exist or contains no source.
    """
    workspace = pathlib.Path(workspace)
    if not workspace.exists():
        return 0
    # Try ripgrep first.
    try:
        result = subprocess.run(
            ["rg", "-c", "--no-heading", r"ADC-IMPLEMENTS:", str(workspace)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode in (0, 1):  # 1 = no matches, still success
            total = 0
            for line in result.stdout.splitlines():
                # Format: ``path:count``.
                _, _, count_str = line.rpartition(":")
                try:
                    total += int(count_str)
                except ValueError:
                    continue
            return total
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        pass
    # Fallback: Python walk.
    total = 0
    for path in workspace.rglob("*"):
        if not path.is_file():
            continue
        # Skip obvious binary / venv / cache directories.
        parts = path.parts
        if any(p in {"__pycache__", ".git", ".venv", "venv", "node_modules"} for p in parts):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except (OSError, IOError):
            continue
        total += len(_MARKER_REGEX.findall(text))
    return total


__all__ = [
    "TraceSummary",
    "summarize",
]
