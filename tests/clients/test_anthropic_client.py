"""Unit tests for AnthropicClient — response-mapping logic only, no live API.

Validates:
- ``LLMResponse.usage`` populated from a stubbed SDK response
- ``tool_calls`` extracted from ``tool_use`` content blocks
- ``summary`` aggregated from ``text`` content blocks
- API failures degrade to an empty ``LLMResponse`` (no raise)
- System prompt + tool list are forwarded to the SDK in the expected shape

Uses a duck-typed fake client (``_FakeAnthropic``) injected via the
``client=`` constructor seam so no network call happens.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pytest

from src.adc_harness.clients.anthropic_client import (
    AnthropicClient,
    AnthropicClientConfig,
)
from src.adc_harness.tracing import LLMUsage
from src.adc_harness.worker import LLMResponse, Message


# ----------------------------------------------------------------------------
# Fakes — minimal duck-types matching the Anthropic SDK shape we consume
# ----------------------------------------------------------------------------


@dataclass
class _FakeUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0


@dataclass
class _FakeTextBlock:
    text: str = ""
    type: str = "text"


@dataclass
class _FakeToolUseBlock:
    name: str = ""
    input: dict = field(default_factory=dict)
    type: str = "tool_use"
    id: str = "toolu_test"


@dataclass
class _FakeResponse:
    content: list[Any] = field(default_factory=list)
    usage: _FakeUsage = field(default_factory=_FakeUsage)
    stop_reason: str = "end_turn"


class _FakeMessages:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.responses: list[_FakeResponse] = []

    def queue(self, response: _FakeResponse) -> None:
        self.responses.append(response)

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if not self.responses:
            return _FakeResponse(content=[_FakeTextBlock(text="")], usage=_FakeUsage())
        return self.responses.pop(0)


class _FakeAnthropic:
    def __init__(self) -> None:
        self.messages = _FakeMessages()


# ----------------------------------------------------------------------------
# Tests
# ----------------------------------------------------------------------------


def test_generate_extracts_text_summary_and_usage() -> None:
    fake = _FakeAnthropic()
    fake.messages.queue(
        _FakeResponse(
            content=[_FakeTextBlock(text="Step plan: write app.py")],
            usage=_FakeUsage(input_tokens=200, output_tokens=80),
        )
    )
    client = AnthropicClient(client=fake, config=AnthropicClientConfig())

    response = client.generate(
        context=[Message(role="system", content="INTENT:\ndo X\n\nSTEP:\nstep_id=01_a\n", tag="initial_context")],
        tools=[],
    )

    assert isinstance(response, LLMResponse)
    assert response.summary == "Step plan: write app.py"
    assert response.tool_calls == ()
    assert response.usage is not None
    assert response.usage.input_tokens == 200
    assert response.usage.output_tokens == 80
    assert response.usage.block_id == "01_a"
    assert response.usage.cost_usd > 0  # rate-table lookup happened


def test_generate_extracts_run_bash_tool_call() -> None:
    fake = _FakeAnthropic()
    fake.messages.queue(
        _FakeResponse(
            content=[
                _FakeTextBlock(text="Running tests."),
                _FakeToolUseBlock(name="run_bash", input={"command": "pytest tests/"}),
            ],
            usage=_FakeUsage(input_tokens=300, output_tokens=50),
        )
    )
    client = AnthropicClient(client=fake)

    response = client.generate(
        context=[Message(role="system", content="step_id=02_b", tag="initial_context")],
        tools=[],
    )

    assert len(response.tool_calls) == 1
    call = response.tool_calls[0]
    assert call.name == "run_bash"
    assert call.arguments == {"command": "pytest tests/"}
    # ``to_command`` now wraps run_bash as ["bash", "-c", command] so heredocs,
    # redirects, pipes, and && chains parse correctly via the shell. Phase 8.2
    # task-001 broke on shlex.split("cat > app.py <<'PYEOF'…"); the shell wrap
    # is the structural fix.
    assert call.to_command() == ["bash", "-c", "pytest tests/"]
    assert response.summary == "Running tests."


def test_generate_handles_multiple_tool_calls_in_one_response() -> None:
    fake = _FakeAnthropic()
    fake.messages.queue(
        _FakeResponse(
            content=[
                _FakeToolUseBlock(name="run_bash", input={"command": "mkdir -p src"}),
                _FakeToolUseBlock(name="run_bash", input={"command": "ls src"}),
            ],
            usage=_FakeUsage(input_tokens=100, output_tokens=20),
        )
    )
    client = AnthropicClient(client=fake)

    response = client.generate(context=[], tools=[])

    assert len(response.tool_calls) == 2
    assert response.tool_calls[0].arguments["command"] == "mkdir -p src"
    assert response.tool_calls[1].arguments["command"] == "ls src"


def test_generate_returns_empty_response_on_sdk_exception() -> None:
    """API failure must degrade to no-op, never raise across worker boundary."""

    class _RaisingMessages:
        def create(self, **kwargs):
            raise RuntimeError("simulated API failure")

    class _RaisingClient:
        messages = _RaisingMessages()

    client = AnthropicClient(client=_RaisingClient())
    response = client.generate(
        context=[Message(role="user", content="hi")],
        tools=[],
    )
    assert response.tool_calls == ()
    assert response.summary == ""
    assert response.usage is None


def test_generate_forwards_system_prompt_and_tools_to_sdk() -> None:
    fake = _FakeAnthropic()
    fake.messages.queue(
        _FakeResponse(content=[_FakeTextBlock(text="ok")], usage=_FakeUsage())
    )
    client = AnthropicClient(
        client=fake,
        config=AnthropicClientConfig(model="claude-sonnet-4-6", max_tokens=1024),
    )

    client.generate(
        context=[
            Message(role="system", content="You are a coding agent.", tag="initial_context"),
            Message(role="system", content="GLOBAL_RULES: rule one", tag="__adc_global_rules__"),
            Message(role="user", content="Begin."),
        ],
        tools=[],
    )

    assert len(fake.messages.calls) == 1
    call = fake.messages.calls[0]
    assert call["model"] == "claude-sonnet-4-6"
    assert call["max_tokens"] == 1024

    # System param is rendered as a single block list with cache_control
    # (caching enabled by default).
    system_param = call["system"]
    assert isinstance(system_param, list)
    assert len(system_param) == 1
    assert "GLOBAL_RULES" in system_param[0]["text"]
    assert "coding agent" in system_param[0]["text"]
    assert system_param[0]["cache_control"] == {"type": "ephemeral"}

    # Tool schema includes both our run_bash tool AND yield_to_architect
    # so Claude has a structured escape hatch when bash dispatch fails or
    # the spec is ambiguous (Phase 8.2.1 fix — Claude had no yield path
    # in the prior live run).
    tool_names = [t["name"] for t in call["tools"]]
    assert "run_bash" in tool_names
    assert "yield_to_architect" in tool_names

    # User message round-trips.
    api_messages = call["messages"]
    assert api_messages[0]["role"] == "user"
    assert "Begin." in api_messages[0]["content"]


def test_generate_maps_harness_tool_messages_to_user_blocks() -> None:
    """Harness ``tool`` role messages must become user messages for Anthropic."""
    fake = _FakeAnthropic()
    fake.messages.queue(_FakeResponse(content=[_FakeTextBlock(text="ok")], usage=_FakeUsage()))
    client = AnthropicClient(client=fake)

    client.generate(
        context=[
            Message(role="user", content="please list files"),
            Message(role="tool", content="tool=run_bash\nexit_code=0\noutput:\nfile1.py", tag="tool:run_bash"),
        ],
        tools=[],
    )

    api_messages = fake.messages.calls[0]["messages"]
    assert all(m["role"] == "user" for m in api_messages)
    # The tool result is wrapped so Claude sees it as tool output.
    assert "<tool_result>" in api_messages[1]["content"]
    assert "file1.py" in api_messages[1]["content"]


def test_generate_increments_call_counter_for_turn_index() -> None:
    fake = _FakeAnthropic()
    fake.messages.queue(_FakeResponse(content=[_FakeTextBlock(text="t1")], usage=_FakeUsage(input_tokens=10)))
    fake.messages.queue(_FakeResponse(content=[_FakeTextBlock(text="t2")], usage=_FakeUsage(input_tokens=20)))
    client = AnthropicClient(client=fake)

    r1 = client.generate(context=[Message(role="system", content="step_id=01", tag="initial_context")], tools=[])
    r2 = client.generate(context=[Message(role="system", content="step_id=01", tag="initial_context")], tools=[])

    assert r1.usage.turn_index == 0
    assert r2.usage.turn_index == 1


def test_generate_advertises_both_run_bash_and_yield_to_architect() -> None:
    """Phase 8.2.1 Bug 2: AnthropicClient must declare both tools to the SDK.

    The prior Phase 8.2 run wasted 8 turns because Claude only had run_bash
    and bash dispatch was broken; with no yield_to_architect tool, Claude
    couldn't structurally escalate. The yield_to_architect schema lives in
    src/adc_harness/circuit_breakers.py (<adc-harness-runtime-tool-01>) and
    must be advertised to the model on every generate() call.
    """
    fake = _FakeAnthropic()
    fake.messages.queue(_FakeResponse(content=[_FakeTextBlock(text="ok")], usage=_FakeUsage()))
    client = AnthropicClient(client=fake)
    client.generate(
        context=[Message(role="system", content="x", tag="initial_context")],
        tools=[],
    )
    tools_sent = fake.messages.calls[0]["tools"]
    names = {t["name"] for t in tools_sent}
    assert names == {"run_bash", "yield_to_architect"}, (
        f"expected both tools, got {names}"
    )

    # yield_to_architect must carry the canonical schema fields (reason enum
    # + detail required) so Claude knows the contract for invocation.
    yield_tool = next(t for t in tools_sent if t["name"] == "yield_to_architect")
    schema = yield_tool["input_schema"]
    assert "reason" in schema["required"]
    assert "detail" in schema["required"]
    assert "under_specified" in schema["properties"]["reason"]["enum"]


# -----------------------------------------------------------------------------
# Phase 8.2.2 — assistant-turn / tool_use_id correlation
# -----------------------------------------------------------------------------


def test_format_messages_emits_assistant_with_tool_use() -> None:
    """An assistant Message with content_blocks must round-trip into the SDK shape.

    Phase 8.2.2: the worker now appends an ``assistant`` Message after every
    generate(), carrying the verbatim tool_use blocks from the SDK
    response. The AnthropicClient must emit those as a proper assistant
    message in the API call so Claude sees its own prior turn.
    """
    fake = _FakeAnthropic()
    fake.messages.queue(_FakeResponse(content=[_FakeTextBlock(text="ok")], usage=_FakeUsage()))
    client = AnthropicClient(client=fake)

    assistant_blocks = (
        {"type": "text", "text": "I will run ls."},
        {
            "type": "tool_use",
            "id": "toolu_abc123",
            "name": "run_bash",
            "input": {"command": "ls"},
        },
    )
    client.generate(
        context=[
            Message(role="user", content="please list files"),
            Message(
                role="assistant",
                content_blocks=assistant_blocks,
                tag="assistant_turn",
            ),
            Message(
                role="user",
                content_blocks=(
                    {
                        "type": "tool_result",
                        "tool_use_id": "toolu_abc123",
                        "content": "file1.py\nfile2.py",
                    },
                ),
                tag="tool_results_turn",
            ),
        ],
        tools=[],
    )

    api_messages = fake.messages.calls[0]["messages"]
    # First message: user (the original prompt).
    assert api_messages[0]["role"] == "user"
    # Second message: assistant carrying both text and tool_use blocks
    # verbatim, with the tool_use id preserved.
    assert api_messages[1]["role"] == "assistant"
    assistant_content = api_messages[1]["content"]
    assert isinstance(assistant_content, list)
    block_types = [b["type"] for b in assistant_content]
    assert "text" in block_types
    assert "tool_use" in block_types
    tool_use_block = next(b for b in assistant_content if b["type"] == "tool_use")
    assert tool_use_block["id"] == "toolu_abc123"
    assert tool_use_block["name"] == "run_bash"
    assert tool_use_block["input"] == {"command": "ls"}


def test_format_messages_correlates_tool_use_ids() -> None:
    """User(tool_result) blocks must carry the originating tool_use_id verbatim.

    The Anthropic API enforces that every tool_result.tool_use_id must
    match a tool_use.id introduced by the immediately-prior assistant
    turn. The AnthropicClient must NOT rewrite, drop, or invent the id.
    """
    fake = _FakeAnthropic()
    fake.messages.queue(_FakeResponse(content=[_FakeTextBlock(text="ok")], usage=_FakeUsage()))
    client = AnthropicClient(client=fake)

    client.generate(
        context=[
            Message(role="user", content="kick off"),
            Message(
                role="assistant",
                content_blocks=(
                    {
                        "type": "tool_use",
                        "id": "toolu_xyz789",
                        "name": "run_bash",
                        "input": {"command": "echo hi"},
                    },
                ),
            ),
            Message(
                role="user",
                content_blocks=(
                    {
                        "type": "tool_result",
                        "tool_use_id": "toolu_xyz789",
                        "content": "hi\n",
                    },
                ),
            ),
        ],
        tools=[],
    )

    api_messages = fake.messages.calls[0]["messages"]
    # The user(tool_result) turn is last; its content must be a list with
    # exactly one tool_result block referencing the matching id.
    last_user = api_messages[-1]
    assert last_user["role"] == "user"
    content = last_user["content"]
    assert isinstance(content, list)
    tool_results = [b for b in content if b.get("type") == "tool_result"]
    assert len(tool_results) == 1
    assert tool_results[0]["tool_use_id"] == "toolu_xyz789"
    assert tool_results[0]["content"] == "hi\n"


def test_generate_populates_tool_use_id_on_tool_calls() -> None:
    """Each ToolCall extracted from a tool_use block must carry its id.

    Without this, the worker can't build a matching tool_result and the
    next API request fails with 400 tool_use_id mismatch.
    """
    fake = _FakeAnthropic()
    fake.messages.queue(
        _FakeResponse(
            content=[
                _FakeToolUseBlock(
                    name="run_bash",
                    input={"command": "ls"},
                    id="toolu_propagate_001",
                ),
            ],
            usage=_FakeUsage(input_tokens=10, output_tokens=5),
        )
    )
    client = AnthropicClient(client=fake)
    response = client.generate(
        context=[Message(role="system", content="step_id=zz", tag="initial_context")],
        tools=[],
    )
    assert len(response.tool_calls) == 1
    assert response.tool_calls[0].tool_use_id == "toolu_propagate_001"
    # And assistant_blocks should also carry the id verbatim so the worker
    # can re-emit the assistant turn faithfully.
    tool_use_blocks = [
        b for b in response.assistant_blocks if b.get("type") == "tool_use"
    ]
    assert len(tool_use_blocks) == 1
    assert tool_use_blocks[0]["id"] == "toolu_propagate_001"


def test_default_max_tokens_is_16000() -> None:
    """Phase 8.5.1: default ceiling bumped 4096 → 16000.

    The Phase 8.5 sweep saw a saturated 4096-token response truncate
    mid-tool-call on a single turn (output_tokens hit exactly 4096),
    producing zero parseable tool calls. 16K is the practical sweet spot
    for routine-coding turns; pricing is per emitted token so the bump
    only costs more on calls that actually need the headroom.
    """
    from src.adc_harness.clients.anthropic_client import (
        DEFAULT_MAX_TOKENS,
        AnthropicClientConfig,
    )

    assert DEFAULT_MAX_TOKENS == 16000
    assert AnthropicClientConfig().max_tokens == 16000


def test_generate_uses_config_max_tokens_by_default() -> None:
    fake = _FakeAnthropic()
    fake.messages.queue(_FakeResponse(content=[_FakeTextBlock(text="ok")], usage=_FakeUsage()))
    client = AnthropicClient(client=fake)  # uses default config (16000)
    client.generate(
        context=[Message(role="system", content="x", tag="initial_context")],
        tools=[],
    )
    assert fake.messages.calls[0]["max_tokens"] == 16000


def test_generate_max_tokens_per_call_override() -> None:
    """Per-step override (Phase 8.5.1) wins over the configured default.

    Worker passes ``step.max_tokens or None``; positive values override.
    """
    fake = _FakeAnthropic()
    fake.messages.queue(_FakeResponse(content=[_FakeTextBlock(text="ok")], usage=_FakeUsage()))
    client = AnthropicClient(
        client=fake,
        config=AnthropicClientConfig(max_tokens=8000),
    )
    client.generate(
        context=[Message(role="system", content="x", tag="initial_context")],
        tools=[],
        max_tokens=32000,  # per-call override
    )
    assert fake.messages.calls[0]["max_tokens"] == 32000


def test_generate_max_tokens_override_none_falls_back_to_config() -> None:
    """``max_tokens=None`` (or <=0) defers to ``self.config.max_tokens``."""
    fake = _FakeAnthropic()
    fake.messages.queue(_FakeResponse(content=[_FakeTextBlock(text="ok")], usage=_FakeUsage()))
    fake.messages.queue(_FakeResponse(content=[_FakeTextBlock(text="ok")], usage=_FakeUsage()))
    client = AnthropicClient(
        client=fake,
        config=AnthropicClientConfig(max_tokens=12345),
    )
    client.generate(
        context=[Message(role="system", content="x", tag="initial_context")],
        tools=[],
        max_tokens=None,  # explicit fallback
    )
    client.generate(
        context=[Message(role="system", content="x", tag="initial_context")],
        tools=[],
        max_tokens=0,  # zero = "no override"
    )
    assert fake.messages.calls[0]["max_tokens"] == 12345
    assert fake.messages.calls[1]["max_tokens"] == 12345


def test_generate_caching_disabled_renders_system_as_string() -> None:
    fake = _FakeAnthropic()
    fake.messages.queue(_FakeResponse(content=[_FakeTextBlock(text="ok")], usage=_FakeUsage()))
    client = AnthropicClient(
        client=fake,
        config=AnthropicClientConfig(enable_prompt_caching=False),
    )
    client.generate(
        context=[Message(role="system", content="hello", tag="initial_context")],
        tools=[],
    )
    # When caching disabled, system is a plain string (no cache_control block).
    assert isinstance(fake.messages.calls[0]["system"], str)
    assert fake.messages.calls[0]["system"] == "hello"
