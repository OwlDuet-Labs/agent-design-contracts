"""Tests for src/adc_harness/library_loader/bridges/cli_fallback.py.

Validates Parity for:
- adc-library-loader-tool-06 (CLIFallback)

The CLI fallback shells out to language toolchains (cargo/go/javap). Those are
not assumed present in a clean checkout, so the tests use a stubbed sandbox to
verify parsing + graceful degradation without requiring any toolchain.
"""
from __future__ import annotations

from src.adc_harness.library_loader.bridges.cli_fallback import CLIFallback
from src.adc_harness.library_loader.metadata import (
    BridgeType,
    LanguageType,
    LibraryMetadata,
)
from src.adc_harness.sandbox import SandboxResult


class _StubSandbox:
    def __init__(self, exit_code: int, output: str) -> None:
        self._exit_code = exit_code
        self._output = output

    def run(self, cmd, cwd, timeout_s=None):  # noqa: ANN001, ARG002
        return SandboxResult(exit_code=self._exit_code, output=self._output)


def _meta(language: LanguageType) -> LibraryMetadata:
    return LibraryMetadata(
        path="/nonexistent",
        language=language,
        bridge=BridgeType.CLI_FALLBACK,
    )


# adc-library-loader-tool-06
def test_rust_cargo_metadata_parse() -> None:
    output = (
        '{"packages":[{"targets":[{"name":"mycrate"},{"name":"mybin"}]}]}'
    )
    bridge = CLIFallback(sandbox=_StubSandbox(0, output))
    assert bridge.introspect(_meta(LanguageType.RUST)) == ("mybin", "mycrate")


# adc-library-loader-tool-06
def test_go_list_json_parse() -> None:
    output = '{"Name":"main"}\n{"Name":"util"}\n'
    bridge = CLIFallback(sandbox=_StubSandbox(0, output))
    assert bridge.introspect(_meta(LanguageType.GO)) == ("main", "util")


# adc-library-loader-tool-06
def test_java_class_enumeration() -> None:
    output = "./com/example/Foo.class\n./com/example/Bar.class\n./Inner$1.class\n"
    bridge = CLIFallback(sandbox=_StubSandbox(0, output))
    assert bridge.introspect(_meta(LanguageType.JAVA)) == ("Bar", "Foo")


# adc-library-loader-tool-06
def test_toolchain_failure_degrades_to_empty() -> None:
    bridge = CLIFallback(sandbox=_StubSandbox(127, ""))
    assert bridge.introspect(_meta(LanguageType.RUST)) == ()


# adc-library-loader-tool-06
def test_non_cli_language_returns_empty() -> None:
    # Python is not a CLI-fallback language -> ().
    bridge = CLIFallback(sandbox=_StubSandbox(0, "irrelevant"))
    assert bridge.introspect(_meta(LanguageType.PYTHON)) == ()
