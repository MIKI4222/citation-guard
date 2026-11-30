import json
import os
import re
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen

import pytest


SOURCE = str(Path(__file__).resolve().parents[1] / "contracts/citation_guard.py")
DOI = "10.1234/sample(paper)-1"
PMID = "12345"
CROSSREF = "https://api.crossref.org/works/"
PUBMED = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?db=pubmed&retmode=json&id="
TIME = 1796025600


@pytest.fixture
def guard(direct_deploy, direct_vm):
    direct_vm.warp("2026-11-30T08:00:00+00:00")
    return direct_deploy(SOURCE, sdk_version="v0.2.16")


def mock(vm, url, data, status=200):
    body = data if isinstance(data, str) else json.dumps(data)
    vm.mock_web("^" + re.escape(url) + "$", {"method": "GET", "status": status, "body": body})


def sources(vm, notices=(), types=("Journal Article",), doi=DOI, status=200):
    vm.clear_mocks()
    mock(vm, CROSSREF + quote(DOI, safe=""), {
        "message": {"DOI": DOI.upper(), "updated-by": [{"type": item} for item in notices]},
    })
    mock(vm, PUBMED + PMID, {"result": {"uids": [PMID], PMID: {
        "uid": PMID, "articleids": [{"idtype": "doi", "value": doi}], "pubtype": list(types),
    }}}, status)


def test_gate_binds_freshness_and_sequence(guard, direct_vm):
    assert guard.citation_gate(DOI, PMID, 0, 0, False) == "unobserved"
    sources(direct_vm)
    assert guard.observe("  " + DOI.upper(), PMID, 0) == 1
    assert guard.get_checkpoint(DOI, PMID)["checked_at"] == str(TIME)
    assert guard.citation_gate(DOI, PMID, 1, TIME, False) == "no_tracked_notice"
    assert guard.citation_gate(DOI, PMID, 1, TIME + 1, False) == "stale"
    assert guard.observe(DOI, PMID, 1) == 2
    assert guard.citation_gate(DOI, PMID, 1, TIME, False) == "checkpoint_changed"


def test_corrections_allow_policy_choice_and_hold_survives_index_drift(guard, direct_vm):
    sources(direct_vm, ("erratum",))
    guard.observe(DOI, PMID, 0)
    assert guard.citation_gate(DOI, PMID, 1, 0, False) == "review_correction"
    assert guard.citation_gate(DOI, PMID, 1, 0, True) == "corrections_allowed"

    sources(direct_vm, ("Expression of concern",))
    direct_vm.warp("2026-11-30T08:00:20+00:00")
    guard.observe(DOI, PMID, 1)
    sources(direct_vm)
    guard.observe(DOI, PMID, 2)
    result = guard.get_checkpoint(DOI, PMID)
    assert result["crossref_current"] == "0"
    assert result["crossref_seen"] == "3"
    assert result["first_notice_at"] == str(TIME)
    assert guard.citation_gate(DOI, PMID, 1, TIME + 999, True) == "review_required"


def test_single_index_retraction_remains_blocked_after_reinstatement(guard, direct_vm):
    sources(direct_vm, types=("Retraction Notice",))
    guard.observe(DOI, PMID, 0)
    assert guard.get_checkpoint(DOI, PMID)["pubmed_current"] == "0"
    sources(direct_vm, types=("Retracted Publication",))
    guard.observe(DOI, PMID, 1)
    sources(direct_vm, ("reinstatement",))
    guard.observe(DOI, PMID, 2)
    assert guard.get_checkpoint(DOI, PMID)["pubmed_seen"] == "4"
    assert guard.citation_gate(DOI, PMID, 3, 0, True) == "blocked_retraction"


def test_unrecognized_crossref_update_requires_review(guard, direct_vm):
    sources(direct_vm, ("future-update",))
    guard.observe(DOI, PMID, 0)
    assert guard.get_checkpoint(DOI, PMID)["crossref_seen"] == "16"
    assert guard.citation_gate(DOI, PMID, 1, 0, True) == "review_required"


def test_failed_lookup_does_not_refresh_or_create_state(guard, direct_vm):
    sources(direct_vm, doi="10.1760/unmatched")
    with direct_vm.expect_revert("DOI does not match PMID"):
        guard.observe(DOI, PMID, 0)
    assert guard.get_checkpoint(DOI, PMID)["sequence"] == "0"
    sources(direct_vm)
    guard.observe(DOI, PMID, 0)
    sources(direct_vm, status=429)
    direct_vm.warp("2026-11-30T08:00:05+00:00")
    with direct_vm.expect_revert("response unavailable"):
        guard.observe(DOI, PMID, 1)
    assert guard.get_checkpoint(DOI, PMID)["checked_at"] == str(TIME)


def test_stale_and_backdated_writes_fail_before_web_access(guard, direct_vm):
    sources(direct_vm)
    guard.observe(DOI, PMID, 0)
    direct_vm.clear_mocks()
    with direct_vm.expect_revert("sequence mismatch"):
        guard.observe(DOI, PMID, 0)
    direct_vm.warp("2026-11-30T07:59:59+00:00")
    with direct_vm.expect_revert("predates"):
        guard.observe(DOI, PMID, 1)


@pytest.mark.parametrize("doi,pmid", [("https://doi.org/" + DOI, PMID), (DOI + "?x=1", PMID), (DOI, "007")])
def test_rejects_invalid_identifiers(guard, direct_vm, doi, pmid):
    with direct_vm.expect_revert():
        guard.observe(doi, pmid, 0)


def test_consensus_canonicalizes_types_but_preserves_source_provenance(guard, direct_vm):
    sources(direct_vm, ("CORRECTION", "Expression-of-concern"))
    guard.observe(DOI, PMID, 0)
    sources(direct_vm, ("expression_of_concern", "erratum", "erratum"))
    assert direct_vm.run_validator() is True
    assert direct_vm.run_validator(leader_result=[3, False]) is False
    sources(direct_vm, ("retraction",))
    guard.observe(DOI, PMID, 1)
    sources(direct_vm, types=("Retracted Publication",))
    assert direct_vm.run_validator() is False


@pytest.mark.skipif(os.environ.get("GENLAYER_LIVE_EXAMPLES") != "1", reason="enable live examples to query both APIs")
@pytest.mark.parametrize("doi,pmid,crossref,pubmed,decision", [
    ("10.1038/s41586-019-1666-5", "31645734", "0", "0", "no_tracked_notice"),
    ("10.1016/s0140-6736(97)11096-0", "9500320", "5", "4", "blocked_retraction"),
])
def test_public_endpoints(guard, direct_vm, doi, pmid, crossref, pubmed, decision):
    def get_bodies():
        direct_vm.clear_mocks()
        for url in (CROSSREF + quote(doi, safe=""), PUBMED + pmid):
            request = Request(url, headers={"User-Agent": "CitationGuard Verification", "Accept": "application/json"})
            with urlopen(request, timeout=15) as response:
                mock(direct_vm, url, response.read().decode("utf-8"), response.status)

    get_bodies()
    assert guard.observe(doi, pmid, 0) == 1
    assert guard.get_checkpoint(doi, pmid)["crossref_current"] == crossref
    assert guard.get_checkpoint(doi, pmid)["pubmed_current"] == pubmed
    assert guard.citation_gate(doi, pmid, 1, TIME, False) == decision
    get_bodies()
    assert direct_vm.run_validator() is True
