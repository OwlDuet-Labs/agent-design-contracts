"""Concrete LLM clients for the ADC harness.

These adapters implement the ``LLMClient`` Protocol from
``src/adc_harness/worker.py`` against real provider SDKs. They live outside
the harness core so the worker stays provider-agnostic; the
``DynamicModelRouter`` is what binds a complexity tier to a concrete client.

Phase 8.2: only Anthropic is wired (``AnthropicClient``). Other providers
(OpenAI, Gemini) follow the same Protocol when added.
"""
from .anthropic_client import AnthropicClient, AnthropicClientConfig

__all__ = ["AnthropicClient", "AnthropicClientConfig"]
