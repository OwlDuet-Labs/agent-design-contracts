"""Reusable scripted LLM client for end-to-end smoke testing.

Returns canned ``LLMResponse`` objects from a pre-loaded queue. Mirrors the
``_ScriptedClient`` pattern used in ``tests/test_worker.py`` and
``tests/tracing/test_integration.py`` but lives in one place so e2e tests can
share it.

NO LLM calls — every response is a Python literal supplied at construction.
"""
from __future__ import annotations

from collections import deque
from typing import Any

from src.adc_harness.tracing import LLMUsage
from src.adc_harness.worker import LLMResponse, Message


class ScriptedClient:
    """Plays back a queue of pre-built ``LLMResponse`` objects.

    Captures every ``(context, tools)`` pair so tests can assert on prompt
    assembly. Returns a default-empty ``LLMResponse`` when the queue is
    drained — the worker's outer loop already handles "no tool calls,
    no summary" by re-prompting.
    """

    def __init__(self, responses: list[LLMResponse]) -> None:
        self._responses: deque[LLMResponse] = deque(responses)
        self.calls: list[tuple[list[Message], list[dict[str, Any]]]] = []

    def generate(
        self, context: list[Message], tools: list[dict[str, Any]]
    ) -> LLMResponse:
        # Snapshot context so later turns cannot retroactively mutate prior ones.
        self.calls.append((list(context), list(tools)))
        if not self._responses:
            return LLMResponse()
        return self._responses.popleft()


def make_usage(
    block_id: str,
    turn_index: int,
    cost_usd: float = 0.001,
    model: str = "claude-test",
    input_tokens: int = 100,
    output_tokens: int = 50,
) -> LLMUsage:
    """Build an ``LLMUsage`` with cost locked in (no rate-table lookup needed)."""
    return LLMUsage(
        block_id=block_id,
        turn_index=turn_index,
        model=model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost_usd=cost_usd,
    )


__all__ = [
    "ScriptedClient",
    "make_usage",
]
