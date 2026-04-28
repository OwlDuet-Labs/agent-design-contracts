"""AST-based match-exhaustiveness checker.

Implements:
- ADC-IMPLEMENTS: adc-harness-runtime-tool-03      (MatchExhaustivenessChecker)
- ADC-IMPLEMENTS: adc-harness-runtime-datamodel-03 (ExhaustivenessViolation)

Scans Python source for ``match`` statements whose subject is annotated as a
named Coproduct (default ``ComputationResult``) and asserts every Coproduct
variant appears as a ``case`` arm OR a raising ``case _:`` wildcard exists.

Per ``[Constraint: Coproducts Only] <adc-harness-core-constraint-03>`` a
non-raising wildcard is forbidden — even if it covers everything, it
silently absorbs all variants and defeats type-driven completeness.
"""
from __future__ import annotations

import ast
import pathlib
from dataclasses import dataclass


# ADC-IMPLEMENTS: adc-harness-runtime-datamodel-03
@dataclass(frozen=True, slots=True)
class ExhaustivenessViolation:
    """One violation: a ``match`` whose arms fail to cover every Coproduct variant."""

    file_path: pathlib.Path
    lineno: int = 0
    missing_variants: tuple[str, ...] = ()
    match_subject: str = ""


# Default registry covers the harness Coproducts known at design time.
DEFAULT_VARIANT_REGISTRY: dict[str, tuple[str, ...]] = {
    "ComputationResult": ("ProofSuccess", "TypeMismatch", "Escalation"),
    # Phase 8.5.7: expanded from 3 → 5 variants. ``NovelCommand`` is a
    # deprecated alias of ``NewContract`` (same class); the registry tracks
    # the canonical names. ``case NovelCommand():`` arms in old code still
    # satisfy exhaustiveness because the runtime type IS ``NewContract``.
    "RoutedIntent": (
        "Query",
        "RoutineCommand",
        "NewContract",
        "RefineContract",
        "RefactorIntoExisting",
    ),
    "IndexLookupResult": ("IndexHit", "IndexMiss", "IndexStale"),
    "ManagerComputationResult": (
        "ProofSuccess",
        "TypeMismatch",
        "Escalation",
        "CompilerPanic",
    ),
    "TraceEvent": (
        "BlockStarted",
        "BlockEnded",
        "TurnStarted",
        "TurnEnded",
        "ToolCalled",
        "ToolReturned",
        "ThrashingDetected",
        "RollbackPerformed",
        "WorkspaceUnchanged",
        "LLMUsage",
    ),
    # Phase 9: SCBench Agent plugin per-checkpoint outcomes.
    "CheckpointOutcome": (
        "CheckpointSuccess",
        "CheckpointFailure",
        "CheckpointBudgetCapped",
    ),
}


def _resolve_subject_type(
    match_node: ast.Match, scope: list[ast.AST]
) -> str | None:
    """Resolve the type annotation of the match subject by walking enclosing scope.

    The checker accepts annotations from:
    - ``ast.AnnAssign`` (``foo: ComputationResult = ...``)
    - Function parameter annotations
    - Return-type annotations of the function whose body contains the match

    Returns the bare name of the annotation if discoverable; otherwise ``None``.
    """
    subject = match_node.subject
    if not isinstance(subject, ast.Name):
        # Subject is an expression (e.g., ``self.compute()``); rely on the
        # enclosing function's return-type annotation if present.
        for parent in reversed(scope):
            if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef)):
                return _annotation_name(parent.returns)
        return None
    target = subject.id
    # Walk scope from innermost outward looking for an annotation of ``target``.
    for parent in reversed(scope):
        if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for arg in parent.args.args + parent.args.kwonlyargs:
                if arg.arg == target:
                    name = _annotation_name(arg.annotation)
                    if name:
                        return name
        # AnnAssign / Assign with annotation in body.
        for child in ast.walk(parent):
            if isinstance(child, ast.AnnAssign) and isinstance(child.target, ast.Name):
                if child.target.id == target:
                    name = _annotation_name(child.annotation)
                    if name:
                        return name
            if isinstance(child, ast.FunctionDef) and child is parent:
                if child.returns is not None and isinstance(subject, ast.Name):
                    # not target-specific; skip
                    pass
    return None


def _annotation_name(annotation: ast.AST | None) -> str | None:
    if annotation is None:
        return None
    if isinstance(annotation, ast.Name):
        return annotation.id
    if isinstance(annotation, ast.Attribute):
        return annotation.attr
    if isinstance(annotation, ast.Subscript):
        # e.g. ``Optional[ComputationResult]`` or ``list[Foo]`` — return outer name.
        return _annotation_name(annotation.value)
    if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
        return annotation.value
    return None


def _case_pattern_names(case: ast.match_case) -> tuple[bool, list[str]]:
    """Return ``(is_wildcard, variant_names)`` for one match arm.

    A wildcard arm is ``case _:`` (a ``MatchAs`` with no ``pattern``); we report
    such arms via ``is_wildcard``. ``MatchClass`` patterns (``case Foo(...):``)
    contribute their class name to ``variant_names``. Other patterns
    (``MatchValue``, etc.) are not counted as Coproduct coverage.
    """
    pattern = case.pattern
    if isinstance(pattern, ast.MatchAs) and pattern.pattern is None and pattern.name is None:
        return True, []
    names: list[str] = []
    _collect_pattern_names(pattern, names)
    return False, names


def _collect_pattern_names(pattern: ast.AST, sink: list[str]) -> None:
    if isinstance(pattern, ast.MatchClass):
        cls = pattern.cls
        if isinstance(cls, ast.Name):
            sink.append(cls.id)
        elif isinstance(cls, ast.Attribute):
            sink.append(cls.attr)
    elif isinstance(pattern, ast.MatchOr):
        for alt in pattern.patterns:
            _collect_pattern_names(alt, sink)
    elif isinstance(pattern, ast.MatchAs) and pattern.pattern is not None:
        _collect_pattern_names(pattern.pattern, sink)


def _wildcard_raises(case: ast.match_case) -> bool:
    """Return True iff a ``case _:`` arm contains a ``raise`` in its body."""
    return any(isinstance(node, ast.Raise) for node in ast.walk(ast.Module(body=case.body, type_ignores=[])))


# ADC-IMPLEMENTS: adc-harness-runtime-tool-03
def check_match_exhaustiveness(
    source_path: pathlib.Path,
    sum_type: str = "ComputationResult",
    variant_registry: dict[str, tuple[str, ...]] | None = None,
) -> list[ExhaustivenessViolation]:
    """Walk ``source_path`` AST and return any non-exhaustive matches.

    Determinism: same input → same output. No code from ``source_path`` is
    executed; the checker operates exclusively on the parsed AST.
    """
    registry = dict(DEFAULT_VARIANT_REGISTRY)
    if variant_registry:
        registry.update(variant_registry)
    if sum_type not in registry:
        raise ValueError(
            f"check_match_exhaustiveness: unknown sum_type {sum_type!r}; "
            f"register it via variant_registry. Known: {sorted(registry)}"
        )
    expected_variants = set(registry[sum_type])
    if not source_path.exists():
        return []
    tree = ast.parse(source_path.read_text(), filename=str(source_path))
    violations: list[ExhaustivenessViolation] = []
    _walk(tree, [tree], source_path, sum_type, expected_variants, violations)
    return violations


def _walk(
    node: ast.AST,
    scope: list[ast.AST],
    source_path: pathlib.Path,
    sum_type: str,
    expected_variants: set[str],
    violations: list[ExhaustivenessViolation],
) -> None:
    is_scope = isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    new_scope = scope + [node] if is_scope else scope
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.Match):
            _check_match(child, new_scope, source_path, sum_type, expected_variants, violations)
        _walk(child, new_scope, source_path, sum_type, expected_variants, violations)


def _check_match(
    match_node: ast.Match,
    scope: list[ast.AST],
    source_path: pathlib.Path,
    sum_type: str,
    expected_variants: set[str],
    violations: list[ExhaustivenessViolation],
) -> None:
    resolved_type = _resolve_subject_type(match_node, scope)
    if resolved_type != sum_type:
        # Match is over a different type; outside this checker's mandate.
        return
    seen: set[str] = set()
    has_wildcard = False
    raising_wildcard = False
    for case in match_node.cases:
        is_wild, names = _case_pattern_names(case)
        if is_wild:
            has_wildcard = True
            if _wildcard_raises(case):
                raising_wildcard = True
        else:
            seen.update(names)
    subject_text = ast.unparse(match_node.subject)
    if raising_wildcard:
        return  # Defensive guard counts as exhaustive.
    if has_wildcard and not raising_wildcard:
        # Non-raising wildcard absorbs variants silently — forbidden.
        violations.append(
            ExhaustivenessViolation(
                file_path=source_path,
                lineno=match_node.lineno,
                missing_variants=tuple(sorted(expected_variants)),
                match_subject=subject_text,
            )
        )
        return
    missing = expected_variants - seen
    if missing:
        violations.append(
            ExhaustivenessViolation(
                file_path=source_path,
                lineno=match_node.lineno,
                missing_variants=tuple(sorted(missing)),
                match_subject=subject_text,
            )
        )


__all__ = [
    "DEFAULT_VARIANT_REGISTRY",
    "ExhaustivenessViolation",
    "check_match_exhaustiveness",
]
