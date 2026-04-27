"""End-to-end test for the Phase 8.2.1 Bug 1 fix: bash dispatch via shell.

The prior Phase 8.2 task-001 run failed because ``ToolCall.to_command()``
applied ``shlex.split`` to the LLM's bash command, then the sandbox
``execvp``'d the result directly. Heredocs, redirects (``>``, ``>>``),
pipes (``|``), boolean chains (``&&``), command substitution (``$(...)``),
and env-var expansion all broke — Claude's first turn hit
``cat: >: No such file or directory`` and never recovered.

The fix wraps run_bash dispatch as ``["bash", "-c", command]`` so the
shell parses the command. This test drives a single SequenceStep through
the real ``MorphismEvaluator`` + ``SandboxedEnvironment`` stack with a
ScriptedClient that issues each shell-construct flavor in turn, then
asserts the success_command sees the side-effects.

NO LLM calls — every response is a Python literal.
"""
from __future__ import annotations

import pathlib
import subprocess

import pytest

from src.adc_harness.domain import ADCContract, ProofSuccess, SequenceStep
from src.adc_harness.sandbox import SandboxedEnvironment
from src.adc_harness.state import WorkspaceManager
from src.adc_harness.verifier import CumulativeVerifier
from src.adc_harness.worker import LLMResponse, MorphismEvaluator, ToolCall

from ._scripted_client import ScriptedClient


def _init_repo(path: pathlib.Path) -> WorkspaceManager:
    cwd = str(path)
    subprocess.run(["git", "init", "-b", "main", "-q"], cwd=cwd, check=True)
    subprocess.run(["git", "config", "user.email", "test@e.com"], cwd=cwd, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=cwd, check=True)
    subprocess.run(["git", "config", "commit.gpgsign", "false"], cwd=cwd, check=True)
    (path / "seed").write_text("seed\n")
    subprocess.run(["git", "add", "seed"], cwd=cwd, check=True)
    subprocess.run(["git", "commit", "-m", "seed", "-q"], cwd=cwd, check=True)
    return WorkspaceManager(repo_root=cwd, sandbox=SandboxedEnvironment())


class _FixedRouter:
    """One-tier router so MorphismEvaluator can resolve a client."""

    def __init__(self, client) -> None:
        self._client = client

    def route(self, _complexity: str):
        return self._client


def _bash(cmd: str) -> ToolCall:
    return ToolCall(name="run_bash", arguments={"command": cmd})


def test_run_bash_dispatch_handles_heredoc(tmp_path) -> None:
    """A heredoc that writes a Python file must succeed; pre-fix it failed."""
    workspace = _init_repo(tmp_path)
    sandbox = SandboxedEnvironment()
    verifier = CumulativeVerifier(repo_root=workspace.repo_root, sandbox=sandbox)

    heredoc_call = _bash(
        "cat > greet.py <<'PYEOF'\n"
        "def greet(name):\n"
        "    return f'hello {name}'\n"
        "PYEOF"
    )
    client = ScriptedClient(
        [LLMResponse(tool_calls=(heredoc_call,), summary="wrote greet.py")]
    )

    evaluator = MorphismEvaluator(
        router=_FixedRouter(client),
        sandbox=sandbox,
        verifier=verifier,
        workspace=workspace,
        max_turns=2,
    )
    step = SequenceStep(
        step_id="01_heredoc",
        description="write greet.py via heredoc",
        complexity="routine_coding",
        low_level_tools=("run_bash",),
        # Verify the file exists and has expected content. ``test`` is shell-y
        # so use a python check that does not need any shell features the
        # verifier doesn't support today (verifier still uses shlex.split).
        success_command="python3 -c \"import pathlib;assert 'hello' in pathlib.Path('greet.py').read_text()\"",
    )
    result = evaluator.evaluate_morphism(step, ADCContract(intent="t"))
    assert isinstance(result, ProofSuccess), f"expected ProofSuccess, got {result!r}"
    # Confirm the heredoc actually wrote the file.
    assert (tmp_path / "greet.py").read_text().startswith("def greet")


def test_run_bash_dispatch_handles_redirect_and_pipe(tmp_path) -> None:
    """Redirect ``>`` plus pipe ``|`` in a single bash invocation must work."""
    workspace = _init_repo(tmp_path)
    sandbox = SandboxedEnvironment()
    verifier = CumulativeVerifier(repo_root=workspace.repo_root, sandbox=sandbox)

    # printf line | grep -c word > out.txt — needs both pipe and redirect.
    pipe_call = _bash("printf 'one\\ntwo\\nthree\\n' | grep -c 'two' > out.txt")
    client = ScriptedClient(
        [LLMResponse(tool_calls=(pipe_call,), summary="counted matches")]
    )

    evaluator = MorphismEvaluator(
        router=_FixedRouter(client),
        sandbox=sandbox,
        verifier=verifier,
        workspace=workspace,
        max_turns=2,
    )
    step = SequenceStep(
        step_id="02_pipe",
        description="pipe + redirect",
        complexity="routine_coding",
        low_level_tools=("run_bash",),
        success_command="python3 -c \"assert open('out.txt').read().strip() == '1'\"",
    )
    result = evaluator.evaluate_morphism(step, ADCContract(intent="t"))
    assert isinstance(result, ProofSuccess), f"expected ProofSuccess, got {result!r}"


def test_run_bash_dispatch_handles_boolean_chain(tmp_path) -> None:
    """``&&`` chain across two filesystem ops must execute both."""
    workspace = _init_repo(tmp_path)
    sandbox = SandboxedEnvironment()
    verifier = CumulativeVerifier(repo_root=workspace.repo_root, sandbox=sandbox)

    chain_call = _bash("mkdir -p sub && echo done > sub/marker.txt")
    client = ScriptedClient(
        [LLMResponse(tool_calls=(chain_call,), summary="created dir + marker")]
    )

    evaluator = MorphismEvaluator(
        router=_FixedRouter(client),
        sandbox=sandbox,
        verifier=verifier,
        workspace=workspace,
        max_turns=2,
    )
    step = SequenceStep(
        step_id="03_chain",
        description="&& chain",
        complexity="routine_coding",
        low_level_tools=("run_bash",),
        success_command="python3 -c \"import pathlib;assert pathlib.Path('sub/marker.txt').read_text().strip() == 'done'\"",
    )
    result = evaluator.evaluate_morphism(step, ADCContract(intent="t"))
    assert isinstance(result, ProofSuccess), f"expected ProofSuccess, got {result!r}"


def test_run_bash_dispatch_handles_command_substitution(tmp_path) -> None:
    """``$(...)`` must be expanded by the shell, not passed verbatim."""
    workspace = _init_repo(tmp_path)
    sandbox = SandboxedEnvironment()
    verifier = CumulativeVerifier(repo_root=workspace.repo_root, sandbox=sandbox)

    # If $(echo X) is *not* expanded, the file's content will be literally
    # "$(echo X)" and the assertion below will fail.
    subst_call = _bash("echo \"value=$(echo abc)\" > subst.txt")
    client = ScriptedClient(
        [LLMResponse(tool_calls=(subst_call,), summary="wrote subst.txt")]
    )

    evaluator = MorphismEvaluator(
        router=_FixedRouter(client),
        sandbox=sandbox,
        verifier=verifier,
        workspace=workspace,
        max_turns=2,
    )
    step = SequenceStep(
        step_id="04_subst",
        description="command substitution",
        complexity="routine_coding",
        low_level_tools=("run_bash",),
        success_command="python3 -c \"assert open('subst.txt').read().strip() == 'value=abc'\"",
    )
    result = evaluator.evaluate_morphism(step, ADCContract(intent="t"))
    assert isinstance(result, ProofSuccess), f"expected ProofSuccess, got {result!r}"
