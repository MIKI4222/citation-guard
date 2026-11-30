# Citation Guard

Citation Guard is a standalone GenLayer Intelligent Contract that helps research registries and evidence-based funding workflows flag citations that require review. It checks a DOI against the DOI recorded for the supplied PubMed ID. It reads structured Crossref updates and the PubMed retraction marker, then exposes a checkpoint and a deterministic citation gate for downstream contracts.

The leader and each validator independently read both public indexes. The validator compares two source-specific normalized bitmasks. This tolerates reordering, duplicate notices and formatting differences while rejecting changed alert types or attribution. Storage keeps current flags, per-source historical flags, a monotonically increasing checkpoint sequence and the time of the first alert. Removing a flag upstream cannot silently reopen a historical hold. Consumers can set the freshness requirement and decide whether correction-only records need human review.

The repository contains one deployable Python file, GenLayer Direct Mode tests and two public API examples. The examples demonstrate a matched DOI and PMID pair with no tracked notice, and a pair for which the contract returns `blocked_retraction`.
