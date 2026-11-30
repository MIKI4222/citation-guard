# Citation Guard

A standalone GenLayer Intelligent Contract that gives research registries, evidence-based bounty systems, and other contracts a conservative way to check whether a scholarly citation needs review. It binds a DOI to its PubMed ID, reads post-publication notices from public indexes, and remembers tracked alerts even if an upstream record later changes or drops a flag.

An application can use the read-only `citation_gate` before accepting a reference as evidence. It provides the checkpoint sequence it reviewed and the oldest timestamp it accepts. A missing or stale observation cannot pass the check. A previously observed retraction remains blocked, including after a reinstatement. A consumer that needs to override a historical alert can record that decision in its own workflow.

## Evidence and consensus

1. `observe(doi, pmid, expected_sequence)` normalizes a bare DOI and validates the PMID. An existing pair must have the expected checkpoint sequence. Use `0` for a pair without a checkpoint.
2. The leader fetches Crossref's work record and the PubMed ESummary for that PMID. Crossref must return the exact DOI. PubMed must return the exact PMID with that DOI in the record's identifier list. A mismatched pair cannot create or refresh a checkpoint.
3. Each validator independently performs both reads through `gl.vm.run_nondet_unsafe`. Its vote checks the exact types and values of the two source-specific bitmasks. Reordered notices, duplicate notices, case and separator variations, titles and index timestamps do not change those masks. Swapping the source of an alert changes the proposed evidence even when the gate outcome would be identical.
4. After consensus, every successful observation increments the sequence and replaces the current source masks. Per-source `seen` masks accumulate via bitwise OR. `first_notice_at` records the transaction time of the first accepted alert. A failed source lookup, invalid payload or failed consensus leaves the timestamp and evidence untouched.

| Bit | Meaning |
| --- | --- |
| `1` | Crossref correction, erratum, corrigendum, or addendum |
| `2` | Crossref expression of concern |
| `4` | Crossref retraction, partial retraction, withdrawal, or removal, or PubMed `Retracted Publication` |
| `8` | Crossref reinstatement |
| `16` | Unknown Crossref update type that warrants review |

Crossref flags come from the original work's `updated-by` array. PubMed ESummary contributes one signal, the publication type `Retracted Publication`. A record whose type is `Retraction Notice` is a notice and does not by itself mark that notice's own DOI as retracted. The two indexes can share upstream information, and coverage can be delayed or incomplete. `no_tracked_notice` describes the observed fields. Consumers still assess evidence quality separately. [Crossref version control](https://www.crossref.org/documentation/crossmark/version-control-corrections-and-retractions/) · [Crossref Retraction Watch](https://www.crossref.org/documentation/retrieve-metadata/retraction-watch/) · [NLM PubMed policy](https://www.nlm.nih.gov/bsd/policy/errata.html)

## Interface

| Method | Purpose |
| --- | --- |
| `observe(doi, pmid, expected_sequence)` | Run GenLayer consensus and return the new `u64` sequence. Anyone can refresh a pair. |
| `get_checkpoint(doi, pmid)` | Return normalized identity, sequence, current and accumulated masks, and transaction timestamps. Numeric fields are decimal strings in this view. Missing records return sequence `0`. |
| `citation_gate(doi, pmid, expected_sequence, min_checked_at, allow_corrections)` | Return an application decision for a cited pair. Sequence and minimum Unix timestamp are `u64`. |

The gate checks outcomes in this order. A historical alert takes precedence over freshness, so it remains visible during an upstream outage.

| Result | Meaning |
| --- | --- |
| `unobserved` | No checkpoint exists. |
| `blocked_retraction` | At least one source has reported a tracked retraction signal. |
| `review_required` | A concern, reinstatement or unclassified update has been observed. |
| `checkpoint_changed` | The caller's sequence differs from the latest checkpoint. |
| `stale` | The last successful combined check predates the required threshold. |
| `review_correction` | Only correction signals exist, and this caller requires review. |
| `corrections_allowed` | Only correction signals exist, and this caller accepts them. |
| `no_tracked_notice` | The matching, fresh checkpoint has no accumulated tracked notice. |

The deployment has no constructor arguments, administrator, or automatic polling. DOI support is limited to a documented ASCII subset in the source. PubMed-indexed citations with exactly one matching normalized DOI are the intended inputs. `checked_at` is the transaction timestamp, and index response freshness can vary independently.

## Reproduce in Studio

Load `contracts/citation_guard.py` in GenLayer Studio, deploy without arguments, and use **Full Consensus**. Run the following observations with `expected_sequence=0` on a fresh deployment. After each transaction finalizes, read `get_checkpoint` and call `citation_gate` with sequence `1`, `min_checked_at=0`, and `allow_corrections=false`.

| DOI | PMID | Crossref / PubMed masks | Expected decision |
| --- | --- | --- | --- |
| `10.1038/s41586-019-1666-5` | `31645734` | `0 / 0` | `no_tracked_notice` |
| `10.1016/s0140-6736(97)11096-0` | `9500320` | `5 / 4` | `blocked_retraction` |

The API examples were checked on 2026-11-30. Open the index records to inspect the underlying notices. [PubMed 31645734](https://pubmed.ncbi.nlm.nih.gov/31645734/) · [PubMed 9500320](https://pubmed.ncbi.nlm.nih.gov/9500320/) · [Crossref positive example](https://api.crossref.org/works/10.1016%2Fs0140-6736%2897%2911096-0)

## Tests

Run with Python 3.12 or later from this directory.

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q
genvm-lint check contracts/citation_guard.py
```

Set `GENLAYER_LIVE_EXAMPLES=1` before running pytest to fetch both examples. The suite feeds separate public API responses into the leader and validator in GenLayer Direct Mode. Other cases use local fixtures and cover identity mismatch, historical holds, reinstatement, equivalent and nonequivalent evidence, unsupported update types, stale checkpoints and source failures. The SDK bundle may download on first use. [GenLayer testing documentation](https://docs.genlayer.com/developers/intelligent-contracts/testing)
