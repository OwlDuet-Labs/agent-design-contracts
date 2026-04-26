"""Tests for MorphismEvaluator + Tracer wiring (Phase 8 instrumentation).

Validates Parity for:
- adc-harness-tracing-algo-01 (TurnTimingInstrumentation)
"""
from __future__ import annotations

import json
import pathlib
import subprocess
from collections import deque
from typing import Any

import pytest

from src.adc_harness.domain import ADCContract, SequenceStep
from src.adc_harness.router import DynamicModelRouter
from src.adc_harness.sandbox import SandboxedEnvironment
from src.adc_harness.state import WorkspaceManager
from src.adc_harness.tracing import (
    BlockEnded,
    BlockStarted,
    LLMUsage,
    NullTracer,
    Tracer,
    ToolCalled,
    ToolReturned,
    TurnEnded,
    TurnStarted,
    replay,
)
from src.adc_harness.verifier import CumulativeVerifier
from src.adc_harness.worker import LLMResponse, MorphismEvaluator, ToolCall


class _ScriptedClient:
    """Pre-scripted LLM client for tracing tests."""

    def __init__(self, responses: list[LLMResponse]) -> None:
        self._responses = deque(responses)

    def generate(
        self, context, tools  # noqa: ANN001
    ) -> LLMResponse:
        if not self._responses:
            return LLMResponse()
        return self._responses.popleft()


def _init_repo(path: pathlib.Path) -> str:
    path.mkdir(parents=True, exist_ok=True)
    cwd = str(path)
    subprocess.run(["git", "init", "-b", "main"], cwd=cwd, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@e.com"], cwd=cwd, check=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=cwd, check=True)
    subprocess.run(["git", "config", "commit.gpgsign", "false"], cwd=cwd, check=True)
    (path / "seed.txt").write_text("seed\n")
    subprocess.run(["git", "add", "seed.txt"], cwd=cwd, check=True)
    subprocess.run(["git", "commit", "-m", "seed"], cwd=cwd, check=True, capture_output=True)
    return cwd


def _make_evaluator(tmp_path, client, *, tracer=None, max_turns=4):
    cwd = _init_repo(tmp_path)
    sandbox = SandboxedEnvironment()
    workspace = WorkspaceManager(repo_root=cwd, sandbox=sandbox)
    verifier = CumulativeVerifier(repo_root=cwd, sandbox=sandbox)
    router = DynamicModelRouter({
        "planning": client, "complex_logic": client, "routine_coding": client,
    })
    return MorphismEvaluator(
        router=router, sandbox=sandbox, verifier=verifier, workspace=workspace,
        max_turns=max_turns, tracer=tracer,
    )


def _step(step_id: str, success_command: str = "true") -> SequenceStep:
    return SequenceStep(
        step_id=step_id, description="d", complexity="routine_coding",
        low_level_tools=("run_bash",), success_command=success_command,
    )


def _contract() -> ADCContract:
    return ADCContract(intent="test")


# adc-harness-tracing-algo-01
def test_default_tracer_is_null(tmp_path: pathlib.Path) -> None:
    """Constructing without a tracer argument uses NullTracer (no files)."""
    evaluator = _make_evaluator(tmp_path, _ScriptedClient([LLMResponse()]))
    assert isinstance(evaluator.tracer, NullTracer)


def test_evaluator_emits_block_started_and_ended(tmp_path: pathlib.Path) -> None:
    trace_dir = tmp_path / "trace"
    tracer = Tracer(trace_dir, run_id="w1")
    client = _ScriptedClient([LLMResponse(summary="ok")])
    evaluator = _make_evaluator(tmp_path / "repo", client, tracer=tracer)
    evaluator.evaluate_morphism(_step("01", "true"), _contract())
    tracer.close()
    timeline = replay(trace_dir / "run-w1.jsonl")
    starts = [e for e in timeline.events if isinstance(e, BlockStarted)]
    ends = [e for e in timeline.events if isinstance(e, BlockEnded)]
    assert len(starts) == 1
    assert len(ends) == 1
    assert starts[0].block_id == "01"
    assert ends[0].outcome_kind == "proof_success"


def test_evaluator_emits_turn_started_and_ended(tmp_path: pathlib.Path) -> None:
    trace_dir = tmp_path / "trace"
    tracer = Tracer(trace_dir, run_id="w2")
    client = _ScriptedClient([LLMResponse(summary="ok")])
    evaluator = _make_evaluator(tmp_path / "repo", client, tracer=tracer)
    evaluator.evaluate_morphism(_step("01", "true"), _contract())
    tracer.close()
    timeline = replay(trace_dir / "run-w2.jsonl")
    turn_starts = [e for e in timeline.events if isinstance(e, TurnStarted)]
    turn_ends = [e for e in timeline.events if isinstance(e, TurnEnded)]
    # At least one turn fired.
    assert len(turn_starts) >= 1
    assert len(turn_ends) >= 1
    assert turn_starts[0].block_id == "01"
    assert turn_starts[0].turn_index == 0


def test_evaluator_emits_tool_call_and_return(tmp_path: pathlib.Path) -> None:
    trace_dir = tmp_path / "trace"
    tracer = Tracer(trace_dir, run_id="w3")
    tool_call = ToolCall(name="run_bash", arguments={"command": "echo hello"})
    # First turn invokes the tool; verifier passes (success_command=true).
    client = _ScriptedClient([LLMResponse(tool_calls=(tool_call,), summary="ok")])
    evaluator = _make_evaluator(tmp_path / "repo", client, tracer=tracer)
    evaluator.evaluate_morphism(_step("01", "true"), _contract())
    tracer.close()
    timeline = replay(trace_dir / "run-w3.jsonl")
    tool_calls = [e for e in timeline.events if isinstance(e, ToolCalled)]
    tool_returns = [e for e in timeline.events if isinstance(e, ToolReturned)]
    assert len(tool_calls) == 1
    assert len(tool_returns) == 1
    assert tool_calls[0].tool_name == "run_bash"
    assert "echo hello" in tool_calls[0].args_summary
    assert tool_returns[0].exit_code == 0


def test_evaluator_emits_llm_usage_when_response_has_usage(
    tmp_path: pathlib.Path,
) -> None:
    """When LLMResponse.usage is populated, the evaluator emits the LLMUsage event."""
    trace_dir = tmp_path / "trace"
    tracer = Tracer(trace_dir, run_id="w4")
    usage = LLMUsage(
        block_id="01", turn_index=0, model="claude-opus-4",
        input_tokens=42, output_tokens=12, cost_usd=0.001,
    )
    client = _ScriptedClient([LLMResponse(summary="ok", usage=usage)])
    evaluator = _make_evaluator(tmp_path / "repo", client, tracer=tracer)
    evaluator.evaluate_morphism(_step("01", "true"), _contract())
    tracer.close()
    timeline = replay(trace_dir / "run-w4.jsonl")
    usages = [e for e in timeline.events if isinstance(e, LLMUsage)]
    assert len(usages) == 1
    assert usages[0].input_tokens == 42
    assert usages[0].model == "claude-opus-4"


def test_evaluator_does_not_emit_llm_usage_when_response_lacks_usage(
    tmp_path: pathlib.Path,
) -> None:
    trace_dir = tmp_path / "trace"
    tracer = Tracer(trace_dir, run_id="w5")
    client = _ScriptedClient([LLMResponse(summary="ok")])  # usage=None default
    evaluator = _make_evaluator(tmp_path / "repo", client, tracer=tracer)
    evaluator.evaluate_morphism(_step("01", "true"), _contract())
    tracer.close()
    timeline = replay(trace_dir / "run-w5.jsonl")
    usages = [e for e in timeline.events if isinstance(e, LLMUsage)]
    assert len(usages) == 0


def test_evaluator_block_ended_outcome_kind_for_type_mismatch(
    tmp_path: pathlib.Path,
) -> None:
    """A failing success_command exhausting MAX_TURNS yields outcome_kind=type_mismatch."""
    trace_dir = tmp_path / "trace"
    tracer = Tracer(trace_dir, run_id="w6")
    # Need responses for max_turns iterations; use varying outputs so thrashing doesn't trip.
    client = _ScriptedClient([LLMResponse(summary=f"t{i}") for i in range(4)])
    evaluator = _make_evaluator(tmp_path / "repo", client, tracer=tracer, max_turns=4)
    cmd = (
        'sh -c \'python3 -c "import random; print(random.randrange(10**12))"; exit 1\''
    )
    evaluator.evaluate_morphism(_step("01", cmd), _contract())
    tracer.close()
    timeline = replay(trace_dir / "run-w6.jsonl")
    ends = [e for e in timeline.events if isinstance(e, BlockEnded)]
    assert len(ends) == 1
    assert ends[0].outcome_kind == "type_mismatch"


def test_evaluator_with_null_tracer_creates_no_files(tmp_path: pathlib.Path) -> None:
    """Default-NullTracer path creates no trace files."""
    repo = tmp_path / "repo"
    client = _ScriptedClient([LLMResponse()])
    evaluator = _make_evaluator(repo, client)  # No tracer.
    evaluator.evaluate_morphism(_step("01", "true"), _contract())
    # Trace directory was not created.
    assert not (repo / ".adc").exists()


def test_evaluator_step_index_is_settable() -> None:
    """The runtime sets step_index before each call; default is 0."""
    # Just verify the constructor accepts the parameter and exposes it.
    from unittest.mock import MagicMock
    from src.adc_harness.tracing import NullTracer
    e = MorphismEvaluator(
        router=MagicMock(), sandbox=MagicMock(), verifier=MagicMock(),
        workspace=MagicMock(), tracer=NullTracer(), step_index=5,
    )
    assert e.step_index == 5
    e.step_index = 7
    assert e.step_index == 7


def test_llm_response_usage_field_optional() -> None:
    """LLMResponse defaults usage=None for backwards compat."""
    r = LLMResponse()
    assert r.usage is None
    r2 = LLMResponse(usage=LLMUsage())
    assert isinstance(r2.usage, LLMUsage)
