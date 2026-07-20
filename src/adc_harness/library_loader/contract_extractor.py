"""Contract interface extractor for the Universal Library Loader.

- ADC-IMPLEMENTS: adc-library-loader-tool-03   (ContractExtractor)

Ported (Phase 10) and reconciled to the contract. PR #8 shipped a
``ContractInterfaceExtractor`` returning an ``ExpectedInterface`` of
``required_functions`` / ``required_block_ids``. The contract instead declares
a ``ContractExtractor`` returning a frozen ``ContractExpectations`` with
``expected_markers`` / ``implementation_globs`` / ``expected_symbols``. Contract
wins — this module implements the contract shape, borrowing PR #8's regex
approach for the pieces that carry over (block-id and code-block scanning).

Behavior contract (tool-03): reads the file as text; never raises on missing
sections — empty tuples are valid. A non-existent contract path yields empty
expectations rather than an exception (the whole ULL surface is total).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path


# Block IDs appear in headings like ``### [DataModel: Name] <the-id>``.
_BLOCK_ID_RE = re.compile(r"###\s*\[[^\]]+\]\s*<([a-zA-Z0-9_-]+)>")

# Parity fenced paths: ``**Implementation Scope:** `path``` and ``**File:** `path```.
# The path may carry a ``::Symbol`` suffix (e.g. ``foo/bar.py::LibraryVerifier``).
_PARITY_PATH_RE = re.compile(
    r"\*\*(?:Implementation Scope|File)s?:\*\*\s*`([^`]+)`"
)


@dataclass(frozen=True)
class ContractExpectations:
    """Expected interface declared in a contract's Parity sections.

    - ``expected_markers``: block IDs from ``### [Type: Name] <ID>`` headings.
    - ``implementation_globs``: paths globbed from ``**Implementation Scope:**``
      / ``**File:**`` lines (with any ``::Symbol`` suffix stripped).
    - ``expected_symbols``: class/function names parsed from the ``::Symbol``
      suffixes of those implementation paths.
    """

    expected_markers: tuple[str, ...] = field(default_factory=tuple)
    implementation_globs: tuple[str, ...] = field(default_factory=tuple)
    expected_symbols: tuple[str, ...] = field(default_factory=tuple)


# ADC-IMPLEMENTS: adc-library-loader-tool-03
class ContractExtractor:
    """Parse an ADC contract and return its declared expectations."""

    def extract(self, contract_path: str) -> ContractExpectations:
        """Return the ``ContractExpectations`` for ``contract_path``.

        Never raises: a missing/unreadable file yields empty expectations.
        """
        path = Path(contract_path)
        try:
            text = path.read_text(encoding="utf-8")
        except (FileNotFoundError, OSError, UnicodeDecodeError):
            return ContractExpectations()

        markers = self._extract_block_ids(text)
        globs, symbols = self._extract_parity(text)
        return ContractExpectations(
            expected_markers=markers,
            implementation_globs=globs,
            expected_symbols=symbols,
        )

    @staticmethod
    def _extract_block_ids(text: str) -> tuple[str, ...]:
        """Collect ``<id>`` tags from block headings, deduped and sorted."""
        ids = {m.group(1) for m in _BLOCK_ID_RE.finditer(text)}
        return tuple(sorted(ids))

    @staticmethod
    def _extract_parity(text: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Return ``(implementation_globs, expected_symbols)`` from Parity lines."""
        globs: list[str] = []
        symbols: list[str] = []
        for match in _PARITY_PATH_RE.finditer(text):
            raw = match.group(1).strip()
            # A path may be ``dir/file.py::Symbol`` — split off the symbol.
            if "::" in raw:
                file_part, symbol_part = raw.split("::", 1)
                file_part = file_part.strip()
                symbol_part = symbol_part.strip()
                if file_part:
                    globs.append(file_part)
                if symbol_part:
                    symbols.append(symbol_part)
            elif raw:
                globs.append(raw)
        # Dedupe while keeping a stable, sorted order (deterministic output).
        return tuple(sorted(set(globs))), tuple(sorted(set(symbols)))


__all__ = [
    "ContractExpectations",
    "ContractExtractor",
]
