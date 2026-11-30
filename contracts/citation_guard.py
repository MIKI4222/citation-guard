# { "Depends": "py-genlayer:1jb45aa8ynh2a9c9xn3b7qqh8sm5q93hwfp7jqmwsfhh8jpz09h6" }

"""A two-index scholarly notice checkpoint with sticky historical alerts."""

import datetime
import json
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from genlayer import TreeMap, allow_storage, gl, u64


CROSSREF = "https://api.crossref.org/works/"
PUBMED = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?db=pubmed&retmode=json&id="
MAX_RESPONSE_BYTES = 512 * 1024
MAX_U64 = (1 << 64) - 1

CORRECTION = 1
CONCERN = 2
RETRACTION = 4
REINSTATEMENT = 8
OTHER_UPDATE = 16

CROSSREF_FLAGS = {
    "addendum": CORRECTION,
    "correction": CORRECTION,
    "corrigendum": CORRECTION,
    "erratum": CORRECTION,
    "expression_of_concern": CONCERN,
    "retraction": RETRACTION,
    "partial_retraction": RETRACTION,
    "withdrawal": RETRACTION,
    "removal": RETRACTION,
    "reinstatement": REINSTATEMENT,
}


@allow_storage
@dataclass
class Checkpoint:
    sequence: u64
    checked_at: u64
    first_notice_at: u64
    crossref_current: u64
    pubmed_current: u64
    crossref_seen: u64
    pubmed_seen: u64


def _identity(doi: str, pmid: str) -> tuple[str, str]:
    doi = doi.strip().lower()
    pmid = pmid.strip()
    if not re.fullmatch(r"10\.[0-9]{4,9}/[a-z0-9._;()/:+-]{1,180}", doi):
        raise gl.vm.UserError("Expected a bare DOI in the supported ASCII subset")
    if not re.fullmatch(r"[1-9][0-9]{0,11}", pmid):
        raise gl.vm.UserError("Expected a decimal PubMed ID")
    return doi, pmid


def _key(doi: str, pmid: str) -> str:
    return f"{pmid}:{doi}"


def _fetch_json(url: str, source: str) -> dict[str, Any]:
    response = gl.nondet.web.get(url, headers={"Accept": "application/json"})
    body = response.body
    if response.status != 200 or body is None or len(body) > MAX_RESPONSE_BYTES:
        raise gl.vm.UserError(f"{source}: response unavailable")
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        raise gl.vm.UserError(f"{source}: invalid JSON") from None
    if not isinstance(data, dict):
        raise gl.vm.UserError(f"{source}: expected an object")
    return data


def _crossref_flags(doi: str) -> int:
    document = _fetch_json(CROSSREF + quote(doi, safe=""), "Crossref")
    item = document.get("message")
    if not isinstance(item, dict) or not isinstance(item.get("DOI"), str) or item["DOI"].lower() != doi:
        raise gl.vm.UserError("Crossref: DOI mismatch")
    notices = item.get("updated-by", [])
    if not isinstance(notices, list):
        raise gl.vm.UserError("Crossref: invalid update list")
    flags = 0
    for notice in notices:
        kind = notice.get("type") if isinstance(notice, dict) else None
        if not isinstance(kind, str) or not kind.strip():
            raise gl.vm.UserError("Crossref: invalid notice type")
        normalized = re.sub(r"[\s_-]+", "_", kind.strip().lower())
        flags |= CROSSREF_FLAGS.get(normalized, OTHER_UPDATE)
    return flags


def _pubmed_flags(doi: str, pmid: str) -> int:
    document = _fetch_json(PUBMED + pmid, "PubMed")
    result = document.get("result")
    if not isinstance(result, dict) or result.get("uids") != [pmid]:
        raise gl.vm.UserError("PubMed: unexpected result set")
    item = result.get(pmid)
    if not isinstance(item, dict) or item.get("uid") != pmid:
        raise gl.vm.UserError("PubMed: PMID mismatch")
    ids = item.get("articleids")
    if not isinstance(ids, list) or any(not isinstance(entry, dict) for entry in ids):
        raise gl.vm.UserError("PubMed: invalid identifier list")
    identifiers = [entry.get("value") for entry in ids if entry.get("idtype") == "doi"]
    if not identifiers or any(not isinstance(value, str) or value.lower() != doi for value in identifiers):
        raise gl.vm.UserError("PubMed: DOI does not match PMID")
    types = item.get("pubtype")
    if not isinstance(types, list) or not types or any(not isinstance(value, str) or not value for value in types):
        raise gl.vm.UserError("PubMed: invalid publication types")
    return RETRACTION if any(value.strip().lower() == "retracted publication" for value in types) else 0


class CitationGuard(gl.Contract):
    records: TreeMap[str, Checkpoint]

    def __init__(self):
        pass

    @gl.public.write
    def observe(self, doi: str, pmid: str, expected_sequence: u64) -> u64:
        doi, pmid = _identity(doi, pmid)
        key = _key(doi, pmid)
        current = self.records.get(key)
        sequence = int(current.sequence) if current is not None else 0
        if sequence != expected_sequence or sequence == MAX_U64:
            raise gl.vm.UserError("Observation sequence mismatch or exhausted")
        checked_at = u64(int(datetime.datetime.now(datetime.timezone.utc).timestamp()))
        if current is not None and checked_at < current.checked_at:
            raise gl.vm.UserError("Observation predates the current checkpoint")

        def collect() -> tuple[int, int]:
            return _crossref_flags(doi), _pubmed_flags(doi, pmid)

        def validate(proposal: gl.vm.Result) -> bool:
            try:
                local = collect()
            except gl.vm.UserError as error:
                return isinstance(proposal, gl.vm.UserError) and proposal.message == error.message
            if not isinstance(proposal, gl.vm.Return):
                return False
            values = proposal.calldata
            return (
                isinstance(values, (list, tuple))
                and len(values) == 2
                and all(type(value) is int for value in values)
                and tuple(values) == local
            )

        crossref, pubmed = gl.vm.run_nondet_unsafe(collect, validate)
        old_crossref = int(current.crossref_seen) if current is not None else 0
        old_pubmed = int(current.pubmed_seen) if current is not None else 0
        first_notice_at = current.first_notice_at if current is not None else u64(0)
        if (crossref or pubmed) and not (old_crossref or old_pubmed):
            first_notice_at = checked_at
        next_sequence = u64(sequence + 1)
        self.records[key] = Checkpoint(
            next_sequence, checked_at, first_notice_at, u64(crossref), u64(pubmed),
            u64(old_crossref | crossref), u64(old_pubmed | pubmed),
        )
        return next_sequence

    @gl.public.view
    def get_checkpoint(self, doi: str, pmid: str) -> dict[str, str]:
        doi, pmid = _identity(doi, pmid)
        current = self.records.get(_key(doi, pmid))
        if current is None:
            return {"doi": doi, "pmid": pmid, "sequence": "0"}
        return {
            "doi": doi, "pmid": pmid,
            "sequence": str(current.sequence),
            "checked_at": str(current.checked_at),
            "first_notice_at": str(current.first_notice_at),
            "crossref_current": str(current.crossref_current),
            "pubmed_current": str(current.pubmed_current),
            "crossref_seen": str(current.crossref_seen),
            "pubmed_seen": str(current.pubmed_seen),
        }

    @gl.public.view
    def citation_gate(
        self, doi: str, pmid: str, expected_sequence: u64, min_checked_at: u64, allow_corrections: bool
    ) -> str:
        doi, pmid = _identity(doi, pmid)
        current = self.records.get(_key(doi, pmid))
        if current is None:
            return "unobserved"
        seen = int(current.crossref_seen) | int(current.pubmed_seen)
        if seen & RETRACTION:
            return "blocked_retraction"
        if seen & (CONCERN | REINSTATEMENT | OTHER_UPDATE):
            return "review_required"
        if expected_sequence != current.sequence:
            return "checkpoint_changed"
        if current.checked_at < min_checked_at:
            return "stale"
        if seen & CORRECTION:
            return "corrections_allowed" if allow_corrections else "review_correction"
        return "no_tracked_notice"
