"""Language bridges for the Universal Library Loader.

Three execution strategies (contract impl-01):
- ``python_bridge``  — in-process ``DIRECT_IMPORT``
- ``rpc_bridge``     — out-of-process ``RPC_SUBPROCESS`` (Node, Dart)
- ``cli_fallback``   — shell-out ``CLI_FALLBACK`` (Rust, Go, Java)

msgpack-dependency fix (Phase 10 defect #2)
-------------------------------------------
The RPC bridge depends on ``msgpack``, which PR #8 hard-imported without
declaring the dependency. In a clean install that made ``HAS_RPC`` silently
``False`` and routed Dart to the CLI bridge with no signal — the root cause of
the 8 failing Dart RPC tests.

This port declares ``msgpack`` in the ``[rpc]`` optional-extra of
``pyproject.toml`` (keeping the core lean) AND makes the fallback *observable*:
when ``msgpack`` is absent, we log a WARNING via the stdlib ``logging`` module
(no ``print``, no event hooks) instead of degrading silently. Callers can
inspect ``HAS_RPC`` to branch explicitly.
"""
from __future__ import annotations

import logging

from .cli_fallback import CLIFallback
from .python_bridge import PythonBridge

_log = logging.getLogger("adc_harness.library_loader.bridges")

# RPC bridge is optional: it requires ``msgpack`` (declared in the ``[rpc]``
# extra). Import lazily and record availability. The module itself imports
# cleanly without msgpack; only ``RPCBridge.introspect`` needs it, and it
# degrades to ``()`` when unavailable.
try:
    import msgpack as _msgpack  # noqa: F401 — presence probe only

    HAS_RPC = True
except ImportError:
    HAS_RPC = False
    _log.warning(
        "msgpack is not installed; the ULL RPC bridge is unavailable. "
        "RPC-only languages (Node, Dart) will report no introspected symbols "
        "(compliance degrades, not an error). "
        "Install with: pip install 'agentic-design-contracts[rpc]'"
    )

# ``RPCBridge`` is always importable — the class defers the msgpack import to
# call time and self-reports unavailability. Import here for the public surface.
from .rpc_bridge import RPCBridge  # noqa: E402 — after HAS_RPC probe by design


__all__ = [
    "PythonBridge",
    "RPCBridge",
    "CLIFallback",
    "HAS_RPC",
]
