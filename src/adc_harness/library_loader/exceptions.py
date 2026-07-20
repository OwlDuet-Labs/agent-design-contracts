"""Exception classes for the Universal Library Loader.

Ported (Phase 10) from PR #8 ``src/adc/library_loader/exceptions.py``.

Design note: the contract's top-level ``LibraryVerifier.verify`` is a *total*
function — an unreadable path yields ``VerificationResult(compliance_score=0.0,
trace=<diagnostic>)`` rather than raising (contract test-03). These exceptions
are therefore used only for *internal* control flow inside bridges/detection
and are always caught before crossing the ``verify`` boundary. They never
propagate out of ``LibraryVerifier.verify``.
"""
from __future__ import annotations


class LibraryLoadError(Exception):
    """Raised internally when a library cannot be loaded/introspected.

    Caught by ``LibraryVerifier.verify`` and folded into a low-compliance
    ``VerificationResult`` — never surfaced across the tool boundary.
    """


class InterfaceConformanceError(Exception):
    """Raised internally when a library does not match the expected interface.

    Like ``LibraryLoadError``, caught before the ``verify`` boundary.
    """


__all__ = [
    "LibraryLoadError",
    "InterfaceConformanceError",
]
