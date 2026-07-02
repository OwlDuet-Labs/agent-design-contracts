# ULL Phase 10 — one-page summary for Milo

**Branch:** `session-2026-07-02` (local, reset onto `origin/feat/harness` @ `c80b9c4`).
**Status:** done, committed locally. **Nothing pushed. No PR opened. Nothing merged.**
**Eventual PR target:** `feat/harness` — never `main`. PR body is ready in `PR_ULL_PHASE10.md`.

## What I did
Executed **Tad's roadmap Phase 10**: ported the Universal Library Loader from the
dead PR #8 into `src/adc_harness/library_loader/`, implemented **to Tad's
contract** (`adc-library-loader-003.md`), fixed the two known defects, adapted to
harness conventions, flipped the contract to `implemented`, and landed the
optional wiring additively.

## The two defects (both fixed & verified)
1. **PEP-604 broke Python 3.9 import.** Added `from __future__ import
   annotations` everywhere. → imports on **3.9.6 AND 3.12**.
2. **`msgpack` undeclared → silent RPC failure** (root of PR #8's 8 red Dart
   tests). Added a `[rpc]` extra, deferred the import, made the fallback log an
   observable WARNING instead of degrading silently.

## Dart tests
**Skip-without-a-built-binary.** Fixture is source-only; the live Dart test skips
unless `msgpack` + a `dart` binary are both present. Graceful-degradation is
tested unconditionally with a stub. A clean checkout is green.

## Wiring (step 5) — LANDED, additive
The harness has no in-process tool registry (it dispatches tools as subprocess
argv), so I exposed ULL as a CLI (`python -m adc_harness.library_loader verify …`)
invokable via the existing `run_bash` tool. **Zero core/runtime files touched.**
Harness worker+runtime tests stayed at **45 passed** (== baseline).

## Test evidence
- `pytest tests/library_loader/ -q` → **34 passed, 1 skipped** (clean env; the
  skip is the live Dart test).
- Harness own tests: `tests/test_worker.py tests/test_runtime.py` → **45 passed**.
- Broader sweep (sandbox/verifier/contract_schema/mutator/domain) → **66 passed**.
- ULL **dogfoods itself**: its `MarkerVerifier` finds all 12 contract markers in
  the ported tree.

## Files changed
- **New:** `src/adc_harness/library_loader/**`, `tests/library_loader/**`
- **Edit:** `pyproject.toml` (`[rpc]` extra), `contracts/harness/adc-library-loader-003.md` (status/version/append-only changelog)

## What you should do
1. Review `PR_ULL_PHASE10.md` (full write-up) and the diff.
2. One judgment call for Tad: I landed wiring as a **CLI** (additive, no core
   changes). If he'd rather have a first-class `verify_library` tool schema in
   `anthropic_client.py` + a worker dispatch branch, that's a deliberate core
   change I left as a documented follow-up.
3. When you're ready, push `session-2026-07-02` and open the PR against
   `feat/harness` yourself.

## Guardrails honored
No push, no PR, no merge, no `main`. Core/runtime untouched beyond the contract
flip + `[rpc]` extra + the additive CLI. `owlduet-app-metrics` and sibling
worktrees untouched. The `BRIEF_*.md` session artifact is left untracked (not
committed).
