"""Unit tests for block_index parser and marker_scan algorithms.

Covers:
- ``discover_blocks`` finds every ``### [Type: Name] <ID>`` heading.
- Line-number bounds (``contract_lineno_start`` / ``..._end``) are correct.
- Parity sections populate ``parity_sources`` and ``parity_tests``.
- Blocks without Parity sections have empty path tuples.
- ``scan_implements_markers`` finds canonical and bare-id markers.
- Dangling markers are recorded as ``ParseError``.
- Missing files are silently skipped (not parse errors).
- Subprocess invocations route through ``SandboxedEnvironment`` when ripgrep is present.
"""
from __future__ import annotations

import pathlib
import textwrap

from src.adc_harness.block_index.marker_scan import (
    MARKER_REGEX,
    scan_implements_markers,
)
from src.adc_harness.block_index.parser import discover_blocks
from src.adc_harness.sandbox import SandboxedEnvironment


def _write_contract(workspace: pathlib.Path, body: str) -> pathlib.Path:
    contracts_dir = workspace / "contracts"
    contracts_dir.mkdir(parents=True, exist_ok=True)
    path = contracts_dir / "demo.md"
    path.write_text(body)
    return path


def test_discover_blocks_finds_all_headings(tmp_path: pathlib.Path) -> None:
    contract = _write_contract(
        tmp_path,
        textwrap.dedent(
            """\
            # Title

            ### [Tool: First] <demo-tool-01>
            Body 1.

            ### [DataModel: Second] <demo-dm-01>
            Body 2.

            ### [Algorithm: Third] <demo-algo-01>
            Body 3.
            """
        ),
    )
    records = discover_blocks(contract, workspace_root=tmp_path)
    ids = [r.block_id for r in records]
    assert ids == ["demo-tool-01", "demo-dm-01", "demo-algo-01"]
    assert records[0].block_type == "Tool"
    assert records[1].block_type == "DataModel"
    assert records[2].block_type == "Algorithm"


def test_discover_blocks_records_lineno_bounds(tmp_path: pathlib.Path) -> None:
    contract = _write_contract(
        tmp_path,
        textwrap.dedent(
            """\
            # Title
            line2

            ### [Tool: A] <a-01>
            body of A line 4
            body of A line 5

            ### [Tool: B] <b-01>
            body of B line 8
            """
        ),
    )
    records = discover_blocks(contract, workspace_root=tmp_path)
    a, b = records
    assert a.contract_lineno_start == 4
    # B starts at line 8, so A ends on line 7.
    assert a.contract_lineno_end == 7
    assert b.contract_lineno_start == 8
    # Last block runs to EOF.
    assert b.contract_lineno_end >= 9


def test_attach_parity_extracts_implementation_scope(tmp_path: pathlib.Path) -> None:
    contract = _write_contract(
        tmp_path,
        textwrap.dedent(
            """\
            ### [Tool: A] <a-01>
            **Parity:**
            - **Implementation Scope:** `src/a.py`
            - **Tests:** `tests/test_a.py`
            """
        ),
    )
    records = discover_blocks(contract, workspace_root=tmp_path)
    rec = records[0]
    assert any(p.name == "a.py" for p in rec.parity_sources)
    assert any(p.name == "test_a.py" for p in rec.parity_tests)


def test_attach_parity_extracts_test_paths(tmp_path: pathlib.Path) -> None:
    contract = _write_contract(
        tmp_path,
        textwrap.dedent(
            """\
            ### [Tool: A] <a-01>
            **Parity:**
            - **Implementation Scope:** `src/a.py`
            - **Tests:**
              - `tests/test_a_one.py`
              - `tests/test_a_two.py`
            """
        ),
    )
    records = discover_blocks(contract, workspace_root=tmp_path)
    test_names = sorted(p.name for p in records[0].parity_tests)
    assert test_names == ["test_a_one.py", "test_a_two.py"]


def test_attach_parity_supports_file_marker(tmp_path: pathlib.Path) -> None:
    contract = _write_contract(
        tmp_path,
        textwrap.dedent(
            """\
            ### [Tool: A] <a-01>
            **Parity:**
            - **File:** `src/a.py`
            - **Tests:** `tests/test_a.py`
            """
        ),
    )
    records = discover_blocks(contract, workspace_root=tmp_path)
    assert any(p.name == "a.py" for p in records[0].parity_sources)


def test_blocks_without_parity_have_empty_paths(tmp_path: pathlib.Path) -> None:
    contract = _write_contract(
        tmp_path,
        textwrap.dedent(
            """\
            ### [Rationale: Why] <rat-01>
            Just rationale, no Parity section here.
            """
        ),
    )
    records = discover_blocks(contract, workspace_root=tmp_path)
    assert records[0].parity_sources == ()
    assert records[0].parity_tests == ()


def test_marker_scan_finds_canonical_form(tmp_path: pathlib.Path) -> None:
    contract = _write_contract(
        tmp_path,
        textwrap.dedent(
            """\
            ### [Tool: A] <a-01>
            **Parity:**
            - **Implementation Scope:** `src/a.py`
            """
        ),
    )
    src = tmp_path / "src" / "a.py"
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_text("# ADC-IMPLEMENTS: <a-01>\ndef f(): return 1\n")
    records = discover_blocks(contract, workspace_root=tmp_path)
    sandbox = SandboxedEnvironment(default_timeout_s=30)
    result = scan_implements_markers(records, workspace_root=tmp_path, sandbox=sandbox)
    assert result.records[0].implements_markers
    assert result.records[0].implements_markers[0].lineno == 1
    assert "a-01" in result.records[0].implements_markers[0].context_line


def test_marker_scan_finds_bare_id_form(tmp_path: pathlib.Path) -> None:
    contract = _write_contract(
        tmp_path,
        textwrap.dedent(
            """\
            ### [Tool: A] <a-01>
            **Parity:**
            - **Implementation Scope:** `src/a.py`
            """
        ),
    )
    src = tmp_path / "src" / "a.py"
    src.parent.mkdir(parents=True, exist_ok=True)
    # Bare form: no angle brackets.
    src.write_text("# ADC-IMPLEMENTS: a-01\n")
    records = discover_blocks(contract, workspace_root=tmp_path)
    result = scan_implements_markers(records, workspace_root=tmp_path)
    assert len(result.records[0].implements_markers) == 1


def test_marker_scan_records_dangling_marker_as_parse_error(
    tmp_path: pathlib.Path,
) -> None:
    contract = _write_contract(
        tmp_path,
        textwrap.dedent(
            """\
            ### [Tool: A] <a-01>
            **Parity:**
            - **Implementation Scope:** `src/a.py`
            """
        ),
    )
    src = tmp_path / "src" / "a.py"
    src.parent.mkdir(parents=True, exist_ok=True)
    # Marker references an unknown id.
    src.write_text("# ADC-IMPLEMENTS: <ghost-99>\n")
    records = discover_blocks(contract, workspace_root=tmp_path)
    result = scan_implements_markers(records, workspace_root=tmp_path)
    assert any("ghost-99" in pe.message for pe in result.parse_errors)


def test_marker_scan_skips_missing_files(tmp_path: pathlib.Path) -> None:
    contract = _write_contract(
        tmp_path,
        textwrap.dedent(
            """\
            ### [Tool: A] <a-01>
            **Parity:**
            - **Implementation Scope:** `src/a.py`
            """
        ),
    )
    # Note: src/a.py does not exist.
    records = discover_blocks(contract, workspace_root=tmp_path)
    result = scan_implements_markers(records, workspace_root=tmp_path)
    # No markers found; no parse errors for a missing file (it's not malformed,
    # just absent — common pre-implementation state).
    assert result.parse_errors == ()
    assert result.records[0].implements_markers == ()


def test_marker_scan_routes_through_sandbox(
    tmp_path: pathlib.Path, monkeypatch
) -> None:
    """The sandbox is the only subprocess pathway used for ripgrep invocations."""
    contract = _write_contract(
        tmp_path,
        textwrap.dedent(
            """\
            ### [Tool: A] <a-01>
            **Parity:**
            - **Implementation Scope:** `src/a.py`
            """
        ),
    )
    src = tmp_path / "src" / "a.py"
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_text("# ADC-IMPLEMENTS: <a-01>\n")
    records = discover_blocks(contract, workspace_root=tmp_path)

    invocations: list[list[str]] = []

    class TrackingSandbox(SandboxedEnvironment):
        def run(self, cmd, cwd, timeout_s=None):  # type: ignore[override]
            invocations.append(list(cmd))
            return super().run(cmd, cwd=cwd, timeout_s=timeout_s)

    sandbox = TrackingSandbox(default_timeout_s=30)
    scan_implements_markers(records, workspace_root=tmp_path, sandbox=sandbox)
    # If rg is installed, invocations should have at least one rg call.
    # If rg is missing, the pure-Python fallback runs and there will be no
    # subprocess calls — both are valid per contract edge cases.
    import shutil

    if shutil.which("rg") is not None:
        assert any(c[0] == "rg" for c in invocations), invocations


def test_marker_regex_unit() -> None:
    """Quick sanity on the canonical marker regex."""
    m = MARKER_REGEX.search("# ADC-IMPLEMENTS: <foo-bar-01>")
    assert m and m.group(1) == "foo-bar-01"
    m = MARKER_REGEX.search("# ADC-IMPLEMENTS: foo-bar-01")
    assert m and m.group(1) == "foo-bar-01"
    assert MARKER_REGEX.search("nothing here") is None
