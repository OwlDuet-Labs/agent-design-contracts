"""Delegating shim so ``python -m adc_harness.runtime`` works.

Implements:
- ADC-IMPLEMENTS: adc-harness-runtime-tool-02 (Runtime CLI Entry)

When the package is invoked as a module (``python -m adc_harness.runtime``),
this shim defers to ``cli_main`` in ``runtime.py`` and exits with the canonical
exit code per the contract.
"""
from __future__ import annotations

import sys

from .runtime import cli_main


if __name__ == "__main__":
    sys.exit(cli_main())
