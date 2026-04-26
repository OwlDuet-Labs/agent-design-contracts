"""Dynamic model-tier router.

Implements ``[Tool: DynamicModelRouter] <adc-harness-core-tool-01>``.

The router maps a ``SequenceStep.complexity`` string to a concrete LLM client
so the rest of the harness stays model-agnostic. Construction takes a
mapping so tests can inject fakes; there is no env-var read at call time.
"""
from __future__ import annotations

from typing import Any, Mapping


VALID_COMPLEXITIES: tuple[str, ...] = ("planning", "complex_logic", "routine_coding")


# ADC-IMPLEMENTS: adc-harness-core-tool-01
class DynamicModelRouter:
    """Pure dispatch from complexity tier to an injected LLM client.

    Construction takes a ``mapping: dict[str, LLMClient]`` parameter; the
    router itself does not import any concrete LLM SDK. ``route(complexity)``
    is a single dictionary lookup; unknown complexities raise ``ValueError``
    rather than silently returning a default (fail-not-fallback).
    """

    def __init__(self, mapping: Mapping[str, Any]) -> None:
        # Defensive copy so the caller can't mutate the mapping post-construction.
        self._mapping: dict[str, Any] = dict(mapping)

    def route(self, complexity: str) -> Any:
        """Return the client registered for ``complexity`` or raise ``ValueError``."""
        if complexity not in self._mapping:
            raise ValueError(
                f"DynamicModelRouter: unknown complexity {complexity!r}. "
                f"Known tiers: {sorted(self._mapping)}"
            )
        return self._mapping[complexity]

    @property
    def known_complexities(self) -> tuple[str, ...]:
        """Stable tuple of complexity strings registered with this router."""
        return tuple(sorted(self._mapping))


__all__ = ["DynamicModelRouter", "VALID_COMPLEXITIES"]
