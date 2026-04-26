---
contract_id: "adc-library-loader-003"
title: "Universal Library Loader (ULL) — Cross-Language Library Verification (Deferred)"
author: "OwlDuet-Labs"
status: "deferred"
version: 1.0
created_date: "2026-04-25"
last_updated: "2026-04-25"
---

> **DEFERRED IMPLEMENTATION:** This contract MUST NOT be implemented until contracts `adc-harness-core-001.md` and `adc-harness-runtime-002.md` are complete and end-to-end validated against their `success_command` gates. ULL is a cherry-pick of orthogonal infrastructure from PR #8 (`OwlDuet-Labs/agent-design-contracts#8`, which we are NOT merging) — the harness is the prerequisite, not a co-deliverable.

### [Rationale: Library Loader Rationale] <adc-library-loader-rationale-01>
The Universal Library Loader (ULL) is a cross-language library verification utility that determines, for a given source path or library reference: (a) what language the library is written in, (b) which bridge strategy can call into it from Python, and (c) whether its actual implementation matches the interface declared in an ADC contract's Parity sections.

**Why cherry-pick, not merge:** PR #8 bundles ULL with a sequential workflow orchestrator we are explicitly replacing with the typed harness. The ULL component itself is sound and orthogonal — it has no event-hook dependencies, it is a pure tool callable through `SandboxedEnvironment`, and it directly reduces auditor token cost by replacing "read 5000 lines of source" with "scan markers + verify interface".

**How the harness uses it:** `MorphismEvaluator` exposes ULL as one of the `low_level_tools` available to the worker LLM. When a step's success criterion involves verifying that a multi-language library exposes the contract-declared interface (e.g., a Dart RPC bridge implementing a Python-defined data model), the worker dispatches a single `LibraryVerifier.verify(...)` call rather than reading and reasoning over the full source tree. The Sandbox provides the I/O envelope; ULL provides the structured analysis.

**What changes from PR #8:** Files are placed under `src/adc_harness/library_loader/` (not `src/adc/library_loader/`) to live inside the new harness package namespace.

### [Implementation: ULL Architecture] <adc-library-loader-impl-01>
Six modules wired around a single entry point:

1. `metadata.py` — Sum-type ADTs (`LanguageType`, `BridgeType`, `LibraryMetadata`).
2. `detection.py` — Language detection from file extensions and project metadata.
3. `bridges/` — Three execution strategies: in-process (`python_bridge`), structured RPC (`rpc_bridge`), shell-out (`cli_fallback`).
4. `marker_verifier.py` — `ADC-IMPLEMENTS:` marker scan via `ripgrep`.
5. `contract_extractor.py` — Pulls the expected interface (file globs, function signatures) from a contract's Parity sections.
6. `verifier.py` / `verification.py` — Top-level `LibraryVerifier` that composes detection + bridge selection + marker scan + interface match into a compliance score.

**Parity:**
- **Implementation Scope:** `src/adc_harness/library_loader/`
- **Tests:** `tests/library_loader/`

---

### [DataModel: LanguageType] <adc-library-loader-datamodel-01>
Enumerates languages ULL can detect and bridge into.

```python
from enum import Enum

class LanguageType(str, Enum):
    PYTHON = "python"
    NODE = "node"
    RUST = "rust"
    GO = "go"
    JAVA = "java"
    DART = "dart"
    UNKNOWN = "unknown"
```

**Functional Design Note:** `UNKNOWN` is the sentinel for detection failure — used in place of `Optional[LanguageType]`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/library_loader/metadata.py::LanguageType`
- **Tests:** `tests/library_loader/test_metadata.py::test_language_type_string_values`

### [DataModel: BridgeType] <adc-library-loader-datamodel-02>
Enumerates the three execution strategies for crossing into a target language.

```python
class BridgeType(str, Enum):
    DIRECT_IMPORT = "direct_import"     # Same-language; e.g., importing a Python library directly.
    RPC_SUBPROCESS = "rpc_subprocess"   # Spawn a long-lived child speaking JSON-RPC over stdio.
    CLI_FALLBACK = "cli_fallback"       # Shell out to the language's CLI for one-shot calls.
    NONE = "none"                       # No viable bridge; library is non-callable from Python.
```

**Selection Policy:**
- Python → `DIRECT_IMPORT`
- Node, Dart → `RPC_SUBPROCESS` (persistent JSON-RPC bridge)
- Rust, Go, Java → `CLI_FALLBACK` (compile-and-call or invoke pre-built binary)

**Parity:**
- **Implementation Scope:** `src/adc_harness/library_loader/metadata.py::BridgeType`
- **Tests:** `tests/library_loader/test_metadata.py::test_bridge_type_selection_policy`

### [DataModel: LibraryMetadata] <adc-library-loader-datamodel-03>
Structured description of a detected library.

- `name: str` — Logical library name (defaults to `""`)
- `path: str` — Absolute path to the library root (defaults to `""`)
- `language: LanguageType` — Detected language (defaults to `LanguageType.UNKNOWN`)
- `bridge: BridgeType` — Selected bridge strategy (defaults to `BridgeType.NONE`)
- `version: str` — Detected version string from project metadata (defaults to `""`)
- `entry_points: tuple[str, ...]` — Public symbols/CLI commands the library exposes (defaults to `()`)

**Functional Design Note:** Frozen dataclass; defaults eliminate Optionals. `UNKNOWN`/`NONE`/`""` carry the absence semantics.

**Parity:**
- **Implementation Scope:** `src/adc_harness/library_loader/metadata.py::LibraryMetadata`
- **Tests:** `tests/library_loader/test_metadata.py::test_library_metadata_defaults`

### [DataModel: VerificationResult] <adc-library-loader-datamodel-04>
Output of `LibraryVerifier.verify`. Compliance is reported as a score plus structured diagnostics.

- `library: LibraryMetadata` — The library that was verified
- `compliance_score: float` — In `[0.0, 1.0]`; weighted blend of marker-coverage and interface-match (defaults to `0.0`)
- `markers_found: tuple[str, ...]` — `ADC-IMPLEMENTS:` block IDs discovered in source (defaults to `()`)
- `markers_expected: tuple[str, ...]` — Block IDs declared in the contract's Parity sections (defaults to `()`)
- `interface_matches: tuple[str, ...]` — Symbols present in source that match contract-declared interface (defaults to `()`)
- `interface_missing: tuple[str, ...]` — Contract-declared symbols that are NOT present in source (defaults to `()`)
- `trace: str` — Truncated diagnostic text suitable for inclusion in a `TypeMismatch.trace` (defaults to `""`)

**Compliance Score Formula:**
```
score = 0.5 * (len(markers_found ∩ markers_expected) / max(1, len(markers_expected)))
      + 0.5 * (len(interface_matches) / max(1, len(interface_matches) + len(interface_missing)))
```

**Parity:**
- **Implementation Scope:** `src/adc_harness/library_loader/verification.py::VerificationResult`
- **Tests:** `tests/library_loader/test_verification.py::test_score_formula`

---

### [Algorithm: Language Detection] <adc-library-loader-algo-01>
Detects `LanguageType` from a library path using a deterministic priority order.

**Inputs:** `path: str` — absolute library root.

**Priority Order:**
1. **Project metadata files (highest priority):**
   - `pyproject.toml` or `setup.py` → `PYTHON`
   - `package.json` → `NODE`
   - `Cargo.toml` → `RUST`
   - `go.mod` → `GO`
   - `pom.xml` or `build.gradle` → `JAVA`
   - `pubspec.yaml` → `DART`
2. **File extension census (fallback):** Walk the tree; count files by extension; assign to the language owning the plurality. Mapping:
   - `.py` → PYTHON, `.js`/`.ts`/`.mjs` → NODE, `.rs` → RUST, `.go` → GO, `.java`/`.kt` → JAVA, `.dart` → DART
3. **Empty/unrecognized tree:** return `LanguageType.UNKNOWN`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/library_loader/detection.py::detect_language`
- **Tests:**
  - `tests/library_loader/test_detection.py::test_metadata_takes_priority_over_extensions`
  - `tests/library_loader/test_detection.py::test_extension_plurality_fallback`
  - `tests/library_loader/test_detection.py::test_empty_tree_returns_unknown`

---

### [Tool: LibraryVerifier] <adc-library-loader-tool-01>
The top-level entry point. Composes detection, bridge selection, marker scanning, and interface extraction into a single `VerificationResult`.

**Interface:**
- `verify(library_path: str, contract_path: str) -> VerificationResult`

**Behavior:**
1. Call `detect_language(library_path)` → `LanguageType`.
2. Select `BridgeType` per the policy in `BridgeType`'s docstring.
3. Call `ContractExtractor.extract(contract_path)` to obtain expected markers and expected interface symbols.
4. Call `MarkerVerifier.scan(library_path)` to obtain present markers.
5. Use the selected bridge to introspect the library's public symbols.
6. Compute the `compliance_score` and assemble `VerificationResult`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/library_loader/__init__.py::load_library`, `src/adc_harness/library_loader/verifier.py::LibraryVerifier`
- **Tests:** `tests/library_loader/test_verifier.py`

### [Tool: MarkerVerifier] <adc-library-loader-tool-02>
Scans a source tree for `ADC-IMPLEMENTS: <id>` markers using `ripgrep`. Routed through `SandboxedEnvironment` so it inherits timeout and stdin-killing protections.

**Interface:**
- `scan(library_path: str) -> tuple[str, ...]` — Returns the deduplicated, sorted tuple of block IDs found.

**Behavior:**
- Invokes `rg --no-heading --only-matching 'ADC-IMPLEMENTS:\s*<([^>]+)>' <library_path>` via the harness Sandbox.
- Parses captured group 1 from each match line.
- Empty result tuple is the legitimate "no markers found" outcome — not an error.

**Parity:**
- **Implementation Scope:** `src/adc_harness/library_loader/marker_verifier.py::MarkerVerifier`
- **Tests:**
  - `tests/library_loader/test_marker_verifier.py::test_finds_markers_in_python`
  - `tests/library_loader/test_marker_verifier.py::test_handles_no_markers`
  - `tests/library_loader/test_marker_verifier.py::test_deduplicates`

### [Tool: ContractExtractor] <adc-library-loader-tool-03>
Parses an ADC contract file and returns the expected interface declared in its Parity sections.

**Interface:**
- `extract(contract_path: str) -> ContractExpectations` where `ContractExpectations` is a frozen dataclass with:
  - `expected_markers: tuple[str, ...]` — Block IDs from `### [Type: Name] <ID>` headings
  - `implementation_globs: tuple[str, ...]` — Paths globbed from `**Implementation Scope:** \`...\`` and `**File:** \`...\`` lines
  - `expected_symbols: tuple[str, ...]` — Class/function names parsed out of the implementation paths inside Parity sections

**Behavior:**
- Reads the file as text. Walks block headings to collect `<id>` tags.
- Scans each `**Parity:**` section for fenced paths and extracts globs.
- Returns the assembled expectations; never raises on missing sections (empty tuples are valid).

**Parity:**
- **Implementation Scope:** `src/adc_harness/library_loader/contract_extractor.py::ContractExtractor`
- **Tests:** `tests/library_loader/test_contract_extractor.py`

### [Tool: PythonBridge] <adc-library-loader-tool-04>
In-process bridge for same-language verification.

**Interface:**
- `introspect(metadata: LibraryMetadata) -> tuple[str, ...]` — Returns public symbols exposed by the library (top-level public functions, classes, dataclasses).

**Behavior:**
- Uses `importlib.import_module` and `inspect` to enumerate `__all__` (preferred) or non-underscore-prefixed names.
- Catches `ImportError` and returns `()` — surfaced as low compliance, not raised.

**Parity:**
- **Implementation Scope:** `src/adc_harness/library_loader/bridges/python_bridge.py::PythonBridge`
- **Tests:** `tests/library_loader/test_python_bridge.py`

### [Tool: RPCBridge] <adc-library-loader-tool-05>
Out-of-process JSON-RPC bridge for languages with no in-process FFI from Python (Node, Dart).

**Interface:**
- `introspect(metadata: LibraryMetadata) -> tuple[str, ...]` — Spawns a long-lived child process that exposes a `list_symbols` JSON-RPC method; returns the symbol tuple.

**Behavior:**
- Subprocess is spawned via `SandboxedEnvironment.run` so timeout and stdin-killing apply.
- Communication is line-delimited JSON-RPC over stdio.
- A non-responsive child (timeout) yields `()` — degrades gracefully into a low compliance score.

**Parity:**
- **Implementation Scope:** `src/adc_harness/library_loader/bridges/rpc_bridge.py::RPCBridge`
- **Tests:** `tests/library_loader/test_rpc_bridge.py`

### [Tool: CLIFallback] <adc-library-loader-tool-06>
Last-resort bridge for languages whose toolchains expose introspection only via CLI (Rust, Go, Java).

**Interface:**
- `introspect(metadata: LibraryMetadata) -> tuple[str, ...]`

**Behavior:**
- Per-language strategy:
  - Rust → `cargo metadata --format-version 1` + parse `targets[].name`
  - Go → `go list -json ./...`
  - Java → `javap -public` against compiled `.class` files
- All shell-outs route through `SandboxedEnvironment.run`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/library_loader/bridges/cli_fallback.py::CLIFallback`
- **Tests:** `tests/library_loader/test_cli_fallback.py`

---

### [TestScenario: Language Detection Priority] <adc-library-loader-test-01>
**Acceptance Command:**
```
pytest tests/library_loader/test_detection.py
```
**Pass Criteria:** Project-metadata signal beats extension census; tree containing both `pyproject.toml` and a majority of `.dart` files is classified as `PYTHON`.

**Parity:**
- **Implementation Scope:** `src/adc_harness/library_loader/detection.py`
- **Tests:** `tests/library_loader/test_detection.py`

### [TestScenario: Marker Verifier via Ripgrep] <adc-library-loader-test-02>
**Acceptance Command:**
```
pytest tests/library_loader/test_marker_verifier.py
```
**Pass Criteria:** Finds `ADC-IMPLEMENTS:` markers across `.py`, `.dart`, `.rs` source files; deduplicates; returns sorted tuple; empty tree returns `()` without error.

**Parity:**
- **Implementation Scope:** `src/adc_harness/library_loader/marker_verifier.py`
- **Tests:** `tests/library_loader/test_marker_verifier.py`

### [TestScenario: End-to-End Verification on Sample Library] <adc-library-loader-test-03>
**Acceptance Command:**
```
pytest tests/library_loader/test_verifier.py
```
**Pass Criteria:**
- A Python library with 4/5 expected markers and full interface match scores ≈ 0.9.
- A Dart library reachable only via RPC and missing all interface symbols scores 0.0 with `interface_missing` populated.
- An unreadable path produces `VerificationResult(compliance_score=0.0, trace=<diagnostic>)` and does NOT raise.

**Parity:**
- **Implementation Scope:** `src/adc_harness/library_loader/verifier.py`
- **Tests:** `tests/library_loader/test_verifier.py`
