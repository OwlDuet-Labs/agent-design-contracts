#!/usr/bin/env bash
# run_scbench_with_adc.sh — Launch slop-code with the ADC harness agent loaded.
#
# Per refactor-9-scbench-impl-spot-03, SCBench has no entry-point discovery; the
# adc_harness.scbench module must be imported BEFORE slop_code.agent_runner.agents
# resolves its hardcoded import list, otherwise register_agent("adc_harness", ...)
# is never called and `slop-code run --agent adc_harness` raises KeyError.
#
# The trick: run a small Python preamble that imports our plugin first, then
# invokes slop-code's CLI app object. This populates the registries via side
# effect.
#
# Usage:
#   run_scbench_with_adc.sh run --agent adc_harness --model anthropic/sonnet-4.6 ...
#
# Prerequisites:
#   * SCBench installed (uv sync inside /Volumes/X10/owl/adc/slop-code-bench)
#   * adc-labs installed editable inside SCBench's venv:
#       uv add --editable /Volumes/X10/owl/adc/adc-labs
#   * ANTHROPIC_API_KEY exported.
#   * Docker daemon running.
set -euo pipefail

SCBENCH_DIR="${SCBENCH_DIR:-/Volumes/X10/owl/adc/slop-code-bench}"
ADC_LABS_DIR="${ADC_LABS_DIR:-/Volumes/X10/owl/adc/adc-labs}"

if [[ ! -d "$SCBENCH_DIR" ]]; then
  echo "SCBench checkout not found at $SCBENCH_DIR" >&2
  exit 1
fi

cd "$SCBENCH_DIR"

# Sanity: ensure adc-labs is installed in the venv. uv add is idempotent.
uv add --editable "$ADC_LABS_DIR" >/dev/null 2>&1 || true

exec uv run python -c "
import sys
import adc_harness.scbench  # populates _AGENT_REGISTRY and _CONFIG_REGISTRY
from slop_code.entrypoints.cli import app
sys.argv[0] = 'slop-code'
app()
" "$@"
