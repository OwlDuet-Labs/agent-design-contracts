"""Top-level ``LibraryVerifier`` for the Universal Library Loader.

- ADC-IMPLEMENTS: adc-library-loader-tool-01   (LibraryVerifier)

Composes detection + bridge selection + marker scan + interface extraction
into a single ``VerificationResult`` (contract tool-01).

``verify(library_path, contract_path) -> VerificationResult`` is a *total*
function: an unreadable path, missing toolchain, or non-responsive bridge all
fold into a low-compliance result with a diagnostic ``trace`` — it never raises
(contract test-03).
"""
from __future__ import annotations

import traceback
from pathlib import Path

from .bridges import CLIFallback, PythonBridge, RPCBridge
from .contract_extractor import ContractExtractor
from .detection import detect_language
from .marker_verifier import MarkerVerifier
from .metadata import BridgeType, LanguageType, LibraryMetadata, select_bridge
from .verification import VerificationResult, compute_compliance_score

# Truncate the diagnostic trace so it fits comfortably inside a
# ``TypeMismatch.trace`` field (contract datamodel-04).
_TRACE_LIMIT = 2000


# ADC-IMPLEMENTS: adc-library-loader-tool-01
class LibraryVerifier:
    """Verify a library against an ADC contract's declared interface."""

    def __init__(
        self,
        marker_verifier: MarkerVerifier | None = None,
        contract_extractor: ContractExtractor | None = None,
        python_bridge: PythonBridge | None = None,
        rpc_bridge: RPCBridge | None = None,
        cli_fallback: CLIFallback | None = None,
    ) -> None:
        # All collaborators are injectable for testing; defaults are the real
        # implementations, each of which is itself total (returns () / empty on
        # failure rather than raising).
        self._markers = marker_verifier or MarkerVerifier()
        self._extractor = contract_extractor or ContractExtractor()
        self._python = python_bridge or PythonBridge()
        self._rpc = rpc_bridge or RPCBridge()
        self._cli = cli_fallback or CLIFallback()

    def verify(self, library_path: str, contract_path: str) -> VerificationResult:
        """Return a ``VerificationResult`` for ``library_path`` vs ``contract_path``.

        Steps (contract tool-01 Behavior):
          1. detect language
          2. select bridge per policy
          3. extract expected markers + interface symbols from the contract
          4. scan present markers in source
          5. introspect the library's public symbols via the selected bridge
          6. compute compliance score and assemble the result

        Never raises: any internal failure yields a low-compliance result whose
        ``trace`` carries the diagnostic.
        """
        try:
            return self._verify(library_path, contract_path)
        except Exception:  # noqa: BLE001 — boundary-level catch; verify is total
            trace = _truncate(traceback.format_exc())
            return VerificationResult(
                library=LibraryMetadata(path=str(library_path)),
                compliance_score=0.0,
                trace=trace,
            )

    def _verify(self, library_path: str, contract_path: str) -> VerificationResult:
        trace_lines: list[str] = []

        # 1. Detect language.
        language = detect_language(library_path)
        trace_lines.append(f"language={language.value}")

        # 2. Select bridge.
        bridge = select_bridge(language)
        trace_lines.append(f"bridge={bridge.value}")

        metadata = LibraryMetadata(
            name=Path(library_path).name,
            path=str(library_path),
            language=language,
            bridge=bridge,
        )

        # 3. Extract contract expectations.
        expectations = self._extractor.extract(contract_path)
        markers_expected = expectations.expected_markers
        expected_symbols = expectations.expected_symbols
        trace_lines.append(
            f"markers_expected={len(markers_expected)} "
            f"symbols_expected={len(expected_symbols)}"
        )

        # 4. Scan present markers.
        markers_found = self._markers.scan(library_path)
        trace_lines.append(f"markers_found={len(markers_found)}")

        # 5. Introspect via the selected bridge.
        introspected = self._introspect(bridge, metadata)
        introspected_set = set(introspected)
        trace_lines.append(f"symbols_introspected={len(introspected)}")

        # Interface match/miss are computed against the contract's expected
        # symbols. With no expected symbols, both tuples are empty and the
        # interface term of the score is defined as 0 (see the formula's
        # ``max(1, ...)`` denominator).
        expected_symbol_set = set(expected_symbols)
        interface_matches = tuple(sorted(expected_symbol_set & introspected_set))
        interface_missing = tuple(sorted(expected_symbol_set - introspected_set))

        # 6. Compute score + assemble.
        score = compute_compliance_score(
            markers_found=markers_found,
            markers_expected=markers_expected,
            interface_matches=interface_matches,
            interface_missing=interface_missing,
        )

        # Record introspected entry points on the metadata (frozen ->
        # reconstruct with the discovered symbols).
        metadata = LibraryMetadata(
            name=metadata.name,
            path=metadata.path,
            language=metadata.language,
            bridge=metadata.bridge,
            version=metadata.version,
            entry_points=introspected,
        )

        return VerificationResult(
            library=metadata,
            compliance_score=score,
            markers_found=markers_found,
            markers_expected=markers_expected,
            interface_matches=interface_matches,
            interface_missing=interface_missing,
            trace=_truncate("; ".join(trace_lines)),
        )

    def _introspect(
        self, bridge: BridgeType, metadata: LibraryMetadata
    ) -> tuple[str, ...]:
        """Dispatch introspection to the bridge selected by policy."""
        if bridge is BridgeType.DIRECT_IMPORT:
            return self._python.introspect(metadata)
        if bridge is BridgeType.RPC_SUBPROCESS:
            return self._rpc.introspect(metadata)
        if bridge is BridgeType.CLI_FALLBACK:
            return self._cli.introspect(metadata)
        # BridgeType.NONE (e.g. UNKNOWN language) — nothing to introspect.
        return ()


def _truncate(text: str, limit: int = _TRACE_LIMIT) -> str:
    """Bottom-truncate a diagnostic ``trace`` to ``limit`` characters."""
    if len(text) <= limit:
        return text
    dropped = len(text) - limit
    return f"[…truncated {dropped} chars…]\n" + text[-limit:]


__all__ = ["LibraryVerifier"]
