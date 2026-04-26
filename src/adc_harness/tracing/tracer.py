"""Tracer — synchronous append-only JSONL writer for TraceEvents.

Implements:
- ADC-IMPLEMENTS: adc-harness-tracing-tool-01  (Tracer + NullTracer)
- ADC-IMPLEMENTS: adc-harness-tracing-cons-01  (Trace is Additive Observability)
- ADC-IMPLEMENTS: adc-harness-tracing-cons-02  (Synchronous Tracing Only)

Discipline:
1. Synchronous emit — each event is one ``write+flush`` at the call-site.
   No threading, no asyncio, no background flushing daemon.
2. Additive observability — write failures degrade the tracer (set
   ``self.degraded = True``) but never raise into the harness.
3. Linear with workspace — files live under ``<trace_dir>/run-<id>.jsonl``;
   ``WorkspaceManager.rollback`` (via ``git clean -fd``) wipes them.
"""
from __future__ import annotations

import dataclasses
import json
import pathlib
import sys
from typing import Any


# ADC-IMPLEMENTS: adc-harness-tracing-tool-01
class Tracer:
    """Synchronous append-only JSONL writer.

    Constructor opens the file in append mode and holds the handle for the
    run's lifetime. Each ``emit`` is a single ``write+flush`` synchronously
    at the call-site. On any I/O error, the tracer logs a one-line warning
    to stderr, sets ``self.degraded = True``, and returns silently — the
    harness must continue regardless.
    """

    def __init__(self, trace_dir: pathlib.Path, run_id: str) -> None:
        self.trace_dir: pathlib.Path = pathlib.Path(trace_dir)
        self.run_id: str = run_id
        self.degraded: bool = False
        self._closed: bool = False
        self._fh: Any = None
        try:
            self.trace_dir.mkdir(parents=True, exist_ok=True)
            self._path = self.trace_dir / f"run-{run_id}.jsonl"
            # Append mode so re-opening the same run_id appends rather than truncating.
            self._fh = open(self._path, "a", encoding="utf-8")
        except (OSError, IOError, UnicodeError) as exc:
            sys.stderr.write(
                f"[tracer] failed to open trace file {self.trace_dir}/run-{run_id}.jsonl: {exc}\n"
            )
            self.degraded = True
            self._fh = None
            self._path = self.trace_dir / f"run-{run_id}.jsonl"

    @property
    def path(self) -> pathlib.Path:
        """Absolute path to the JSONL file this tracer writes to."""
        return self._path

    def emit(self, event) -> None:  # noqa: ANN001 — TraceEvent Coproduct
        """Serialize an event and append it as one JSONL line.

        Behavior:
        - On success: write+flush; ``degraded`` remains as-is.
        - On any I/O error: log to stderr, set ``degraded=True``, return.

        This method NEVER raises. The harness must keep running.
        """
        if self._closed or self._fh is None:
            self.degraded = True
            return
        try:
            payload = dataclasses.asdict(event)
            line = json.dumps(payload, ensure_ascii=False)
            self._fh.write(line + "\n")
            self._fh.flush()
        except (OSError, IOError, UnicodeError, TypeError, ValueError) as exc:
            sys.stderr.write(f"[tracer] emit failed: {exc}\n")
            self.degraded = True

    def close(self) -> None:
        """Close the file handle. Idempotent."""
        if self._closed:
            return
        self._closed = True
        if self._fh is None:
            return
        try:
            self._fh.flush()
            self._fh.close()
        except (OSError, IOError) as exc:
            sys.stderr.write(f"[tracer] close failed: {exc}\n")
            self.degraded = True
        self._fh = None

    @classmethod
    def null(cls) -> "NullTracer":
        """Return a NullTracer that drops events on the floor.

        Used by tests and by call-sites that disable tracing.
        """
        return NullTracer()


# ADC-IMPLEMENTS: adc-harness-tracing-tool-01
class NullTracer:
    """A Tracer-shaped no-op. Drops every event; creates no files."""

    def __init__(self) -> None:
        self.degraded: bool = False
        # Set ``path`` to a sentinel so callers that introspect the path don't
        # blow up; the path does not exist on disk.
        self._path = pathlib.Path("/dev/null")

    @property
    def path(self) -> pathlib.Path:
        return self._path

    def emit(self, event) -> None:  # noqa: ANN001 — TraceEvent Coproduct
        """No-op."""
        return

    def close(self) -> None:
        """No-op."""
        return


__all__ = [
    "NullTracer",
    "Tracer",
]
