"""Tests for LLMResponse.usage extension and token-emission flow.

Validates Parity for:
- adc-harness-tracing-algo-03 (TokenAccounting)
"""
from __future__ import annotations

import dataclasses
import pathlib
import subprocess
from collections import deque

import pytest

from src.adc_harness.domain import ADCContract, SequenceStep
from src.adc_harness.router import DynamicModelRouter
from src.adc_harness.sandbox import SandboxedEnvironment
from src.adc_harness.state import WorkspaceManager
from src.adc_harness.tracing import LLMUsage, Tracer, replay
from src.adc_harness.verifier import CumulativeVerifier
from src.adc_harness.worker import LLMResponse, MorphismEvaluator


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


class _UsageClient:
    def __init__(self, responses: list[LLMResponse]) -> None:
        self._q = deque(responses)

    def generate(self, context, tools):  # noqa: ANN001
        return self._q.popleft() if self._q else LLMResponse()


# adc-harness-tracing-algo-03
def test_llm_response_extended_with_usage_field() -> None:
    """LLMResponse has a usage field defaulting to None."""
    fields = {f.name for f in dataclasses.fields(LLMResponse)}
    assert "usage" in fields
    assert LLMResponse().usage is None


def test_llm_response_remains_frozen_with_usage() -> None:
    response = LLMResponse(usage=LLMUsage(input_tokens=5))
    with pytest.raises(dataclasses.FrozenInstanceError):
        response.usage = None  # type: ignore[misc]


def test_llm_usage_emitted_per_successful_generate(tmp_path: pathlib.Path) -> None:
    """Each generate that returns a non-None usage produces one LLMUsage event."""
    repo = tmp_path / "repo"
    cwd = _init_repo(repo)
    trace_dir = tmp_path / "trace"
    tracer = Tracer(trace_dir, run_id="ta1")
    sandbox = SandboxedEnvironment()
    workspace = WorkspaceManager(repo_root=cwd, sandbox=sandbox)
    verifier = CumulativeVerifier(repo_root=cwd, sandbox=sandbox)
    usage = LLMUsage(model="claude-opus-4", input_tokens=10, output_tokens=5,
                     cost_usd=0.001)
    client = _UsageClient([LLMResponse(summary="ok", usage=usage)])
    router = DynamicModelRouter({"planning": client, "complex_logic": client,
                                  "routine_coding": client})
    evaluator = MorphismEvaluator(
        router=router, sandbox=sandbox, verifier=verifier, workspace=workspace,
        max_turns=4, tracer=tracer,
    )
    block = SequenceStep(step_id="01", description="d", complexity="routine_coding",
                         low_level_tools=("run_bash",), success_command="true")
    evaluator.evaluate_morphism(block, ADCContract(intent="t"))
    tracer.close()
    timeline = replay(trace_dir / "run-ta1.jsonl")
    usages = [e for e in timeline.events if isinstance(e, LLMUsage)]
    assert len(usages) == 1
    assert usages[0].model == "claude-opus-4"
    assert usages[0].input_tokens == 10


def test_no_llm_usage_event_when_response_has_none_usage(
    tmp_path: pathlib.Path,
) -> None:
    repo = tmp_path / "repo"
    cwd = _init_repo(repo)
    trace_dir = tmp_path / "trace"
    tracer = Tracer(trace_dir, run_id="ta2")
    sandbox = SandboxedEnvironment()
    workspace = WorkspaceManager(repo_root=cwd, sandbox=sandbox)
    verifier = CumulativeVerifier(repo_root=cwd, sandbox=sandbox)
    client = _UsageClient([LLMResponse(summary="ok")])  # No usage.
    router = DynamicModelRouter({"planning": client, "complex_logic": client,
                                  "routine_coding": client})
    evaluator = MorphismEvaluator(
        router=router, sandbox=sandbox, verifier=verifier, workspace=workspace,
        max_turns=4, tracer=tracer,
    )
    block = SequenceStep(step_id="01", description="d", complexity="routine_coding",
                         low_level_tools=("run_bash",), success_command="true")
    evaluator.evaluate_morphism(block, ADCContract(intent="t"))
    tracer.close()
    timeline = replay(trace_dir / "run-ta2.jsonl")
    usages = [e for e in timeline.events if isinstance(e, LLMUsage)]
    assert len(usages) == 0


def test_cost_locked_in_at_emission_time() -> None:
    """The cost on the emitted LLMUsage equals what was computed at emit time."""
    usage = LLMUsage.from_token_counts(
        block_id="01", turn_index=0, model="claude-sonnet-4",
        input_tokens=1_000_000, output_tokens=1_000_000,
    )
    # Sonnet: 3 input + 15 output per MTok = 18.
    assert usage.cost_usd == pytest.approx(18.0)
