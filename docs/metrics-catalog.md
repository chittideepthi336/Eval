# Team A metrics catalog — draft

This is an earlier six-check draft. The [master brief](../pgvector-analytics-master-brief.md) now proposes eight checks, including near-duplicate vectors, missing content, sensitive exposure and unused records. Reconcile the entries and their dependencies before submitting this catalog.

The assigned data schema is unavailable. These definitions are proposals to refine after inspecting the files. A field absent from the input makes its dependent metric **unavailable**, with its coverage reported. Rates always include numerator and denominator.

## P1 · Unusable embedding rate

- **Area and reader:** Data quality; ML engineer.
- **Question:** How many input records cannot support the intended similarity search?
- **Method:** Count input records with missing or malformed vectors, or dimensions different from the declared collection dimension. Count stored zero-norm vectors if cosine distance is used. Keep ingestion failures separate from stored defects. Divide each count by input rows or stored rows as applicable.
- **Unit and entity:** Count and percent of records, summarized per collection. Findings identify records.
- **Window and baseline:** Latest input batch. Expected defect rate is zero, based on the declared schema and search requirement.
- **Finding threshold:** Any affected record. High for a rejected input record or zero-norm vector required for cosine search; medium for an optional embedding field.
- **Cost:** One pass over vector elements, proportional to records times dimensions. Stream at 50 million vectors and aggregate per collection.
- **Source:** Input validation and pgvector queries, computed by Team A. pgvector does not index zero vectors for cosine distance and requires finite elements in stored `vector` values. [pgvector documentation](https://github.com/pgvector/pgvector)

## P2 · Exact duplicate content rate

- **Area and reader:** Data quality; ML engineer or data owner.
- **Question:** Is repeated content crowding a collection?
- **Method:** Trim and collapse whitespace, normalize case, hash the resulting text, and group within a collection. For each group of size `n`, count `n - 1` duplicates. Rate equals duplicate count divided by records with non-empty text. Record the normalization rule and sample record IDs.
- **Unit and entity:** Count and percent of records per collection; record-level evidence.
- **Window and baseline:** Current collection snapshot. Zero is the provisional baseline unless the source permits intentional copies.
- **Finding threshold:** At least two records in a group. Severity becomes high when duplicates exceed 5% of text-bearing records; this policy must be validated with source semantics.
- **Cost:** Linear text scanning and hashing plus group storage for 50,000 records. At 50 million, use streaming hashes and a database grouping pass or external aggregation.
- **Source:** Computed by Team A from content fields. This does not detect paraphrases or vector near-duplicates.

## P3 · Sensitive content exposure rate

- **Area and reader:** Governance; security or compliance owner.
- **Question:** Which stored records may contain sensitive data?
- **Method:** Run documented detectors over stored text and relevant metadata. Count unique matching records divided by records with inspectable content. Return rule names and record IDs, with matching values masked. Start with high-precision rules or supplied sensitivity tags.
- **Unit and entity:** Count and percent of inspected records per collection; record-level findings.
- **Window and baseline:** Current snapshot. Expected value follows the collection's data policy; if unknown, mark as policy review rather than claiming a violation.
- **Finding threshold:** One high-confidence match triggers review. Severity depends on data class and exposure context. Confidence reflects the detector, not certainty of a breach.
- **Cost:** Linear in text length at 50,000 or 50 million records. Stream and minimize retained raw content at scale.
- **Source:** Computed by Team A from content and metadata. Pattern matching can miss unstructured secrets and flag harmless examples.

## P4 · Source deletion or version mismatch rate

- **Area and reader:** Governance; data owner or compliance owner.
- **Question:** Does the vector store still contain content removed or changed at its source?
- **Method:** Join vector records to source status or compare indexed source version with the current source version. Count deleted-at-source or mismatched records divided by records with verifiable lineage. State the number with missing lineage separately.
- **Unit and entity:** Count and percent of verifiable records per collection; record findings.
- **Window and baseline:** Current snapshot versus current source state. Expected count is zero when the source requires synchronization.
- **Finding threshold:** Any verified deleted-at-source record is high. Version mismatch severity follows its age and source policy. Missing lineage is a coverage gap.
- **Cost:** Linear pass plus keyed source lookup. At 50 million, use indexed or batched joins and incremental checks.
- **Source:** Computed by Team A if the dataset includes source IDs, versions, status, or timestamps. No source metadata means this check is unavailable.

## P5 · Actor behavioral deviation

- **Area and reader:** Usage behavior; security analyst or database owner.
- **Question:** Which actors behave unusually relative to their own history and peers?
- **Method:** Aggregate events per actor per comparable window. Measure operation count, active hours, collections touched, operation mix, and total records returned. Compare each component with prior windows for the same actor and with peer actors. Report the factors that drive the ranking, observed values, reference values, and evidence event IDs.
- **Unit and entity:** Events per window, records per window, hours, collection count, operation proportions, and an explained risk rank per actor.
- **Window and baseline:** Use repeated daily windows when timestamps permit. Estimate normal ranges from earlier windows. Use peers with lower confidence for actors lacking history. Do not train a threshold on the same window being judged.
- **Finding threshold:** Flag actors whose combined deviation exceeds the upper tail of historical or peer scores. Require a minimum evidence count. Define medium and high cutoffs from baseline score quantiles after examining the log coverage.
- **Cost:** One pass through log events and grouped summaries. At large scale, aggregate incrementally by day, actor and collection.
- **Source:** Computed by Team A from the provided log. `pg_stat_statements` supplies aggregated statement statistics rather than individual user actions or returned record IDs. [PostgreSQL documentation](https://www.postgresql.org/docs/current/pgstatstatements.html)

## P6 · Collection access deviation

- **Area and reader:** Usage behavior; collection owner or security analyst.
- **Question:** Which collections show unusual access volume or new actor activity?
- **Method:** Aggregate events and distinct actors by collection and window. Compare with previous windows and explain each deviation with counts, actor IDs and event IDs. Report collections with no observed events as unused only when logging coverage is complete.
- **Unit and entity:** Events per window and actor count per collection.
- **Window and baseline:** Repeated daily windows or another interval supported by the log. Use the collection's earlier windows.
- **Finding threshold:** Flag above the upper tail of earlier windows with sufficient baseline support. Use lower confidence for new collections or incomplete logging.
- **Cost:** One log scan with grouped aggregation. At scale, keep incremental per-collection summaries.
- **Source:** Computed by Team A from the provided log.

## Considered for later

- **Near-duplicate embeddings:** Useful for finding redundant vectors, but a complete pairwise comparison grows quadratically. Requires a justified distance threshold and approximate candidate search at scale.
- **Mixed embedding models:** Important when trustworthy model IDs or versions exist. Dimensions alone cannot establish which model produced a vector.
- **Query latency and index size:** Useful operational context. The assessment makes operational health optional, so these follow the required checks. PostgreSQL supplies relation size functions and pgvector supports HNSW and IVFFlat indexes. [PostgreSQL size functions](https://www.postgresql.org/docs/current/functions-admin.html) · [pgvector indexing](https://github.com/pgvector/pgvector#hnsw)
- **Single opaque risk score:** Rejected unless every component and weight is reported with the actor ranking.
