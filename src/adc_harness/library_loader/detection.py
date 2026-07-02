"""Language detection for the Universal Library Loader.

- ADC-IMPLEMENTS: adc-library-loader-algo-01   (detect_language)

Ported (Phase 10) from PR #8 ``src/adc/library_loader/detection.py`` and
reconciled to the contract's ``[Algorithm: Language Detection]``. Two
deltas from PR #8, contract wins:

1. PR #8's ``detect_language`` returns ``(LanguageType, dict)`` and *raises*
   ``LibraryLoadError`` on an empty/unrecognized tree. The contract makes it a
   pure ``str -> LanguageType`` that returns ``LanguageType.UNKNOWN`` on
   empty/unrecognized input and never raises.
2. PR #8 scored only metadata files. The contract adds a deterministic
   *extension census* fallback: when no metadata file matches, walk the tree,
   count files by extension, and assign the plurality language. Metadata
   signal strictly beats the census (the canonical test: ``pyproject.toml`` +
   a majority of ``.dart`` files classifies as ``PYTHON``).
"""
from __future__ import annotations

import os
from collections import Counter
from pathlib import Path

from .metadata import LanguageType


# Priority 1: project-metadata indicator files (highest priority).
# Order within the dict does not matter — the presence of ANY listed file for a
# language is a metadata hit for that language; a hit short-circuits the census.
_METADATA_INDICATORS: dict[str, LanguageType] = {
    "pyproject.toml": LanguageType.PYTHON,
    "setup.py": LanguageType.PYTHON,
    "package.json": LanguageType.NODE,
    "Cargo.toml": LanguageType.RUST,
    "go.mod": LanguageType.GO,
    "pom.xml": LanguageType.JAVA,
    "build.gradle": LanguageType.JAVA,
    "pubspec.yaml": LanguageType.DART,
}

# Priority 2: file-extension -> language, for the plurality census fallback.
_EXTENSION_MAP: dict[str, LanguageType] = {
    ".py": LanguageType.PYTHON,
    ".js": LanguageType.NODE,
    ".ts": LanguageType.NODE,
    ".mjs": LanguageType.NODE,
    ".rs": LanguageType.RUST,
    ".go": LanguageType.GO,
    ".java": LanguageType.JAVA,
    ".kt": LanguageType.JAVA,
    ".dart": LanguageType.DART,
}


# ADC-IMPLEMENTS: adc-library-loader-algo-01
def detect_language(path: str) -> LanguageType:
    """Detect the ``LanguageType`` of a library rooted at ``path``.

    Deterministic priority order (contract algo-01):

    1. Project-metadata files (highest priority). If a metadata indicator file
       exists at the root, its language wins immediately — the extension
       census is not consulted. When multiple metadata files disagree (rare),
       resolution is deterministic: the first match in a fixed check order.
    2. File-extension census (fallback). Walk the tree, count files by
       recognized extension, and return the language owning the plurality.
    3. Empty / unrecognized tree -> ``LanguageType.UNKNOWN``.

    Never raises. A missing or non-directory ``path`` returns ``UNKNOWN`` (the
    contract's ``verify`` treats an unreadable path as low compliance, not an
    error — this function is one leg of that contract).
    """
    root = Path(path)
    if not root.exists() or not root.is_dir():
        return LanguageType.UNKNOWN

    # Priority 1: metadata files at the root. Check in a fixed, deterministic
    # order so a tree with several metadata files resolves the same way every
    # time.
    for indicator in _METADATA_INDICATORS:
        if (root / indicator).is_file():
            return _METADATA_INDICATORS[indicator]

    # Priority 2: extension census over the whole tree.
    counts: Counter[LanguageType] = Counter()
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            ext = os.path.splitext(name)[1].lower()
            language = _EXTENSION_MAP.get(ext)
            if language is not None:
                counts[language] += 1

    if not counts:
        return LanguageType.UNKNOWN

    # ``Counter.most_common`` orders by count desc; ties are broken by first
    # insertion (deterministic for a given walk order). ``most_common(1)``
    # yields the plurality language.
    return counts.most_common(1)[0][0]


__all__ = ["detect_language"]
