"""Tests for src/adc_harness/library_loader/bridges/rpc_bridge.py.

Validates Parity for:
- adc-library-loader-tool-05 (RPCBridge)

Dart-test decision (Phase 10): SKIP-WITHOUT-A-BUILT-BINARY.
--------------------------------------------------------------
The Dart fixture ships as SOURCE ONLY (no `dart pub get`, no compiled binary).
The live-Dart RPC round-trip test is skipped unless BOTH (a) msgpack is
installed (the ``[rpc]`` extra) AND (b) a ``dart`` binary is on PATH. This is
the fix for PR #8's 8 failing Dart tests: a clean checkout has no Dart SDK, so
those tests must not fail — they skip. The graceful-degradation behavior the
contract actually cares about (tool-05: "a non-responsive child yields ()") is
verified UNCONDITIONALLY below without needing a Dart toolchain.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from src.adc_harness.library_loader.bridges import rpc_bridge as rpc_mod
from src.adc_harness.library_loader.bridges.rpc_bridge import RPCBridge
from src.adc_harness.library_loader.metadata import (
    BridgeType,
    LanguageType,
    LibraryMetadata,
)
from src.adc_harness.sandbox import SandboxResult

_FIXTURE = Path(__file__).parent / "fixtures" / "dart_simple_math"

_HAS_MSGPACK = rpc_mod._msgpack_available()
_HAS_DART = shutil.which("dart") is not None


def _dart_meta() -> LibraryMetadata:
    return LibraryMetadata(
        name="dart_simple_math",
        path=str(_FIXTURE),
        language=LanguageType.DART,
        bridge=BridgeType.RPC_SUBPROCESS,
    )


# adc-library-loader-tool-05 — always runs (no toolchain needed).
def test_msgpack_absent_degrades_to_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    # Force the "msgpack not installed" branch: introspect must return ()
    # rather than raising or crashing — the observable-degradation contract.
    monkeypatch.setattr(rpc_mod, "_msgpack_available", lambda: False)
    assert RPCBridge().introspect(_dart_meta()) == ()


# adc-library-loader-tool-05 — always runs.
def test_no_server_entry_point_degrades_to_empty(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(rpc_mod, "_msgpack_available", lambda: True)
    meta = LibraryMetadata(
        path=str(tmp_path),  # empty dir, no bin/serve.dart
        language=LanguageType.DART,
        bridge=BridgeType.RPC_SUBPROCESS,
    )
    assert RPCBridge().introspect(meta) == ()


# adc-library-loader-tool-05 — always runs (stubbed sandbox, no real Dart).
def test_parses_symbol_list_from_stubbed_server(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(rpc_mod, "_msgpack_available", lambda: True)

    class _StubSandbox:
        def run(self, cmd, cwd, timeout_s=None):  # noqa: ANN001, ARG002
            return SandboxResult(exit_code=0, output='["add", "multiply", "divide"]')

    symbols = RPCBridge(sandbox=_StubSandbox()).introspect(_dart_meta())
    assert symbols == ("add", "divide", "multiply")


# adc-library-loader-tool-05 — the live Dart path. SKIPPED without toolchain.
@pytest.mark.skipif(
    not (_HAS_MSGPACK and _HAS_DART),
    reason=(
        "Dart RPC round-trip needs msgpack ([rpc] extra) AND a dart binary "
        "on PATH; the fixture is source-only and not built. Skip-without-built-"
        "binary keeps a clean checkout green (Phase 10 Dart-test decision)."
    ),
)
def test_dart_rpc_live_list_symbols() -> None:
    symbols = RPCBridge().introspect(_dart_meta())
    # The fixture's serve.dart prints ["add","multiply","divide"] in
    # list-symbols mode. If dart runs it, we get those symbols back.
    assert set(symbols) == {"add", "multiply", "divide"}
