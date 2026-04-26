"""Contract discovery utility.

Implements:
- ADC-IMPLEMENTS: adc-harness-dispatcher-tool-02 (list_adc_contracts)
"""
from __future__ import annotations

import pathlib
from dataclasses import dataclass
from typing import Iterable

import yaml


@dataclass(frozen=True, slots=True)
class ContractListing:
    """One entry per ADC contract discovered under the project's contracts/ tree."""

    contract_id: str = ""
    title: str = ""
    path: str = ""
    status: str = ""


# ADC-IMPLEMENTS: adc-harness-dispatcher-tool-02
def list_adc_contracts(root: str = "contracts/") -> tuple[ContractListing, ...]:
    """Walk ``root`` recursively and return all ADC contracts found.

    Per the contract:
    1. Walks ``root`` recursively, finding every ``.md`` and ``.yaml`` file.
    2. Parses YAML front-matter; on parse failure, skips silently.
    3. Requires both ``contract_id`` and ``title`` keys; otherwise skips.
    4. Returns deduplicated, alphabetically-sorted-by-``contract_id`` tuple.
    5. Empty root produces an empty tuple — legitimate.
    """
    root_path = pathlib.Path(root)
    if not root_path.exists():
        return ()
    seen: dict[str, ContractListing] = {}
    for path in _iter_candidate_files(root_path):
        listing = _parse_listing(path)
        if listing is None:
            continue
        # Deduplicate by contract_id; first wins (deterministic by sort order).
        seen.setdefault(listing.contract_id, listing)
    return tuple(sorted(seen.values(), key=lambda l: l.contract_id))


def _iter_candidate_files(root: pathlib.Path) -> Iterable[pathlib.Path]:
    for ext in (".md", ".yaml", ".yml"):
        yield from sorted(root.rglob(f"*{ext}"))


def _parse_listing(path: pathlib.Path) -> ContractListing | None:
    try:
        text = path.read_text()
    except OSError:
        return None
    front_matter = _extract_front_matter(text)
    if front_matter is None:
        return None
    try:
        data = yaml.safe_load(front_matter) or {}
    except yaml.YAMLError:
        return None
    if not isinstance(data, dict):
        return None
    contract_id = data.get("contract_id")
    title = data.get("title")
    if not contract_id or not title:
        return None
    status = str(data.get("status", "") or "")
    return ContractListing(
        contract_id=str(contract_id),
        title=str(title),
        path=str(path.resolve()),
        status=status,
    )


def _extract_front_matter(text: str) -> str | None:
    """Return YAML front-matter content (between the first two ``---`` lines).

    For ``.yaml`` files lacking front-matter delimiters, treat the whole file
    as front-matter (the file IS YAML).
    """
    lines = text.splitlines()
    if not lines:
        return None
    if lines[0].strip() != "---":
        # Possibly a pure YAML file — return the whole text.
        if "contract_id" in text:
            return text
        return None
    # Walk to the second ``---``.
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            return "\n".join(lines[1:idx])
    return None


__all__ = ["ContractListing", "list_adc_contracts"]
