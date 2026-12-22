# Team A assessment guide

Rahul and Deepti own the pgvector implementation on local PostgreSQL in Docker. Team B owns Pinecone or, if account setup blocks them, Qdrant. Both teams are assessed against the same output format.

## Goal

Given a vector dataset and access log, ingest the provided format, compute explainable checks across data quality, governance and usage behavior, and emit `findings.jsonl`, `scorecard.json` and a short report. The tool accepts paths to new files at the walkthrough. A SQL editor or graphical dashboard can display results but is not a required deliverable.

## Team A work split

| Rahul | Deepti | Both |
| --- | --- | --- |
| Define the input contract and loader. Implement and validate data quality and governance checks. | Define the log contract. Implement actor and collection baselines, deviation scores, and ranked actor risk. | Agree on metric definitions, output schema and shared fixtures. Review each other's code, run the surprise-file workflow, write the report and roadmap, and prepare to explain or change any part. |

This is a proposed ownership split for coordination. Both members must understand the full system for the walkthrough.

## Suggested implementation order

1. Inspect the supplied file formats. Document required fields and how absent fields affect each metric. No dataset or query log was attached with the assessment text, so this contract remains open.
2. Build a command that accepts dataset and log paths, creates or refreshes the local pgvector data, and produces the required output files.
3. Implement a small set of metrics with one clear finding policy each. Record numerator and denominator for rates.
4. Generate known-answer fixtures covering normal behavior, each anomaly, and ambiguous cases. Report detections, missed cases and false alarms.
5. Write the metric catalog, two-page roadmap, one-page decision log, README and AI-use note. Record individual time spent.

## Recommended initial checks

These are proposals to refine after seeing the input schema. Thresholds require a stated baseline or policy and should not be tuned to the supplied log.

| Priority | Area | Check | Definition | Output entity | Cost at scale |
| --- | --- | --- | --- | --- | --- |
| 1 | Data quality | Invalid or missing embedding | Count input records with a missing vector or wrong dimension, plus stored zero-norm vectors when cosine search is used. Report rejected input rows separately from stored-row defects. | Record finding, collection rate | Linear scan. Stream or batch at 50 million. |
| 2 | Data quality | Duplicate content | Normalize text according to a documented rule and group equal hashes. Report duplicate records beyond the first in each group divided by records with text. | Record or collection | Linear hashing and grouped counting. |
| 3 | Governance | Sensitive content | Match a documented set of patterns or tags and report flagged records divided by records scanned. Use masked evidence and avoid storing raw sensitive values in output. | Record or collection | Linear scan. Confidence depends on detector. |
| 4 | Governance | Stale source | Compare source update or deletion timestamps with ingestion timestamps. Report stale or deleted-at-source records divided by records with sufficient lineage. | Record or collection | Linear scan and source metadata. Unknown if lineage is absent. |
| 5 | Usage behavior | Actor deviation | Compare each actor's activity window with its own baseline and peers across volume, active hours, collections, operation mix and returned records. Rank actors by a documented combination of deviations. | Actor | Linear in log events, plus grouped aggregates. |
| 6 | Usage behavior | Collection deviation | Compare query volume and actor mix for each collection with its prior windows. Flag previously unused collections or sudden shifts with evidence. | Collection | Linear in log events, plus grouped aggregates. |

Near-duplicate vectors are a candidate for the catalog. Exact all-pairs comparison has quadratic cost, so sampling or approximate neighbor search and validation would be needed at scale. Operational latency and index size are lower priority because the assessment makes operational health optional.

## Behavioral analysis contract

Treat a database role or service account as the observed actor. If the application supplies a trustworthy end-user identifier, retain it as a separate field and analyze both levels. Record missing end-user attribution explicitly.

Build per-actor and per-collection baselines from earlier time windows. For each actor, include event count, active hours, collections touched, operation proportions and records returned. Compare the current window to its history and to a relevant peer group. Use robust statistics or smoothed counts so sparse actors do not receive inflated scores. Every finding must name its driving factors, raw observed counts and baseline values. A new actor with no history can be evaluated against peers with lower confidence.

The log supplied for the walkthrough is the primary behavioral input. PostgreSQL's `pg_stat_statements` aggregates normalized statement statistics. It does not supply a per-request actor and record access trail. Server logs can include database user, application name and session identifiers if configured, while application instrumentation is needed for reliable end-user identity and returned record IDs. [PostgreSQL statement statistics](https://www.postgresql.org/docs/current/pgstatstatements.html) · [PostgreSQL logging](https://www.postgresql.org/docs/current/runtime-config-logging.html)

## Output contract

- `findings.jsonl` contains one JSON object per finding with the exact fields in the assessment: `finding_id`, `area`, `check`, `entity_type`, `entity_id`, `observed_value`, `expected_value`, `severity`, `confidence`, `evidence`, `explanation`.
- `scorecard.json` contains one summary per collection. Each metric contains a value, unit and count, plus a ranked actor risk list.
- The report is generated from those two files so the narrative and machine-readable numbers agree.

Every implemented metric's catalog entry must also state its user, formula, unit, entity, time window, baseline, threshold, severity, cost at 50,000 and 50 million vectors, and whether it is database-native or computed by Team A.

## Walkthrough

Use the new data paths without changing code, produce the three outputs, open one finding from each required area, explain the actor ranking, and show known-answer test results. Either team member may be asked to explain or modify any part.
