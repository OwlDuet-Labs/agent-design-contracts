"""Tests for the ULL CLI entry point (src/adc_harness/library_loader/__main__.py).

This is the additive wiring point: the harness worker invokes ULL via the
existing ``run_bash`` tool as ``python -m adc_harness.library_loader verify ...``.
"""
from __future__ import annotations

import io
import json
from contextlib import redirect_stdout
from pathlib import Path

from src.adc_harness.library_loader.__main__ import main

_FIXTURE = Path(__file__).parent / "fixtures" / "simple_python_lib"
_CONTRACT = (
    Path(__file__).resolve().parents[2]
    / "contracts"
    / "harness"
    / "adc-library-loader-003.md"
)


def _run(argv: list[str]) -> tuple[int, str]:
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = main(argv)
    return code, buf.getvalue()


def test_verify_emits_json_result() -> None:
    code, out = _run(["verify", str(_FIXTURE), str(_CONTRACT)])
    assert code == 0
    payload = json.loads(out)
    assert "compliance_score" in payload
    assert payload["library"]["language"] == "python"
    assert payload["library"]["bridge"] == "direct_import"


def test_markers_emits_json_list() -> None:
    code, out = _run(["markers", str(_FIXTURE)])
    assert code == 0
    payload = json.loads(out)
    assert "fixture-lib-01" in payload["markers_found"]


def test_bad_usage_returns_2() -> None:
    assert _run(["verify", "only-one-arg"])[0] == 2
    assert _run([])[0] == 2
    assert _run(["bogus"])[0] == 2
