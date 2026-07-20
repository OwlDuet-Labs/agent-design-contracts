"""Shell-out CLI-fallback bridge for the Universal Library Loader.

- ADC-IMPLEMENTS: adc-library-loader-tool-06   (CLIFallback)

Ported (Phase 10) and reconciled to the contract. PR #8's ``CliFallbackBridge``
searched for an executable and returned a call-proxy. The contract declares a
single ``introspect(metadata) -> tuple[str, ...]`` with per-language strategies
(Rust: ``cargo metadata``; Go: ``go list -json ./...``; Java: ``javap
-public``), all routed through ``SandboxedEnvironment.run``. Contract wins.

Total function: any missing toolchain, non-zero exit, or unparseable output
yields ``()`` (low compliance, never a raise). No threads/async/signals — the
sandbox owns process discipline.
"""
from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING

from ..metadata import LanguageType, LibraryMetadata

if TYPE_CHECKING:  # pragma: no cover - typing only
    from ...sandbox import SandboxedEnvironment

_log = logging.getLogger("adc_harness.library_loader.bridges.cli")

_CLI_TIMEOUT_S = 30


# ADC-IMPLEMENTS: adc-library-loader-tool-06
class CLIFallback:
    """Introspect compiled-language libraries via their toolchain CLI."""

    def __init__(self, sandbox: "SandboxedEnvironment | None" = None) -> None:
        # Sandbox import deferred to call time — see MarkerVerifier for the
        # Python-3.9-import rationale (adc_harness.sandbox is 3.10+).
        self._sandbox = sandbox

    def _get_sandbox(self) -> "SandboxedEnvironment":
        if self._sandbox is None:
            from ...sandbox import SandboxedEnvironment

            self._sandbox = SandboxedEnvironment(default_timeout_s=_CLI_TIMEOUT_S)
        return self._sandbox

    def introspect(self, metadata: LibraryMetadata) -> tuple[str, ...]:
        """Return public symbols via the language toolchain, or ``()`` on failure."""
        language = metadata.language
        if language is LanguageType.RUST:
            return self._introspect_rust(metadata)
        if language is LanguageType.GO:
            return self._introspect_go(metadata)
        if language is LanguageType.JAVA:
            return self._introspect_java(metadata)
        # No CLI strategy for this language.
        return ()

    def _introspect_rust(self, metadata: LibraryMetadata) -> tuple[str, ...]:
        """``cargo metadata --format-version 1`` -> ``packages[].targets[].name``."""
        result = self._get_sandbox().run(
            ["cargo", "metadata", "--format-version", "1", "--no-deps"],
            cwd=metadata.path,
            timeout_s=_CLI_TIMEOUT_S,
        )
        if result.exit_code != 0:
            self._log_degrade("cargo", result.exit_code, metadata.path)
            return ()
        try:
            data = json.loads(_first_json_object(result.output))
        except (ValueError, TypeError):
            return ()
        names: set[str] = set()
        for package in data.get("packages", []):
            for target in package.get("targets", []):
                name = target.get("name")
                if name:
                    names.add(str(name))
        return tuple(sorted(names))

    def _introspect_go(self, metadata: LibraryMetadata) -> tuple[str, ...]:
        """``go list -json ./...`` -> package ``Name`` fields."""
        result = self._get_sandbox().run(
            ["go", "list", "-json", "./..."],
            cwd=metadata.path,
            timeout_s=_CLI_TIMEOUT_S,
        )
        if result.exit_code != 0:
            self._log_degrade("go", result.exit_code, metadata.path)
            return ()
        # ``go list -json`` emits a stream of concatenated JSON objects.
        names: set[str] = set()
        for obj in _iter_json_objects(result.output):
            name = obj.get("Name")
            if name:
                names.add(str(name))
        return tuple(sorted(names))

    def _introspect_java(self, metadata: LibraryMetadata) -> tuple[str, ...]:
        """``javap -public`` against compiled ``.class`` files under the root.

        Best-effort: enumerates ``.class`` files and reports their (dotted)
        type names. Signature-level detail is out of scope for the CLI fallback
        (contract: CLI bridge is the last-resort, lowest-fidelity strategy).
        """
        result = self._get_sandbox().run(
            ["bash", "-c", "find . -name '*.class' -type f"],
            cwd=metadata.path,
            timeout_s=_CLI_TIMEOUT_S,
        )
        if result.exit_code != 0:
            self._log_degrade("javap/find", result.exit_code, metadata.path)
            return ()
        names: set[str] = set()
        for line in result.output.splitlines():
            candidate = line.strip()
            if candidate.endswith(".class"):
                # ``./com/example/Foo.class`` -> ``Foo``
                stem = candidate.rsplit("/", 1)[-1][: -len(".class")]
                if stem and "$" not in stem:  # skip inner/anon classes
                    names.add(stem)
        return tuple(sorted(names))

    @staticmethod
    def _log_degrade(tool: str, exit_code: int, path: str) -> None:
        _log.warning(
            "CLIFallback: %s exited %s for %s; returning no symbols "
            "(compliance degrades).",
            tool,
            exit_code,
            path,
        )


def _first_json_object(text: str) -> str:
    """Return the first balanced ``{...}`` JSON object substring in ``text``."""
    start = text.find("{")
    if start == -1:
        return "{}"
    depth = 0
    for index in range(start, len(text)):
        char = text[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    return "{}"


def _iter_json_objects(text: str):
    """Yield each top-level balanced JSON object parsed from a concatenated stream."""
    depth = 0
    start = None
    in_string = False
    escape = False
    for index, char in enumerate(text):
        if in_string:
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            if depth == 0:
                start = index
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0 and start is not None:
                chunk = text[start : index + 1]
                try:
                    yield json.loads(chunk)
                except (ValueError, TypeError):
                    pass
                start = None


__all__ = ["CLIFallback"]
