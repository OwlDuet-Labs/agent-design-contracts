"""Pytest configuration shared across the entire test suite.

Phase 8.2.1 Bug 3 kill-switch
------------------------------
A prior version of ``test_cli_can_be_invoked_as_module_subprocess`` triggered
a real Anthropic API call (~$0.01–0.05) and committed files into the host
adc-labs repo with the message ``adc-harness: 01_only``. The test was
patched, but the *pattern* — any test that ends up running
``python -m adc_harness.runtime`` and lands in the production
``build_default_runtime`` factory — could regress at any time.

This conftest sets ``ADC_HARNESS_DISABLE_PRODUCTION_FACTORY=1`` for the
entire test process *and* every subprocess it spawns. The factory honors
this env var by raising ``RuntimeError`` instead of constructing
``AnthropicClient`` (see ``src/adc_harness/clients/runtime_wiring.py``).
This is defense-in-depth on top of the per-test fixes that strip
``ANTHROPIC_API_KEY`` from subprocess env.

Production code paths (``run_live.py``, ``guarded_invoke``) deliberately do
NOT set this env var — they need the real client.
"""
from __future__ import annotations

import os


# Set as early as possible — before any test module is imported, before any
# subprocess is spawned. ``os.environ`` mutation here propagates to children
# spawned via ``subprocess.run(env=os.environ.copy())`` and to direct
# ``import`` calls inside the same Python process.
os.environ.setdefault("ADC_HARNESS_DISABLE_PRODUCTION_FACTORY", "1")
