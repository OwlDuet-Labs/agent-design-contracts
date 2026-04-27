"""Production ``runtime_factory`` that binds the harness to ``AnthropicClient``.

Used by the ``python -m adc_harness.runtime`` entry point when no test
seam supplies a factory. Reads:

- ``ANTHROPIC_API_KEY``     — passed through by ``guarded_invoke`` from
  ``ANTHROPIC_ITERATE_BENCH_API_KEY`` for live runs.
- ``ADC_HARNESS_TRACE_DIR`` — set by ``guarded_invoke`` so the watcher and
  this runtime agree on the JSONL location.
- ``ADC_HARNESS_RUN_ID``    — set by ``guarded_invoke``; identifies the
  trace file (``run-<id>.jsonl``).

If those env vars are missing we fall back to ``.adc/trace/`` and a uuid
``run_id`` so the runtime is also usable outside ``guarded_invoke``.

The factory itself is a thin function (`build_default_runtime`) so the
wiring can be unit-tested without invoking the CLI. The CLI seam wraps it
in the ``runtime_factory`` signature ``(contract, repo_root) -> HarnessRuntime``.
"""
from __future__ import annotations

import os
import pathlib
import uuid

from ..domain import ADCContract
from ..router import DynamicModelRouter
from ..runtime import HarnessRuntime
from ..sandbox import SandboxedEnvironment
from ..state import WorkspaceManager
from ..tracing import NullTracer, Tracer
from ..verifier import CumulativeVerifier
from ..worker import MorphismEvaluator
from .anthropic_client import AnthropicClient, AnthropicClientConfig


_ENV_TRACE_DIR: str = "ADC_HARNESS_TRACE_DIR"
_ENV_RUN_ID: str = "ADC_HARNESS_RUN_ID"
_ENV_API_KEY: str = "ANTHROPIC_API_KEY"
_ENV_MAX_TURNS: str = "ADC_HARNESS_MAX_TURNS"

# Phase 8.2.1 Bug 3 kill-switch. Tests set this in tests/conftest.py so that
# even if a test accidentally invokes ``python -m adc_harness.runtime`` (or
# triggers any code path that lands in this factory), the production LLM
# client is never constructed and no live API call can occur. Live runs leave
# this unset; production callers (``run_live.py``, ``guarded_invoke``) do not
# set it.
_ENV_KILL_SWITCH: str = "ADC_HARNESS_DISABLE_PRODUCTION_FACTORY"

_DEFAULT_MAX_TURNS: int = 8


def _resolve_tracer(repo_root: str):  # noqa: ANN001 — Tracer | NullTracer
    """Build a Tracer pointed at the env-supplied trace dir, or NullTracer."""
    trace_dir_raw = os.environ.get(_ENV_TRACE_DIR)
    run_id = os.environ.get(_ENV_RUN_ID, "") or uuid.uuid4().hex
    if not trace_dir_raw:
        # Fall back to .adc/trace inside the repo root so traces stay
        # workspace-linear per [Constraint: Trace Linear with Workspace].
        trace_dir = pathlib.Path(repo_root) / ".adc" / "trace"
    else:
        trace_dir = pathlib.Path(trace_dir_raw)
    try:
        return Tracer(trace_dir=trace_dir, run_id=run_id)
    except Exception:  # noqa: BLE001 — additive observability degrades to NullTracer
        return NullTracer()


def _resolve_max_turns() -> int:
    raw = os.environ.get(_ENV_MAX_TURNS)
    if not raw:
        return _DEFAULT_MAX_TURNS
    try:
        parsed = int(raw)
        if parsed > 0:
            return parsed
    except ValueError:
        pass
    return _DEFAULT_MAX_TURNS


def build_default_runtime(contract: ADCContract, repo_root: str) -> HarnessRuntime:
    """Build a production HarnessRuntime backed by AnthropicClient.

    The same client instance is registered for all three complexity tiers
    (planning / complex_logic / routine_coding). For Phase 8.2 we route
    everything to Sonnet 4.6 to keep cost bounded; tier-specific routing
    (e.g., Opus for planning) is a Phase 8.3+ concern.

    Refuses to construct the production client when the
    ``ADC_HARNESS_DISABLE_PRODUCTION_FACTORY`` env var is set (Phase 8.2.1
    Bug 3 kill-switch). Tests turn this on globally via tests/conftest.py
    so no test path can accidentally fire a real API call.
    """
    if os.environ.get(_ENV_KILL_SWITCH):
        raise RuntimeError(
            "build_default_runtime refuses to construct an LLM client: "
            f"{_ENV_KILL_SWITCH}=1 is set. This kill-switch is enabled in "
            "the test environment to prevent accidental live API calls "
            "(Phase 8.2.1 Bug 3). Unset it for production runs."
        )
    api_key = os.environ.get(_ENV_API_KEY, "")
    config = AnthropicClientConfig()
    client = AnthropicClient(api_key=api_key, config=config)

    sandbox = SandboxedEnvironment()
    workspace = WorkspaceManager(repo_root=repo_root, sandbox=sandbox)
    verifier = CumulativeVerifier(repo_root=repo_root, sandbox=sandbox)
    router = DynamicModelRouter(
        {
            "planning": client,
            "complex_logic": client,
            "routine_coding": client,
        }
    )
    tracer = _resolve_tracer(repo_root)
    worker = MorphismEvaluator(
        router=router,
        sandbox=sandbox,
        verifier=verifier,
        workspace=workspace,
        max_turns=_resolve_max_turns(),
        tracer=tracer,
    )
    return HarnessRuntime(
        worker=worker, workspace=workspace, verifier=verifier, tracer=tracer
    )


__all__ = ["build_default_runtime"]
