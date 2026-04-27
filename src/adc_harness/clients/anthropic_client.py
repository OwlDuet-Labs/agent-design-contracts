"""Anthropic-backed concrete ``LLMClient`` for the ADC harness.

Implements the ``LLMClient`` Protocol from ``src/adc_harness/worker.py``
against the official ``anthropic`` Python SDK. Designed for Phase 8.2 live
runs against ``adc-task-001-rest-api`` with a real API key and a hard
``BudgetWatcher`` cap.

Discipline (cost):
- Default model is ``claude-sonnet-4-6`` (cheaper than Opus, sufficient for
  ``routine_coding`` tier).
- ``max_tokens`` (default 16000) is a CEILING, not a target — we only pay
  for the tokens the model actually emits. The Phase 8.5.1 bump from 4096
  → 16000 unblocks multi-file code-gen turns that previously truncated
  mid-tool-call (saturated calls cost the full 4096 with zero usable
  output). Sonnet 4.6 supports up to 64K with extended thinking; 16K is
  the practical sweet spot for routine-coding turns.
- Per-step override available via ``SequenceStep.max_tokens`` (Phase
  8.5.1) for known-large turns; the worker forwards it to ``generate()``.
- Prompt caching on the system block amortizes the system + tool prefix
  across turns.
- Adaptive thinking is the only valid mode on 4.6/4.7; we leave it
  unspecified on the request (default is disabled / minimal) to keep
  per-call latency and cost low.

Discipline (correctness):
- ``LLMResponse.usage`` is always populated from the SDK response — this
  is what ``BudgetWatcher`` tails to enforce the cost cap.
- Tool calls are extracted from ``response.content`` blocks of type
  ``tool_use``; each becomes one ``ToolCall``. The harness worker only
  knows how to dispatch ``run_bash``-style tools through the sandbox, so
  we declare exactly that one tool to Claude.
- API failures surface as an empty ``LLMResponse`` (no tool calls, empty
  summary, ``usage=None``). The worker's outer loop already handles a
  no-progress turn — it will eventually exhaust ``max_turns`` and return a
  ``TypeMismatch``. This is preferable to raising across the worker
  boundary, which the worker explicitly forbids.

References:
- ``src/adc_harness/worker.py`` — ``LLMClient`` Protocol, ``LLMResponse``,
  ``ToolCall``.
- ``src/adc_harness/tracing/llm_usage.py`` — ``LLMUsage.from_anthropic_response``
  consumes the SDK response shape directly.
"""
from __future__ import annotations

import datetime
import os
from dataclasses import dataclass, field
from typing import Any

from ..circuit_breakers import YIELD_TO_ARCHITECT_SCHEMA
from ..tracing import LLMUsage
from ..worker import LLMResponse, Message, ToolCall


# Default model — Sonnet 4.6 keeps the live-run cost per call low while
# remaining capable on routine_coding contracts. Override via
# ``AnthropicClientConfig.model`` if a contract demands Opus.
DEFAULT_MODEL: str = "claude-sonnet-4-6"

# Per-call output bound. Sonnet 4.6 supports up to 64K with extended
# thinking; 16000 is the practical ceiling for routine-coding turns
# (multi-file code-gen + tool_use blocks). The Phase 8.5 sweep saw a
# saturated 4096-token response truncate mid-tool-call on a single turn,
# producing zero parseable tool calls and burning $0.33 on a useless call;
# the 16K ceiling is the ceiling, not a target — pricing is per emitted
# token, so the bump only costs more on calls that actually need the
# headroom. Per-step override via ``SequenceStep.max_tokens`` lets known-
# small steps cap lower if desired.
DEFAULT_MAX_TOKENS: int = 16000


# The two tools we expose to Claude. The harness worker dispatches
# ``name in {"run_bash", "bash", "shell"}`` through the sandbox via
# ``ToolCall.to_command()``, which now wraps as ``["bash", "-c", command]``
# so the shell parses heredocs / redirects / pipes / && / $(...) correctly.
# ``yield_to_architect`` is the structured escape hatch — the worker routes
# it into the Escalation coproduct without invoking the sandbox.
_RUN_BASH_TOOL: dict[str, Any] = {
    "name": "run_bash",
    "description": (
        "Execute a single bash command in the workspace. The command runs "
        "via 'bash -c', so heredocs (cat > file <<'EOF'…EOF), redirects "
        "(>, >>), pipes (|), boolean chains (&&, ||), command substitution "
        "($(...)), and env-var expansion all work. Use this to write files, "
        "read files, run tests, and inspect the workspace. Output is "
        "bottom-truncated to 2000 characters."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "command": {
                "type": "string",
                "description": "The bash command to execute.",
            },
        },
        "required": ["command"],
        "additionalProperties": False,
    },
}


# ``yield_to_architect`` schema is canonical in
# ``circuit_breakers.YIELD_TO_ARCHITECT_SCHEMA`` (see
# ``<adc-harness-runtime-tool-01>``). Re-using it here keeps the tool
# definition single-sourced — the worker already routes calls of this name
# into the Escalation coproduct via ``_maybe_yield`` without invoking the
# sandbox, so all we have to do is make Claude aware the tool exists.
_YIELD_TO_ARCHITECT_TOOL: dict[str, Any] = YIELD_TO_ARCHITECT_SCHEMA


@dataclass(frozen=True, slots=True)
class AnthropicClientConfig:
    """Configuration knobs for ``AnthropicClient``.

    All fields have defaults appropriate for cost-disciplined live runs.
    """

    model: str = DEFAULT_MODEL
    max_tokens: int = DEFAULT_MAX_TOKENS
    enable_prompt_caching: bool = True


def _format_messages(harness_messages: list[Message]) -> tuple[str, list[dict[str, Any]]]:
    """Convert harness ``Message`` list into (system_prompt, anthropic_messages).

    The harness uses four roles in production: ``system``, ``user``,
    ``tool`` (legacy), and ``assistant`` (Phase 8.2.2). Anthropic's API
    supports only ``user`` and ``assistant`` in ``messages``; the system
    prompt is a top-level parameter. We:

    - Concatenate every harness ``system`` message into one system string,
      preserving order. The bottom-anchored global-rules block is the last
      one and ends up at the end of the system prompt — exactly where the
      worker put it.
    - Emit ``assistant`` messages with their structured ``content_blocks``
      passed through verbatim. Each block carries its own ``tool_use_id``
      where applicable; this is the half of the Phase 8.2.2 fix that lets
      Claude see what it did on the prior turn.
    - Emit ``user`` messages either with their structured
      ``content_blocks`` passed through verbatim (the production
      tool_result-blocks path) or with the legacy string ``content``.
    - Map every harness ``tool`` message (legacy / pre-8.2.2 path; tests
      that haven't been updated still emit these) to a ``user`` message
      tagged in the body so Claude sees it as the user reporting tool
      output. The harness already validated the tool was requested in the
      prior turn.

    Returns ``(system_prompt, messages)``.
    """
    system_parts: list[str] = []
    api_messages: list[dict[str, Any]] = []
    for msg in harness_messages:
        if msg.role == "system":
            system_parts.append(msg.content)
        elif msg.role == "assistant":
            # Phase 8.2.2: assistant turns are emitted with their structured
            # blocks (text + tool_use blocks, ids preserved). If a caller
            # somehow built an assistant Message with only string content,
            # fall back to a single text block so the API doesn't 400.
            if msg.content_blocks:
                api_messages.append(
                    {
                        "role": "assistant",
                        "content": [dict(b) for b in msg.content_blocks],
                    }
                )
            elif msg.content:
                api_messages.append(
                    {
                        "role": "assistant",
                        "content": [{"type": "text", "text": msg.content}],
                    }
                )
            # else: skip empty assistant turn — the API would reject it.
        elif msg.role == "tool":
            # Tool result reported back to Claude as a user message.
            api_messages.append(
                {
                    "role": "user",
                    "content": (
                        f"<tool_result>\n{msg.content}\n</tool_result>"
                    ),
                }
            )
        elif msg.role == "user":
            # Phase 8.2.2: prefer structured blocks when present (this is
            # how the worker carries tool_result blocks back to Claude).
            if msg.content_blocks:
                api_messages.append(
                    {
                        "role": "user",
                        "content": [dict(b) for b in msg.content_blocks],
                    }
                )
            else:
                api_messages.append({"role": "user", "content": msg.content})
        else:
            # Unknown role — fold defensively into a user message rather
            # than dropping. The worker only emits the four roles above
            # today; this is forward-compatible.
            api_messages.append({"role": "user", "content": msg.content})

    # Anthropic requires at least one message and the first must be user.
    if not api_messages:
        api_messages.append(
            {"role": "user", "content": "Begin executing the step. Use run_bash for all actions."}
        )

    system_prompt = "\n\n".join(p for p in system_parts if p)
    return system_prompt, api_messages


def _extract_tool_calls(content_blocks: list[Any]) -> tuple[ToolCall, ...]:
    """Pull ``tool_use`` blocks out of an Anthropic response and convert.

    Each ``tool_use`` block becomes one ``ToolCall``. Non-tool blocks are
    ignored — they're consumed by ``_extract_summary``.

    Phase 8.2.2: ``tool_use_id`` is now propagated from the SDK block's
    ``id`` field. The worker uses this to build matching ``tool_result``
    blocks on the next user turn — Anthropic rejects the request with a
    "tool_use_id mismatch" 400 if a tool_result references an id that
    wasn't introduced by the prior assistant turn.
    """
    calls: list[ToolCall] = []
    for block in content_blocks:
        block_type = getattr(block, "type", None) or (
            block.get("type") if isinstance(block, dict) else None
        )
        if block_type != "tool_use":
            continue
        name = getattr(block, "name", None) or (
            block.get("name") if isinstance(block, dict) else None
        )
        raw_input = getattr(block, "input", None)
        if raw_input is None and isinstance(block, dict):
            raw_input = block.get("input")
        if not isinstance(raw_input, dict):
            raw_input = {}
        tool_use_id = getattr(block, "id", None) or (
            block.get("id") if isinstance(block, dict) else None
        )
        if not name:
            continue
        calls.append(
            ToolCall(
                name=str(name),
                arguments=dict(raw_input),
                tool_use_id=str(tool_use_id) if tool_use_id else "",
            )
        )
    return tuple(calls)


def _normalize_assistant_blocks(content_blocks: list[Any]) -> tuple[dict[str, Any], ...]:
    """Convert SDK content blocks into plain dicts for re-emission.

    The Anthropic SDK returns ``BetaTextBlock`` / ``BetaToolUseBlock``
    instances (or already-dict-typed objects in some test stubs). We
    normalize each to a plain dict carrying only the fields the API will
    accept on the next request:

    - text blocks: ``{"type": "text", "text": ...}``
    - tool_use blocks: ``{"type": "tool_use", "id": ..., "name": ..., "input": ...}``
    - thinking blocks: dropped (cannot be re-sent under adaptive thinking)
    - other block types: passed through if they're already dicts; dropped
      if they're SDK objects we don't recognize.

    The output is a tuple of plain dicts so it can live inside a frozen
    ``LLMResponse`` and a frozen ``Message`` without surprise mutation.
    """
    out: list[dict[str, Any]] = []
    for block in content_blocks:
        block_type = getattr(block, "type", None) or (
            block.get("type") if isinstance(block, dict) else None
        )
        if block_type == "text":
            text = getattr(block, "text", None)
            if text is None and isinstance(block, dict):
                text = block.get("text")
            if text:
                out.append({"type": "text", "text": str(text)})
        elif block_type == "tool_use":
            name = getattr(block, "name", None) or (
                block.get("name") if isinstance(block, dict) else None
            )
            tool_id = getattr(block, "id", None) or (
                block.get("id") if isinstance(block, dict) else None
            )
            raw_input = getattr(block, "input", None)
            if raw_input is None and isinstance(block, dict):
                raw_input = block.get("input")
            if not isinstance(raw_input, dict):
                raw_input = {}
            if name and tool_id:
                out.append(
                    {
                        "type": "tool_use",
                        "id": str(tool_id),
                        "name": str(name),
                        "input": dict(raw_input),
                    }
                )
        # Silently drop unknown block types (e.g., thinking blocks under
        # adaptive thinking — the API rejects them on re-send).
    return tuple(out)


def _extract_summary(content_blocks: list[Any]) -> str:
    """Concatenate ``text`` blocks for the response's ``summary`` field.

    The harness uses ``ProofSuccess.summary`` as a human-facing breadcrumb;
    aggregating Claude's prose blocks is the natural source.
    """
    parts: list[str] = []
    for block in content_blocks:
        block_type = getattr(block, "type", None) or (
            block.get("type") if isinstance(block, dict) else None
        )
        if block_type != "text":
            continue
        text = getattr(block, "text", None)
        if text is None and isinstance(block, dict):
            text = block.get("text")
        if text:
            parts.append(str(text))
    return "\n".join(parts).strip()


def _iso_now_utc() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


class AnthropicClient:
    """Concrete ``LLMClient`` backed by ``anthropic.Anthropic``.

    The instance is constructed once per harness run and routed to via
    ``DynamicModelRouter``. ``generate(context, tools)`` is called once per
    turn by ``MorphismEvaluator`` and returns an ``LLMResponse`` with the
    SDK's token / cost accounting attached as ``LLMUsage`` — this is what
    the parent-process ``BudgetWatcher`` consumes via the JSONL trace.

    Construction takes either an explicit ``api_key`` or reads from
    ``ANTHROPIC_API_KEY`` (the SDK's default). For the Phase 8.2 live run,
    callers wire ``ANTHROPIC_API_KEY=$ANTHROPIC_ITERATE_BENCH_API_KEY``
    into the subprocess env before invoking this client.
    """

    def __init__(
        self,
        api_key: str = "",
        config: AnthropicClientConfig | None = None,
        client: Any = None,  # injectable for tests
    ) -> None:
        self.config: AnthropicClientConfig = config or AnthropicClientConfig()
        # Both tools advertised every turn. Claude's ``stop_reason: "tool_use"``
        # path picks one; the worker dispatches ``run_bash`` via the sandbox
        # and ``yield_to_architect`` via ``_maybe_yield``. Phase 8.2 task-001
        # exposed only ``run_bash`` and Claude had no escape hatch when the
        # bash dispatch was broken — see Phase 8.2.1 fix notes.
        self._tool_schema: list[dict[str, Any]] = [
            _RUN_BASH_TOOL,
            _YIELD_TO_ARCHITECT_TOOL,
        ]
        # Per-call counter so emitted ``LLMUsage.turn_index`` increments per
        # generate() call, even though the worker passes its own turn counter
        # via the trace event metadata. Keeping a local counter helps when
        # the same client is used across multiple SequenceSteps.
        self._call_counter: int = 0

        if client is not None:
            # Test seam: caller injected a fake.
            self._client = client
            return

        # Production path: instantiate the real SDK.
        try:
            import anthropic  # noqa: WPS433 — lazy so test envs without the SDK can still import this module
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError(
                "AnthropicClient requires the 'anthropic' SDK. "
                "Install with: pip install anthropic"
            ) from exc

        if api_key:
            self._client = anthropic.Anthropic(api_key=api_key)
        else:
            # Defer to env; the SDK reads ANTHROPIC_API_KEY automatically.
            self._client = anthropic.Anthropic()

    def generate(
        self,
        context: list[Message],
        tools: list[dict[str, Any]],  # noqa: ARG002 — worker passes [] today
        max_tokens: int | None = None,
    ) -> LLMResponse:
        """Single LLM turn. Returns ``LLMResponse`` with ``usage`` populated.

        ``tools`` from the worker is currently always empty; we use our own
        ``_RUN_BASH_TOOL`` schema. If the worker is ever extended to pass
        tool schemas through, this method would prefer them over the
        built-in.

        ``max_tokens`` (Phase 8.5.1) is an optional per-call override. When
        ``None`` (or ``<=0``) the client's configured default
        (``self.config.max_tokens``, 16K by default) is used. The worker
        passes ``step.max_tokens or None`` so a SequenceStep can request a
        wider ceiling for known-large turns without raising the global
        default — the LLMClient Protocol stays minimal (a Protocol with
        only the required positional args is still satisfied by clients
        that don't accept this kwarg, which is why it's keyword-only).
        """
        system_prompt, api_messages = _format_messages(context)
        effective_max_tokens = (
            max_tokens
            if (max_tokens is not None and max_tokens > 0)
            else self.config.max_tokens
        )

        # Build the system block. With caching enabled, render as a list of
        # blocks so we can attach ``cache_control`` to the last one — that
        # caches the tools + the entire system prefix per the prefix-match
        # caching invariant.
        if self.config.enable_prompt_caching and system_prompt:
            system_param: Any = [
                {
                    "type": "text",
                    "text": system_prompt,
                    "cache_control": {"type": "ephemeral"},
                }
            ]
        else:
            system_param = system_prompt

        # The worker passes tools=[] (its own dispatch is keyed off our
        # tool name), so we always advertise our own bash tool.
        tool_schemas = self._tool_schema

        try:
            response = self._client.messages.create(
                model=self.config.model,
                max_tokens=effective_max_tokens,
                system=system_param,
                messages=api_messages,
                tools=tool_schemas,
            )
        except Exception as exc:  # noqa: BLE001 — see module docstring
            # API failure: emit a no-op response. The worker will treat the
            # turn as making no progress; it has its own MAX_TURNS bound.
            # We do NOT raise across the worker boundary.
            import sys

            sys.stderr.write(f"[anthropic-client] generate failed: {exc!r}\n")
            return LLMResponse(tool_calls=(), summary="", usage=None)

        self._call_counter += 1
        content_blocks = list(getattr(response, "content", []) or [])
        tool_calls = _extract_tool_calls(content_blocks)
        summary = _extract_summary(content_blocks)
        # Phase 8.2.2: snapshot the assistant blocks so the worker can
        # re-emit them on the next turn. Without this, Claude has amnesia
        # and re-issues the same tool call repeatedly until the thrashing
        # breaker fires.
        assistant_blocks = _normalize_assistant_blocks(content_blocks)

        # Determine block_id from the first tool call args or fallback.
        # The trace's BlockStarted/BlockEnded events carry the canonical
        # block_id; here we just want a coherent association for the
        # LLMUsage event the worker emits.
        block_id = ""
        for msg in context:
            if msg.tag == "initial_context":
                # The worker formats the system prompt as
                # "INTENT:\n...\n\nSTEP:\nstep_id=<id>\n..." — parse it out.
                for line in msg.content.splitlines():
                    line = line.strip()
                    if line.startswith("step_id="):
                        block_id = line[len("step_id="):]
                        break
                break

        usage = LLMUsage.from_anthropic_response(
            response=response,
            block_id=block_id,
            turn_index=self._call_counter - 1,
            model=self.config.model,
            wallclock_iso=_iso_now_utc(),
        )

        return LLMResponse(
            tool_calls=tool_calls,
            summary=summary,
            usage=usage,
            assistant_blocks=assistant_blocks,
        )


__all__ = [
    "AnthropicClient",
    "AnthropicClientConfig",
    "DEFAULT_MODEL",
    "DEFAULT_MAX_TOKENS",
]
