"""Sum-type ADTs for the Universal Library Loader.

Implements the contract's declared data models:
- ADC-IMPLEMENTS: adc-library-loader-datamodel-01   (LanguageType)
- ADC-IMPLEMENTS: adc-library-loader-datamodel-02   (BridgeType)
- ADC-IMPLEMENTS: adc-library-loader-datamodel-03   (LibraryMetadata)

Ported (Phase 10) from PR #8 ``src/adc/library_loader/metadata.py`` and
reconciled to ``contracts/harness/adc-library-loader-003.md``. The contract is
authoritative where it diverges from PR #8: the enums use ``UNKNOWN``/``NONE``
sentinels in place of ``Optional``, ``LibraryMetadata`` is a *frozen* dataclass
whose every field carries a default so absence is encoded as ``""`` / ``()`` /
sentinel rather than ``None``.

``from __future__ import annotations`` is present in every module of this
package to keep it importable on Python 3.9 (the harness declares
``requires-python = ">=3.9"``). Without it, any PEP-604 ``X | Y`` annotation
evaluated at import time raises ``TypeError`` on 3.9 — the exact defect this
port fixes.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


# ADC-IMPLEMENTS: adc-library-loader-datamodel-01
class LanguageType(str, Enum):
    """Languages ULL can detect and bridge into.

    ``UNKNOWN`` is the sentinel for detection failure — used in place of
    ``Optional[LanguageType]`` (contract Functional Design Note).
    """

    PYTHON = "python"
    NODE = "node"
    RUST = "rust"
    GO = "go"
    JAVA = "java"
    DART = "dart"
    UNKNOWN = "unknown"


# ADC-IMPLEMENTS: adc-library-loader-datamodel-02
class BridgeType(str, Enum):
    """The three execution strategies for crossing into a target language.

    Selection Policy (contract datamodel-02):
      - Python              -> DIRECT_IMPORT
      - Node, Dart          -> RPC_SUBPROCESS (persistent JSON-RPC bridge)
      - Rust, Go, Java      -> CLI_FALLBACK (compile-and-call / pre-built binary)
      - anything else       -> NONE (no viable bridge)
    """

    DIRECT_IMPORT = "direct_import"      # Same-language; import a Python library directly.
    RPC_SUBPROCESS = "rpc_subprocess"    # Spawn a long-lived child speaking JSON-RPC over stdio.
    CLI_FALLBACK = "cli_fallback"        # Shell out to the language's CLI for one-shot calls.
    NONE = "none"                        # No viable bridge; library non-callable from Python.


# ADC-IMPLEMENTS: adc-library-loader-datamodel-03
@dataclass(frozen=True)
class LibraryMetadata:
    """Structured description of a detected library.

    Frozen dataclass; defaults eliminate Optionals. ``UNKNOWN`` / ``NONE`` /
    ``""`` carry the absence semantics (contract Functional Design Note).
    """

    name: str = ""
    path: str = ""
    language: LanguageType = LanguageType.UNKNOWN
    bridge: BridgeType = BridgeType.NONE
    version: str = ""
    entry_points: tuple[str, ...] = field(default_factory=tuple)


def select_bridge(language: LanguageType) -> BridgeType:
    """Map a detected ``LanguageType`` to its ``BridgeType`` per the policy.

    Deterministic, total function (every ``LanguageType`` maps to a
    ``BridgeType``, with ``NONE`` as the catch-all for ``UNKNOWN`` and any
    language without a bridge strategy). Kept here — next to the enums it
    relates — so both the loader and the verifier share one policy.
    """
    if language is LanguageType.PYTHON:
        return BridgeType.DIRECT_IMPORT
    if language in (LanguageType.NODE, LanguageType.DART):
        return BridgeType.RPC_SUBPROCESS
    if language in (LanguageType.RUST, LanguageType.GO, LanguageType.JAVA):
        return BridgeType.CLI_FALLBACK
    return BridgeType.NONE


__all__ = [
    "LanguageType",
    "BridgeType",
    "LibraryMetadata",
    "select_bridge",
]
