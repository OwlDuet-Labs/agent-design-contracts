"""Tests for src/adc_harness/library_loader/marker_verifier.py.

Validates Parity for:
- adc-library-loader-tool-02 (MarkerVerifier)
- adc-library-loader-test-02 (Marker Verifier via Ripgrep)

These tests exercise BOTH the ripgrep path (when rg is on PATH) and the
stdlib-fallback path (forced by injecting a sandbox stub that reports rg as
absent). ``scan`` must return the same sorted, deduped tuple either way.
"""
from __future__ import annotations

from pathlib import Path

from src.adc_harness.library_loader.marker_verifier import MarkerVerifier
from src.adc_harness.sandbox import SandboxResult


class _RgAbsentSandbox:
    """Sandbox stub that always reports ``rg`` as command-not-found (exit 127).

    Forces ``MarkerVerifier.scan`` down the pure-stdlib fallback branch so the
    fallback is covered even on machines where rg is installed.
    """

    def run(self, cmd, cwd, timeout_s=None):  # noqa: ANN001, ARG002
        return SandboxResult(exit_code=127, output="")


def _write(path: Path, name: str, body: str) -> None:
    (path / name).write_text(body, encoding="utf-8")


# adc-library-loader-tool-02 / adc-library-loader-test-02
def test_finds_markers_in_python(tmp_path: Path) -> None:
    _write(tmp_path, "a.py", "# ADC-IMPLEMENTS: <alpha>\nx = 1\n")
    _write(tmp_path, "b.dart", "// ADC-IMPLEMENTS: <beta>\n")
    _write(tmp_path, "c.rs", "// ADC-IMPLEMENTS: <gamma>\n")
    # Real sandbox (rg if present, else its own fallback would 127 -> stdlib).
    found = MarkerVerifier().scan(str(tmp_path))
    assert found == ("alpha", "beta", "gamma")
    # And the forced-stdlib path yields identical output.
    forced = MarkerVerifier(sandbox=_RgAbsentSandbox()).scan(str(tmp_path))
    assert forced == ("alpha", "beta", "gamma")


# adc-library-loader-tool-02
def test_handles_no_markers(tmp_path: Path) -> None:
    _write(tmp_path, "plain.py", "x = 1\n")
    assert MarkerVerifier().scan(str(tmp_path)) == ()
    assert MarkerVerifier(sandbox=_RgAbsentSandbox()).scan(str(tmp_path)) == ()
    # Missing path is also () (never raises).
    assert MarkerVerifier().scan(str(tmp_path / "nope")) == ()


# adc-library-loader-tool-02
def test_deduplicates(tmp_path: Path) -> None:
    _write(tmp_path, "a.py", "# ADC-IMPLEMENTS: <dup>\n")
    _write(tmp_path, "b.py", "# ADC-IMPLEMENTS: <dup>\n")
    _write(tmp_path, "c.py", "# ADC-IMPLEMENTS: <other>\n# ADC-IMPLEMENTS: <dup>\n")
    result = MarkerVerifier(sandbox=_RgAbsentSandbox()).scan(str(tmp_path))
    # Deduplicated and sorted.
    assert result == ("dup", "other")
