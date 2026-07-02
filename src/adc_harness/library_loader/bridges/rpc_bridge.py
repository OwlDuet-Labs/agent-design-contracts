"""Out-of-process JSON/MessagePack-RPC bridge for the Universal Library Loader.

- ADC-IMPLEMENTS: adc-library-loader-tool-05   (RPCBridge)

Ported (Phase 10) and reconciled to the contract. PR #8's ``rpc_bridge`` did a
top-level ``import msgpack`` that *raised* on a clean install, taking the whole
bridge package down and forcing ``HAS_RPC = False`` silently (defect #2). This
port:

- **Defers the msgpack import to call time** so the module always imports on a
  clean checkout. ``introspect`` returns ``()`` (low compliance, not an error)
  when msgpack is absent — after logging an observable WARNING.
- Declares ``msgpack`` in the ``[rpc]`` optional-extra (see ``pyproject.toml``).
- Routes the child process through ``SandboxedEnvironment.run`` per the
  contract (tool-05: "spawned via ``SandboxedEnvironment.run`` so timeout and
  stdin-killing apply"). A non-responsive child yields ``()`` — graceful
  degradation into a low compliance score, never a raise.

No threads, no asyncio, no signal handlers: the sandbox owns all process
discipline. The contract's ``introspect(metadata) -> tuple[str, ...]`` is the
only public method; PR #8's persistent ``call``/``RPCProxy`` machinery is not
carried over because introspection is a single ``list_symbols`` round-trip that
the sandbox's one-shot ``run`` models directly.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING

from ..metadata import LibraryMetadata

if TYPE_CHECKING:  # pragma: no cover - typing only
    from ...sandbox import SandboxedEnvironment

_log = logging.getLogger("adc_harness.library_loader.bridges.rpc")

_RPC_TIMEOUT_S = 30


def _msgpack_available() -> bool:
    """True if ``msgpack`` can be imported (the ``[rpc]`` extra is installed)."""
    try:
        import msgpack  # noqa: F401 — presence probe
    except ImportError:
        return False
    return True


# ADC-IMPLEMENTS: adc-library-loader-tool-05
class RPCBridge:
    """Introspect a Node/Dart library via a one-shot RPC ``list_symbols`` call.

    The child is expected to expose a ``list_symbols`` method and print its
    result. Since the sandbox models a single ``run`` (not a long-lived stdio
    session), ``introspect`` invokes the server's entry point in a
    "list-symbols" mode and parses the emitted symbol list. When msgpack is
    unavailable, the server binary is missing, or the child does not respond
    with parseable output, ``introspect`` returns ``()``.
    """

    def __init__(self, sandbox: "SandboxedEnvironment | None" = None) -> None:
        # Sandbox import deferred to call time — see MarkerVerifier for the
        # Python-3.9-import rationale (adc_harness.sandbox is 3.10+).
        self._sandbox = sandbox

    def _get_sandbox(self) -> "SandboxedEnvironment":
        if self._sandbox is None:
            from ...sandbox import SandboxedEnvironment

            self._sandbox = SandboxedEnvironment(default_timeout_s=_RPC_TIMEOUT_S)
        return self._sandbox

    def introspect(self, metadata: LibraryMetadata) -> tuple[str, ...]:
        """Return the library's public symbols via RPC, or ``()`` on any failure.

        Total function: never raises. Degrades to ``()`` when msgpack is
        absent (observable WARNING), when no RPC server entry point exists in
        the workspace, or when the child produces no parseable symbol list.
        """
        if not _msgpack_available():
            _log.warning(
                "RPCBridge.introspect: msgpack unavailable; returning no symbols "
                "for %s (install the [rpc] extra). Compliance will degrade.",
                metadata.path,
            )
            return ()

        command = self._server_command(metadata)
        if command is None:
            _log.warning(
                "RPCBridge.introspect: no RPC server entry point found in %s; "
                "returning no symbols.",
                metadata.path,
            )
            return ()

        result = self._get_sandbox().run(
            command, cwd=metadata.path, timeout_s=_RPC_TIMEOUT_S
        )
        if result.exit_code != 0:
            _log.warning(
                "RPCBridge.introspect: server exited %s for %s; returning no "
                "symbols.",
                result.exit_code,
                metadata.path,
            )
            return ()

        return self._parse_symbols(result.output)

    @staticmethod
    def _server_command(metadata: LibraryMetadata) -> list[str] | None:
        """Build the argv that asks the RPC server to emit its symbol list.

        Recognizes the Dart convention used by the test fixture
        (``bin/serve.dart`` / ``lib/adc_server.dart``). The server is invoked
        with a ``list-symbols`` argument; a fixture that speaks the protocol
        prints one symbol per line (or a JSON array) and exits 0.
        """
        workspace = Path(metadata.path)
        dart_entry_points = (
            workspace / "bin" / "serve.dart",
            workspace / "lib" / "adc_server.dart",
        )
        for entry in dart_entry_points:
            if entry.is_file():
                return ["dart", "run", str(entry), "list-symbols"]

        # Node convention: a package "main" or a conventional server file.
        node_entry_points = (
            workspace / "dist" / "rpc-server.js",
            workspace / "rpc-server.js",
        )
        for entry in node_entry_points:
            if entry.is_file():
                return ["node", str(entry), "list-symbols"]

        return None

    @staticmethod
    def _parse_symbols(output: str) -> tuple[str, ...]:
        """Parse a symbol list from server ``output``.

        Accepts either a JSON array (``["a", "b"]``) anywhere in the output, or
        newline-delimited bare symbol names. Deduped and sorted. Unparseable
        output yields ``()``.
        """
        text = output.strip()
        if not text:
            return ()

        # Prefer a JSON array if the output contains one.
        start = text.find("[")
        end = text.rfind("]")
        if start != -1 and end > start:
            try:
                parsed = json.loads(text[start : end + 1])
                if isinstance(parsed, list):
                    return tuple(sorted({str(s) for s in parsed if str(s)}))
            except (ValueError, TypeError):
                pass

        # Fallback: newline-delimited names.
        symbols = {
            line.strip()
            for line in text.splitlines()
            if line.strip() and " " not in line.strip()
        }
        return tuple(sorted(symbols))


__all__ = ["RPCBridge"]
