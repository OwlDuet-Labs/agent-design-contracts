"""Tests for the contract discovery utility.

Validates Parity for:
- adc-harness-dispatcher-tool-02 (list_adc_contracts)
"""
from __future__ import annotations

import pathlib

import pytest

from src.adc_harness.dispatcher.discovery import ContractListing, list_adc_contracts


def _write_contract(
    root: pathlib.Path,
    name: str,
    contract_id: str,
    title: str,
    status: str = "proposed",
    body: str = "## Body\nSome content.",
) -> pathlib.Path:
    """Write a contract markdown file with YAML front-matter."""
    target = root / name
    target.parent.mkdir(parents=True, exist_ok=True)
    front_matter = (
        f"---\n"
        f"contract_id: \"{contract_id}\"\n"
        f"title: \"{title}\"\n"
        f"status: \"{status}\"\n"
        f"version: 1.0\n"
        f"---\n"
    )
    target.write_text(front_matter + body)
    return target


# adc-harness-dispatcher-tool-02
def test_list_returns_all_contracts_under_root(tmp_path) -> None:
    """All contracts at every depth are returned."""
    _write_contract(tmp_path, "a.md", "adc-foo-001", "Foo")
    _write_contract(tmp_path, "sub/b.md", "adc-bar-002", "Bar")
    _write_contract(tmp_path / "sub" / "deep", "c.md", "adc-baz-003", "Baz")
    listings = list_adc_contracts(str(tmp_path))
    ids = sorted(listing.contract_id for listing in listings)
    assert ids == ["adc-bar-002", "adc-baz-003", "adc-foo-001"]


def test_list_skips_files_missing_required_frontmatter(tmp_path) -> None:
    """Files missing ``contract_id`` or ``title`` are skipped silently."""
    # Missing contract_id
    (tmp_path / "incomplete.md").write_text(
        "---\ntitle: \"Incomplete\"\n---\n"
    )
    # Missing title
    (tmp_path / "incomplete2.md").write_text(
        "---\ncontract_id: \"adc-x-001\"\n---\n"
    )
    # Valid contract
    _write_contract(tmp_path, "ok.md", "adc-ok-001", "OK")
    listings = list_adc_contracts(str(tmp_path))
    assert [listing.contract_id for listing in listings] == ["adc-ok-001"]


def test_list_handles_empty_root_without_error(tmp_path) -> None:
    """An empty root yields the empty tuple (legitimate "no contracts")."""
    listings = list_adc_contracts(str(tmp_path))
    assert listings == ()


def test_list_handles_nonexistent_root(tmp_path) -> None:
    """A root that does not exist yields the empty tuple, not an exception."""
    nonexistent = tmp_path / "does_not_exist"
    listings = list_adc_contracts(str(nonexistent))
    assert listings == ()


def test_list_results_sorted_by_contract_id(tmp_path) -> None:
    """Output is alphabetically sorted by ``contract_id``."""
    _write_contract(tmp_path, "z.md", "adc-zoo-001", "Zoo")
    _write_contract(tmp_path, "a.md", "adc-apple-001", "Apple")
    _write_contract(tmp_path, "m.md", "adc-mango-001", "Mango")
    listings = list_adc_contracts(str(tmp_path))
    ids = [listing.contract_id for listing in listings]
    assert ids == sorted(ids)
    assert ids == ["adc-apple-001", "adc-mango-001", "adc-zoo-001"]


def test_list_recognizes_status_field(tmp_path) -> None:
    """The ``status`` field is propagated, including ``deferred``."""
    _write_contract(tmp_path, "a.md", "adc-foo-001", "Foo", status="proposed")
    _write_contract(tmp_path, "b.md", "adc-bar-002", "Bar", status="deferred")
    _write_contract(tmp_path, "c.md", "adc-baz-003", "Baz", status="active")
    listings = list_adc_contracts(str(tmp_path))
    by_id = {listing.contract_id: listing for listing in listings}
    assert by_id["adc-foo-001"].status == "proposed"
    assert by_id["adc-bar-002"].status == "deferred"
    assert by_id["adc-baz-003"].status == "active"


def test_list_handles_yaml_files(tmp_path) -> None:
    """Bare ``.yaml`` files are also walked (e.g., harness contract YAMLs)."""
    (tmp_path / "x.yaml").write_text(
        "contract_id: adc-yaml-001\n"
        "title: YAML Contract\n"
        "status: proposed\n"
    )
    listings = list_adc_contracts(str(tmp_path))
    assert any(listing.contract_id == "adc-yaml-001" for listing in listings)


def test_list_skips_unreadable_yaml(tmp_path) -> None:
    """Malformed YAML front-matter is skipped silently."""
    (tmp_path / "broken.md").write_text(
        "---\nthis is: : bad: yaml :: ::\n---\n"
    )
    _write_contract(tmp_path, "good.md", "adc-good-001", "Good")
    listings = list_adc_contracts(str(tmp_path))
    assert [listing.contract_id for listing in listings] == ["adc-good-001"]


def test_list_returns_absolute_paths(tmp_path) -> None:
    """``ContractListing.path`` is the absolute resolved path of the file."""
    target = _write_contract(tmp_path, "a.md", "adc-foo-001", "Foo")
    listings = list_adc_contracts(str(tmp_path))
    assert pathlib.Path(listings[0].path).is_absolute()
    assert pathlib.Path(listings[0].path).resolve() == target.resolve()


def test_listing_is_frozen_dataclass() -> None:
    """``ContractListing`` is frozen + slotted."""
    listing = ContractListing(
        contract_id="adc-x-001", title="X", path="/tmp/x.md", status="proposed"
    )
    with pytest.raises((AttributeError, TypeError)):
        listing.title = "Y"  # type: ignore[misc]


def test_list_walks_real_repo_contracts() -> None:
    """The actual repo's ``contracts/`` directory has every Phase 7.6 contract.

    This exercises the integration path with the on-disk fixtures the rest
    of the test suite uses, including the ``deferred`` ULL contract.
    """
    listings = list_adc_contracts("contracts/")
    ids = {listing.contract_id for listing in listings}
    expected = {
        "adc-harness-core-001",
        "adc-harness-runtime-002",
        "adc-library-loader-003",
        "adc-harness-manager-004",
        "adc-harness-dispatcher-005",
        "adc-harness-block-index-006",
    }
    assert expected.issubset(ids), f"missing contracts: {expected - ids}"
    # The deferred ULL contract must surface with status 'deferred'.
    by_id = {listing.contract_id: listing for listing in listings}
    assert by_id["adc-library-loader-003"].status == "deferred"
