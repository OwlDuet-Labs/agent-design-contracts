"""Universal Library Loader (ULL) — cross-language library verification.

Ported (Phase 10) from PR #8 into the harness package namespace and implemented
to ``contracts/harness/adc-library-loader-003.md``. ULL determines, for a given
source path: (a) what language a library is written in, (b) which bridge
strategy can call into it from Python, and (c) whether its implementation
matches the interface a contract's Parity sections declare — replacing
"read 5000 lines of source" with "scan markers + verify interface".

Public API:
    LibraryVerifier().verify(library_path, contract_path) -> VerificationResult
    load_library(library_path) -> (entry_points, LibraryMetadata)   # convenience

- ADC-IMPLEMENTS: adc-library-loader-impl-01   (ULL Architecture)
- ADC-IMPLEMENTS: adc-library-loader-tool-01   (load_library entry point)

``from __future__ import annotations`` (present in every module of this
package) keeps ULL importable on Python 3.9 — the harness's declared minimum.
PR #8's ``__init__.py`` used a PEP-604 ``str | Path`` annotation evaluated at
import time, which raised ``TypeError`` on 3.9 and took the whole package down;
this port fixes that (defect #1).
"""
from __future__ import annotations

from .bridges import HAS_RPC, CLIFallback, PythonBridge, RPCBridge
from .contract_extractor import ContractExpectations, ContractExtractor
from .detection import detect_language
from .exceptions import InterfaceConformanceError, LibraryLoadError
from .marker_verifier import MarkerVerifier
from .metadata import BridgeType, LanguageType, LibraryMetadata, select_bridge
from .verification import VerificationResult, compute_compliance_score
from .verifier import LibraryVerifier


# ADC-IMPLEMENTS: adc-library-loader-tool-01
def load_library(library_path: str) -> tuple:
    """Detect and describe the library at ``library_path``.

    Convenience wrapper over detection + bridge selection + introspection.
    Returns ``(entry_points, LibraryMetadata)`` where ``entry_points`` is the
    tuple of public symbols the selected bridge could introspect (possibly
    empty). Total: never raises — an unrecognized tree yields
    ``((), LibraryMetadata(path=library_path))`` with ``UNKNOWN``/``NONE``
    sentinels.

    ``library_path`` is typed ``str`` (not ``str | Path``) so the signature is
    valid on Python 3.9 without relying on postponed evaluation for correctness
    of *runtime* uses; callers with a ``Path`` should pass ``str(path)``.
    """
    language = detect_language(library_path)
    bridge = select_bridge(language)
    from pathlib import Path

    metadata = LibraryMetadata(
        name=Path(library_path).name,
        path=str(library_path),
        language=language,
        bridge=bridge,
    )
    verifier = LibraryVerifier()
    entry_points = verifier._introspect(bridge, metadata)  # noqa: SLF001 — same package
    metadata = LibraryMetadata(
        name=metadata.name,
        path=metadata.path,
        language=metadata.language,
        bridge=metadata.bridge,
        entry_points=entry_points,
    )
    return entry_points, metadata


__all__ = [
    "load_library",
    "LibraryVerifier",
    "VerificationResult",
    "compute_compliance_score",
    "LibraryMetadata",
    "LanguageType",
    "BridgeType",
    "select_bridge",
    "detect_language",
    "MarkerVerifier",
    "ContractExtractor",
    "ContractExpectations",
    "PythonBridge",
    "RPCBridge",
    "CLIFallback",
    "HAS_RPC",
    "LibraryLoadError",
    "InterfaceConformanceError",
]
