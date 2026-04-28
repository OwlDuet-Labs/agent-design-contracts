"""Shared fixtures for SCBench plugin tests.

The fakes here mirror SCBench's Session / Model / Credential / UsageTracker
shapes with exactly the attributes our plugin consumes — no Pydantic, no
Docker, no real LLM calls. When SCBench is installed, the same plugin runs
against the real types in Stage 3.
"""
from __future__ import annotations

import pathlib
import subprocess
from dataclasses import dataclass, field
from typing import Any

import pytest

from src.adc_harness.scbench._scbench_shims import _ShimTokenUsage, _ShimUsageTracker


# ---------------------------------------------------------------------------
# Fake SCBench Session
# ---------------------------------------------------------------------------


@dataclass
class FakeSession:
    """Stand-in for slop_code.execution.session.Session.

    Exposes the single attribute our plugin's setup() reads:
    ``working_dir`` (a pathlib.Path).
    """

    working_dir: pathlib.Path


# ---------------------------------------------------------------------------
# Fake SCBench Model + Credential + Pricing
# ---------------------------------------------------------------------------


@dataclass
class FakePricing:
    input: float = 3.0
    output: float = 15.0
    cache_read: float = 0.30
    cache_write: float = 3.75


@dataclass
class FakeModel:
    name: str = "claude-sonnet-4-6"
    pricing: FakePricing = field(default_factory=FakePricing)


@dataclass
class FakeCredential:
    api_key: str = "sk-ant-test"


# ---------------------------------------------------------------------------
# Fake guarded_invoke
# ---------------------------------------------------------------------------


@dataclass
class FakeBudgetReport:
    triggered: bool = False
    reason: str = ""
    final_cost_usd: float = 0.0
    final_wall_seconds: float = 0.0


@pytest.fixture
def workspace_with_seed_repo(tmp_path: pathlib.Path) -> pathlib.Path:
    """Initialize a minimal git repo under tmp_path.

    Creates a tests/test_seed.py that passes, commits it, and returns the
    workspace path. Used by lifecycle tests that need a realistic
    starting state.
    """
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "tests").mkdir()
    (workspace / "tests" / "test_seed.py").write_text(
        "def test_seed():\n    assert 1 + 1 == 2\n"
    )
    subprocess.run(
        ["git", "init", "-q", "-b", "main"],
        cwd=workspace,
        check=True,
    )
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "add", "."],
        cwd=workspace,
        check=True,
    )
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-q", "-m", "seed"],
        cwd=workspace,
        check=True,
    )
    return workspace


@pytest.fixture
def fake_session(workspace_with_seed_repo: pathlib.Path) -> FakeSession:
    return FakeSession(working_dir=workspace_with_seed_repo)


# ---------------------------------------------------------------------------
# Fake usage tracker — exposes step() with the real signature
# ---------------------------------------------------------------------------


@pytest.fixture
def fake_usage_tracker() -> _ShimUsageTracker:
    return _ShimUsageTracker()


@pytest.fixture
def fake_token_usage() -> _ShimTokenUsage:
    return _ShimTokenUsage(input=100, output=50, cache_read=10, cache_write=2)
