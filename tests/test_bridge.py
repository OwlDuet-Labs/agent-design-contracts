"""Tests for src/adc_harness/manager/bridge.py.

Validates Parity for:
- adc-harness-manager-tool-01      (invoke_adc_compiler)
- adc-harness-manager-datamodel-02 (CompilerPanic)
- adc-harness-manager-constraint-02 (Synchronous Manager — blocking)
- adc-harness-manager-constraint-03 (Coproducts Only at the Bridge — four variants)

The tests use a stub Compiler subprocess (a Python -c one-liner) so the
exit-code → variant mapping is exercised end-to-end without depending on the
LLM-bound runtime path.
"""
from __future__ import annotations

import dataclasses
import json
import sys
import textwrap
import time

import pytest
import yaml

from src.adc_harness.domain import Escalation, ProofSuccess, TypeMismatch
from src.adc_harness.manager.bridge import (
    CompilerPanic,
    invoke_adc_compiler,
    invoke_adc_compiler_typed,
)
from src.adc_harness.manager.contract_schema import INHERITED_GLOBAL_RULES


def _write_valid_contract(tmp_path) -> str:
    contract_path = tmp_path / "valid.yaml"
    contract_path.write_text(
        yaml.safe_dump(
            {
                "intent": "test",
                "global_rules": list(INHERITED_GLOBAL_RULES),
                "sequence": [
                    {
                        "step_id": "01_step",
                        "description": "x",
                        "complexity": "routine_coding",
                        "low_level_tools": ["run_bash"],
                        "success_command": "pytest tests/",
                    }
                ],
            }
        )
    )
    return str(contract_path)


def _write_stub_runtime(
    tmp_path, exit_code: int, *, sleep_s: float = 0.0, basename: str = "fake_runtime.py"
) -> str:
    """Write a fake adc_harness.runtime stub launchable as the python_executable.

    The bridge constructs argv ``[python_executable, "-m", "adc_harness.runtime",
    "--contract", <path>]``. Marking the stub executable + shebang means the
    OS launches it directly; the stub ignores the ``-m adc_harness.runtime``
    arguments and emits the canonical envelope.
    """
    launcher = tmp_path / basename
    body = textwrap.dedent(
        f"""\
        #!{sys.executable}
        import sys
        import time
        import json
        time.sleep({sleep_s})
        contract_path = ''
        for i, arg in enumerate(sys.argv):
            if arg == '--contract' and i + 1 < len(sys.argv):
                contract_path = sys.argv[i + 1]
        envelope = {{
            'status': {'complete' if exit_code == 0 else ('halted_on_mismatch' if exit_code == 130 else ('escalated' if exit_code == 140 else 'panic'))!r},
            'final_sha': 'a' * 40,
            'results': [
                {{
                    'variant': {'ProofSuccess' if exit_code == 0 else ('TypeMismatch' if exit_code == 130 else ('Escalation' if exit_code == 140 else 'unknown'))!r},
                    'step_id': '01_step',
                    'git_sha': 'a' * 40 if {exit_code} == 0 else '',
                    'summary': 'ok',
                    'trace': 'fail-trace' if {exit_code} == 130 else '',
                    'failed_command': 'pytest' if {exit_code} == 130 else '',
                    'turn_count': 12 if {exit_code} == 130 else 0,
                    'reason': 'explicit_yield:under_specified' if {exit_code} == 140 else '',
                    'accumulated_trace': 'why' if {exit_code} == 140 else '',
                }}
            ]
        }}
        sys.stdout.write(json.dumps(envelope) + '\\n')
        sys.stdout.flush()
        sys.exit({exit_code})
        """
    )
    launcher.write_text(body)
    import os
    import stat
    launcher.chmod(launcher.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return str(launcher)


def _bridge_with_stub_runtime(contract_path: str, stub_path: str, **kw):
    """Invoke the bridge with python_executable wired to an executable stub."""
    return invoke_adc_compiler_typed(
        contract_path, python_executable=stub_path, **kw
    )


def test_panic_dataclass_is_frozen() -> None:
    panic = CompilerPanic(exit_code=139, contract_path="/tmp/x.yaml")
    assert dataclasses.is_dataclass(panic)
    with pytest.raises(dataclasses.FrozenInstanceError):
        panic.exit_code = 0  # type: ignore[misc]


def test_invalid_contract_short_circuits_without_invocation(tmp_path) -> None:
    """An invalid draft synthesizes TypeMismatch with no subprocess call."""
    bad = tmp_path / "bad.yaml"
    bad.write_text(
        yaml.safe_dump(
            {
                "intent": "broken",
                "global_rules": [],  # missing inherited rules
                "sequence": [
                    {
                        "step_id": "bootstrap",  # bad regex
                        "description": "x",
                        "complexity": "speculative",  # unknown
                        "low_level_tools": [],  # empty
                        "success_command": "vibes",  # not allowlisted
                    }
                ],
            }
        )
    )
    result = invoke_adc_compiler_typed(str(bad))
    assert isinstance(result, TypeMismatch)
    assert "<contract validation>" == result.failed_command
    assert "validate failed" in result.trace


def test_exit_zero_maps_to_proof_success(tmp_path) -> None:
    contract_path = _write_valid_contract(tmp_path)
    stub = _write_stub_runtime(tmp_path, exit_code=0)
    result = _bridge_with_stub_runtime(contract_path, stub)
    assert isinstance(result, ProofSuccess)
    assert result.git_sha == "a" * 40


def test_exit_130_maps_to_type_mismatch(tmp_path) -> None:
    contract_path = _write_valid_contract(tmp_path)
    stub = _write_stub_runtime(tmp_path, exit_code=130)
    result = _bridge_with_stub_runtime(contract_path, stub)
    assert isinstance(result, TypeMismatch)
    assert result.step_id == "01_step"
    assert "fail-trace" in result.trace


def test_exit_140_maps_to_escalation(tmp_path) -> None:
    contract_path = _write_valid_contract(tmp_path)
    stub = _write_stub_runtime(tmp_path, exit_code=140)
    result = _bridge_with_stub_runtime(contract_path, stub)
    assert isinstance(result, Escalation)
    assert result.reason.startswith("explicit_yield")


def test_unknown_exit_maps_to_compiler_panic(tmp_path) -> None:
    contract_path = _write_valid_contract(tmp_path)
    stub = _write_stub_runtime(tmp_path, exit_code=139)  # SIGSEGV-style
    result = _bridge_with_stub_runtime(contract_path, stub)
    assert isinstance(result, CompilerPanic)
    assert result.exit_code == 139
    assert result.contract_path == contract_path


def test_panic_on_unknown_exit_code(tmp_path) -> None:
    """Alias of test_unknown_exit_maps_to_compiler_panic with a different code."""
    contract_path = _write_valid_contract(tmp_path)
    stub = _write_stub_runtime(tmp_path, exit_code=137)  # OOM-style
    result = _bridge_with_stub_runtime(contract_path, stub)
    assert isinstance(result, CompilerPanic)
    assert result.exit_code == 137


def test_bridge_returns_one_of_four_variants(tmp_path) -> None:
    """All four exit codes map to the four documented variants."""
    contract_path = _write_valid_contract(tmp_path)
    expected = {
        0: ProofSuccess,
        130: TypeMismatch,
        140: Escalation,
        7: CompilerPanic,
    }
    for code, cls in expected.items():
        stub = _write_stub_runtime(tmp_path, exit_code=code, basename=f"stub_{code}.py")
        result = _bridge_with_stub_runtime(contract_path, stub)
        assert isinstance(result, cls), f"exit {code}: got {type(result).__name__}"


def test_bridge_blocks_until_completion(tmp_path) -> None:
    """The bridge waits for the subprocess to finish before returning."""
    contract_path = _write_valid_contract(tmp_path)
    stub = _write_stub_runtime(tmp_path, exit_code=0, sleep_s=0.5)
    started = time.monotonic()
    result = _bridge_with_stub_runtime(contract_path, stub)
    elapsed = time.monotonic() - started
    assert isinstance(result, ProofSuccess)
    assert elapsed >= 0.5


def test_wall_clock_timeout_yields_panic(tmp_path) -> None:
    contract_path = _write_valid_contract(tmp_path)
    stub = _write_stub_runtime(tmp_path, exit_code=0, sleep_s=5)
    result = _bridge_with_stub_runtime(contract_path, stub, timeout_s=1)
    assert isinstance(result, CompilerPanic)
    assert "timeout" in result.stderr_tail.lower()


def test_stderr_truncated_to_bottom_2000(tmp_path) -> None:
    """Stderr is bottom-truncated when the panic path captures it."""
    import stat as _stat
    contract_path = _write_valid_contract(tmp_path)
    stub = tmp_path / "noisy_stub.py"
    stub.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "sys.stderr.write('z' * 5000)\n"
        "sys.stderr.flush()\n"
        "sys.exit(42)\n"
    )
    stub.chmod(stub.stat().st_mode | _stat.S_IXUSR | _stat.S_IXGRP | _stat.S_IXOTH)
    result = _bridge_with_stub_runtime(contract_path, str(stub))
    assert isinstance(result, CompilerPanic)
    assert len(result.stderr_tail) <= 2000 + len("[…truncated 99999 chars…]\n")


def test_serialized_json_envelope_has_variant_field(tmp_path) -> None:
    """The LLM-facing string return is a JSON object with a ``variant`` key."""
    contract_path = _write_valid_contract(tmp_path)
    stub = _write_stub_runtime(tmp_path, exit_code=0)
    payload = invoke_adc_compiler(contract_path, python_executable=stub)
    parsed = json.loads(payload)
    assert parsed["variant"] == "ProofSuccess"
