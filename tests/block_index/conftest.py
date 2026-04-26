"""Shared fixtures for block_index tests.

Each test that needs a workspace gets a freshly-initialized git repo so that
``rebuild_block_index`` can read ``HEAD`` and the staleness check has a real
SHA to compare against. Real filesystem, real git, real ripgrep — no mocks.
"""
from __future__ import annotations

import pathlib
import subprocess
import textwrap

import pytest


def _run(cmd: list[str], cwd: pathlib.Path) -> None:
    subprocess.run(cmd, cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def empty_workspace(tmp_path: pathlib.Path) -> pathlib.Path:
    """A bare git repo with a single seed commit, no contracts/ tree yet."""
    _run(["git", "init", "-q"], tmp_path)
    _run(["git", "config", "user.email", "test@example.com"], tmp_path)
    _run(["git", "config", "user.name", "Test"], tmp_path)
    _run(["git", "config", "commit.gpgsign", "false"], tmp_path)
    seed = tmp_path / "README.md"
    seed.write_text("# Test workspace\n")
    _run(["git", "add", "-A"], tmp_path)
    _run(["git", "commit", "-q", "-m", "seed"], tmp_path)
    return tmp_path


@pytest.fixture
def sample_workspace(empty_workspace: pathlib.Path) -> pathlib.Path:
    """A workspace with two contracts that share a Parity source path.

    The shared source means the two blocks should become neighbors after
    ``rebuild_block_index``. Both blocks have an ``ADC-IMPLEMENTS`` marker
    on the corresponding source file.
    """
    workspace = empty_workspace
    contracts_dir = workspace / "contracts" / "harness"
    contracts_dir.mkdir(parents=True, exist_ok=True)

    # Contract A.
    contract_a = contracts_dir / "alpha-001.md"
    contract_a.write_text(
        textwrap.dedent(
            """\
            ---
            contract_id: "alpha-001"
            title: "Alpha"
            ---

            ### [Tool: AlphaTool] <alpha-tool-01>
            Description of AlphaTool.

            **Parity:**
            - **Implementation Scope:** `src/alpha/core.py`
            - **Tests:** `tests/alpha/test_core.py`

            ### [DataModel: AlphaModel] <alpha-dm-01>
            Description of AlphaModel.

            **Parity:**
            - **Implementation Scope:** `src/alpha/core.py`
            - **Tests:**
              - `tests/alpha/test_models.py`
            """
        )
    )

    # Contract B (shares a test path with alpha-tool-01 below).
    contract_b = contracts_dir / "beta-002.md"
    contract_b.write_text(
        textwrap.dedent(
            """\
            ---
            contract_id: "beta-002"
            title: "Beta"
            ---

            ### [Tool: BetaTool] <beta-tool-01>
            Description of BetaTool.

            **Parity:**
            - **File:** `src/beta/runner.py`
            - **Tests:** `tests/alpha/test_core.py`
            """
        )
    )

    # Source/tests with markers.
    src_alpha = workspace / "src" / "alpha"
    src_alpha.mkdir(parents=True, exist_ok=True)
    (src_alpha / "core.py").write_text(
        textwrap.dedent(
            """\
            \"\"\"Alpha core module.\"\"\"

            # ADC-IMPLEMENTS: alpha-tool-01
            def run_alpha():
                return 42

            # ADC-IMPLEMENTS: alpha-dm-01
            class AlphaModel:
                value: int = 0
            """
        )
    )

    src_beta = workspace / "src" / "beta"
    src_beta.mkdir(parents=True, exist_ok=True)
    (src_beta / "runner.py").write_text(
        textwrap.dedent(
            """\
            # ADC-IMPLEMENTS: beta-tool-01
            def run_beta():
                return "beta"
            """
        )
    )

    tests_alpha = workspace / "tests" / "alpha"
    tests_alpha.mkdir(parents=True, exist_ok=True)
    (tests_alpha / "test_core.py").write_text(
        textwrap.dedent(
            """\
            # tests for <alpha-tool-01>
            def test_alpha_tool():
                assert True

            # references <beta-tool-01> for shared-Parity neighbor proof
            def test_beta_tool_via_shared_path():
                assert True
            """
        )
    )
    (tests_alpha / "test_models.py").write_text(
        textwrap.dedent(
            """\
            # references <alpha-dm-01> in this file
            def test_alpha_model():
                assert True
            """
        )
    )

    _run(["git", "add", "-A"], workspace)
    _run(["git", "commit", "-q", "-m", "sample"], workspace)
    return workspace
