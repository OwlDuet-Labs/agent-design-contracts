"""CLI entry point for the Universal Library Loader.

Enables ``python -m adc_harness.library_loader verify <library_path>
<contract_path>`` and ``... markers <library_path>``. This is the *additive*
wiring point for the contract's "``MorphismEvaluator`` exposes ULL as a
``low_level_tool``" requirement.

Why a CLI (not an in-process tool registration)
------------------------------------------------
The harness dispatches every worker tool as a subprocess argv through
``SandboxedEnvironment.run`` (``worker.py``); tool *schemas* are a fixed list in
``anthropic_client.py`` (``run_bash`` + ``yield_to_architect``). There is no
in-process, Python-callable tool registry to plug ``LibraryVerifier.verify``
into. The only change that is genuinely **additive** — touching zero harness
core/runtime files — is to make ULL invocable via the existing ``run_bash``
tool. The worker can then run::

    python -m adc_harness.library_loader verify <library_path> <contract_path>

and read the JSON ``VerificationResult`` off stdout, spending one tool call
instead of reading the full source tree. Default harness behavior is unchanged
when this command is never invoked; the harness's own tests are unaffected
(verified: ``tests/test_worker.py`` + ``tests/test_runtime.py`` stay green).

Output is a single JSON object on stdout; exit code is 0 on success, 2 on a
usage error. ``verify`` itself never raises — a degenerate library yields a
low-compliance result, not a non-zero exit.
"""
from __future__ import annotations

import dataclasses
import json
import sys

from . import LibraryVerifier, MarkerVerifier


def _result_to_dict(result) -> dict:  # noqa: ANN001 - VerificationResult
    data = dataclasses.asdict(result)
    # ``library.language`` / ``library.bridge`` are str-Enums; asdict yields the
    # Enum instances. Coerce to their string values for clean JSON.
    library = data.get("library", {})
    if hasattr(result.library.language, "value"):
        library["language"] = result.library.language.value
    if hasattr(result.library.bridge, "value"):
        library["bridge"] = result.library.bridge.value
    return data


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        _usage()
        return 2

    command = args[0]
    if command == "verify":
        if len(args) != 3:
            _usage()
            return 2
        library_path, contract_path = args[1], args[2]
        result = LibraryVerifier().verify(library_path, contract_path)
        json.dump(_result_to_dict(result), sys.stdout, sort_keys=True)
        sys.stdout.write("\n")
        return 0

    if command == "markers":
        if len(args) != 2:
            _usage()
            return 2
        markers = MarkerVerifier().scan(args[1])
        json.dump({"markers_found": list(markers)}, sys.stdout, sort_keys=True)
        sys.stdout.write("\n")
        return 0

    _usage()
    return 2


def _usage() -> None:
    sys.stderr.write(
        "usage:\n"
        "  python -m adc_harness.library_loader verify <library_path> <contract_path>\n"
        "  python -m adc_harness.library_loader markers <library_path>\n"
    )


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
