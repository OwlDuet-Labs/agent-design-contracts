"""In-process Python bridge for same-language verification.

- ADC-IMPLEMENTS: adc-library-loader-tool-04   (PythonBridge)

Ported (Phase 10) and reconciled to the contract. PR #8's ``PythonBridge``
returned a proxy object via ``load()``. The contract declares a single
``introspect(metadata) -> tuple[str, ...]`` returning the library's public
symbols. Contract wins.

Behavior (contract tool-04): uses ``importlib`` + ``inspect`` to enumerate
``__all__`` (preferred) or non-underscore-prefixed top-level names. Catches
``ImportError`` and returns ``()`` — surfaced as low compliance, not raised.
"""
from __future__ import annotations

import importlib
import importlib.util
import inspect
import sys
from pathlib import Path

from ..metadata import LibraryMetadata

# Directory names that never hold the importable package itself.
_NON_PACKAGE_DIRS = frozenset({"tests", "test", "docs", "examples", "scripts"})


# ADC-IMPLEMENTS: adc-library-loader-tool-04
class PythonBridge:
    """Introspect a Python library's public symbols in-process."""

    def introspect(self, metadata: LibraryMetadata) -> tuple[str, ...]:
        """Return the public top-level symbols of the library at ``metadata.path``.

        Prefers the module's ``__all__``; falls back to non-underscore names.
        Returns ``()`` on any import failure (never raises).
        """
        workspace = Path(metadata.path)
        module_name = self._detect_module_name(workspace)
        if module_name is None:
            return ()

        # Candidate roots to put on ``sys.path`` for the import. We try
        # ``src/`` and the workspace root; and if the workspace itself is a
        # package dir (has ``__init__.py``), its parent + its own name.
        added_paths: list[str] = []
        try:
            if (workspace / "__init__.py").is_file():
                parent = str(workspace.parent)
                self._prepend_path(parent, added_paths)
                module_name = workspace.name
            else:
                self._prepend_path(str(workspace / "src"), added_paths)
                self._prepend_path(str(workspace), added_paths)

            try:
                module = importlib.import_module(module_name)
            except Exception:  # noqa: BLE001 — any import error -> low compliance
                return ()

            return self._public_symbols(module)
        finally:
            for path in added_paths:
                try:
                    sys.path.remove(path)
                except ValueError:
                    pass

    @staticmethod
    def _prepend_path(path: str, tracker: list[str]) -> None:
        """Prepend ``path`` to ``sys.path`` once, tracking it for cleanup."""
        if path and path not in sys.path:
            sys.path.insert(0, path)
            tracker.append(path)

    @staticmethod
    def _detect_module_name(workspace: Path) -> str | None:
        """Best-effort module-name detection from project layout.

        Order: pyproject ``[project].name`` -> ``src/<pkg>`` -> a root package
        dir with ``__init__.py`` -> the workspace's own name if it is a
        package. Returns ``None`` if nothing importable is found.
        """
        if not workspace.exists():
            return None

        # pyproject.toml [project].name
        pyproject = workspace / "pyproject.toml"
        if pyproject.is_file():
            name = _read_pyproject_name(pyproject)
            if name:
                return name.replace("-", "_")

        # src/<pkg>/__init__.py
        src_dir = workspace / "src"
        if src_dir.is_dir():
            for item in sorted(src_dir.iterdir()):
                if item.is_dir() and (item / "__init__.py").is_file():
                    return item.name

        # root package dir with __init__.py
        for item in sorted(workspace.iterdir()):
            if (
                item.is_dir()
                and item.name not in _NON_PACKAGE_DIRS
                and (item / "__init__.py").is_file()
            ):
                return item.name

        # the workspace itself is a package
        if (workspace / "__init__.py").is_file():
            return workspace.name

        return None

    @staticmethod
    def _public_symbols(module: object) -> tuple[str, ...]:
        """Public symbols of ``module``: ``__all__`` if present, else non-``_`` names.

        Filters to callables and classes (functions, dataclasses, types) so the
        result is the library's *interface*, not imported constants/modules.
        """
        explicit = getattr(module, "__all__", None)
        if explicit:
            names = [str(n) for n in explicit]
        else:
            names = [n for n in dir(module) if not n.startswith("_")]

        symbols: list[str] = []
        for name in names:
            attr = getattr(module, name, None)
            if inspect.isfunction(attr) or inspect.isclass(attr):
                symbols.append(name)
        return tuple(sorted(set(symbols)))


def _read_pyproject_name(pyproject: Path) -> str | None:
    """Read ``[project].name`` from a pyproject.toml, tolerant of Python 3.9.

    ``tomllib`` is 3.11+; ``tomli`` is the 3.9/3.10 backport. If neither is
    available we fall back to a tiny regex so detection still works on a bare
    3.9 install (the harness's declared minimum) without adding a hard dep.
    """
    try:
        try:
            import tomllib  # type: ignore[import-not-found]
        except ImportError:
            import tomli as tomllib  # type: ignore[import-not-found,no-redef]
        with open(pyproject, "rb") as handle:
            config = tomllib.load(handle)
        project = config.get("project") or {}
        name = project.get("name")
        if name:
            return str(name)
        poetry = ((config.get("tool") or {}).get("poetry")) or {}
        if poetry.get("name"):
            return str(poetry["name"])
        return None
    except Exception:  # noqa: BLE001 — any parse failure -> regex fallback
        pass

    # Regex fallback (no toml parser available).
    import re

    try:
        text = pyproject.read_text(encoding="utf-8")
    except OSError:
        return None
    match = re.search(r'(?m)^\s*name\s*=\s*["\']([^"\']+)["\']', text)
    return match.group(1) if match else None


__all__ = ["PythonBridge"]
