# Universal Library Loader (ULL) — `src/adc_harness/library_loader/`

**Target:** `feat/harness` · **Draft — do not merge until reviewed.**

Adds the ULL: given a source path and a contract, it detects the language,
picks a bridge, scans `ADC-IMPLEMENTS:` markers, and scores implementation
compliance against the contract's declared interface — replacing "read the
whole source tree" with "scan markers + verify interface". Implemented to
`contracts/harness/adc-library-loader-003.md` (flipped `deferred → implemented`,
v1.0 → v1.1).

## Modules (`src/adc_harness/library_loader/`)

| Module | Role |
|---|---|
| `metadata.py` | `LanguageType`, `BridgeType`, `LibraryMetadata`, `select_bridge` |
| `detection.py` | `detect_language(path) -> LanguageType` (total) |
| `verification.py` | `VerificationResult`, `compute_compliance_score` |
| `contract_extractor.py` | `ContractExtractor` → `ContractExpectations` |
| `marker_verifier.py` | `MarkerVerifier.scan()` (ripgrep + stdlib fallback) |
| `bridges/{python,rpc,cli_fallback}.py` | `introspect(metadata) -> tuple[str, ...]` |
| `verifier.py` | `LibraryVerifier.verify(lib, contract) -> VerificationResult` |
| `__init__.py` | `load_library()` + public API |
| `__main__.py` | CLI: `python -m adc_harness.library_loader verify <lib> <contract>` |

## Design notes

- **Python 3.9 import.** `from __future__ import annotations` in every module;
  no PEP-604 in runtime positions. Verified: imports on 3.9.6 and 3.12.
  (`adc_harness.sandbox` itself needs 3.10+ via `slots=True`, so ULL defers its
  sandbox import to call time — it stays 3.9-importable; scanning uses the real
  sandbox on 3.10+.)
- **`msgpack` is an optional `[rpc]` extra.** The RPC bridge defers the import
  and logs an observable WARNING when it's absent, returning `()` (low
  compliance) rather than degrading silently.
- **Totality.** `detect_language`, `MarkerVerifier.scan`, every `introspect`,
  and `LibraryVerifier.verify` never raise: an unreadable path / missing
  toolchain / non-responsive child yields `UNKNOWN` / `()` / a
  `compliance_score=0.0` result with a diagnostic `trace`.
- **Marker scan.** Prefers `rg` (routed through `SandboxedEnvironment`), falls
  back to a stdlib `os.walk` + `re` scan when `rg` is absent. Brackets in
  `ADC-IMPLEMENTS: <id>` are optional to match `block_index/marker_scan.py`;
  ULL's own markers (all 12 from the contract) are self-detected.
- No asyncio / threading / signals / event-hooks; `subprocess` only via the
  sandbox. Frozen dataclasses; str-Enums with `UNKNOWN`/`NONE` sentinels.

## Wiring

Exposed as a CLI (`__main__.py`) invokable via the existing `run_bash` tool,
because tool dispatch is subprocess-argv only — there is no in-process tool
registry to register a Python callable into. Additive: no core/runtime file
touched; default behavior unchanged when the command isn't invoked. A
first-class `verify_library` tool schema would be a deliberate core change —
left as a follow-up.

## Tests

Dart RPC fixture is source-only; its live test skips unless `msgpack` + a `dart`
binary are both present (graceful degradation is covered unconditionally with a
stub), so a clean checkout is green.

```
pytest tests/library_loader/ -q                    → 34 passed, 1 skipped   (clean env; skip = live Dart)
pytest tests/test_worker.py tests/test_runtime.py  → 45 passed              (unchanged from baseline)
```

## Files changed

- New: `src/adc_harness/library_loader/**`, `tests/library_loader/**`
- Edit: `pyproject.toml` — add `[rpc]` extra (`msgpack>=1.0.0`)
- Edit: `contracts/harness/adc-library-loader-003.md` — status/version/append-only changelog
