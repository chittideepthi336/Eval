# Team A pgvector analytics: consolidated project report

**Team:** Rahul and Deepti · **Status:** implementation and synthetic evaluation complete; instructor data pending · **Updated:** 2026-12-22

## 1. Problem and objective

Vector stores contain document text, metadata and numerical embeddings, while application traffic can obscure who retrieved which records. Team A built a local PostgreSQL/pgvector assessment tool that reports data quality, governance risk, and usage behavior. The assignment requires explainable metrics and findings, an unfamiliar-file walkthrough, a portability roadmap, and evidence from planted test cases. Operational latency and index health were left outside the build. The original [assessment and decisions](../pgvector-analytics-master-brief.md) and [ranked metric catalog](metrics-catalog.md) give the detailed requirements and formulas.

## 2. System built

The project runs PostgreSQL 17 with pgvector 1.0.0 in Docker. A Python CLI accepts record and access-log paths in canonical JSONL, plus an explicit YAML field mapping for renamed columns. It validates input, records rejected lines without copying raw content into rejection reasons, and stores accepted rows in `collections`, `records`, and `access_events` with a load ID. The analyzer reads one load from PostgreSQL and writes the required `findings.jsonl` and `scorecard.json`. It renders a short `report.html` and an interactive `dashboard.html` from those JSON outputs. The HTML outputs are presentation layers; the JSON files remain the evidence of record. [Loader](../vdbanalytics/load.py) · [Analyzer](../vdbanalytics/analyze.py) · [HTML report](../vdbanalytics/report.py) · [Dashboard](../vdbanalytics/dashboard.py)

Each finding records its area, check, entity, observed and expected values, severity, confidence, evidence IDs, and a plain-language explanation. Collection metrics include value, unit, count, and denominator. Actor ranking exposes contributing factors instead of an unexplained score. PII values are omitted from report evidence. Input-dependent checks state why they are unavailable.

### pgvector behaviors checked before the generated load

Temporary-table experiments in the running pgvector 1.0.0 container confirmed two points from the [pgvector README](https://github.com/pgvector/pgvector/blob/v1.0.0/README.md): all **10** two-dimensional inserts into a `vector(3)` column failed (`expected 3 dimensions, not 2`), while all **10** zero vectors were stored but omitted from a forced HNSW cosine-index scan. The project therefore retains zero vectors for quality analysis and rejects vectors that disagree with a collection's declared dimension. Its shared storage column is plain `vector` so collections can declare different dimensions; validation happens in the loader. The base project tables had already been created before these experiments, but the temporary checks preceded the generated load and load-tracking changes.

## 3. Eight ranked metrics

| Rank | Area | Check | Main output and condition |
| ---: | --- | --- | --- |
| 1 | Data quality | Broken and missing vectors | Dimension rejections, null and zero vectors, and robust norm outliers. Wrong-dimension inputs remain separate from stored defects. |
| 2 | Data quality | Missing text and metadata | Null, empty, or whitespace-only fields as per-collection counts and rates. |
| 3 | Data quality | Exact and near duplicates | Redundant normalized text; same-collection vector pairs at cosine similarity ≥0.98. Exact pair scans have a 5,000-vector collection cap. |
| 4 | Governance | PII in stored text | Email, phone, Aadhaar-style numbers, PAN, and payment-card patterns with documented validators; IDs only in evidence. |
| 5 | Usage | Actor deviation | UTC actor-day features compared with earlier own history and supported peers; factors, reference values, and ranked actors shown. |
| 6 | Governance | Sensitive exposure | Logged `query`/`fetch` returns of PII-flagged record IDs, split by observed actor and known end user. |
| 7 | Governance | Age and source staleness | Record age against the configured 365-day policy; source staleness only with verifiable source status or version evidence. |
| 8 | Usage | Unused records and collections | Zero observed use only when the observation window, event completeness, and inventory eligibility are attested. |

All thresholds, severity bands, and feature weights are in [metrics.yaml](../metrics.yaml). The [catalog](metrics-catalog.md) specifies the reader, formula, unit, baseline, window, threshold, cost at 50,000 and 50 million vectors, source, and portability for every check. Mixed-model inference, embedding/text mismatch, index recall, drift, ML-based PII, and optional operational health were considered and cut for lack of reliable evidence or time.

## 4. Data and measured results

The reproducible generator uses artificial text, seeded vectors, access events, planted problems, decoys, and an answer key. The repository's development fixture uses seed 42, **5,000 base records**, **64 dimensions**, and **28 days**. It writes **5,100 record rows** after planted copies and **27,707 events**. The event count is the sum of **15,384 upserts, 11,280 queries, 1,000 fetches, and 43 deletes**; a regular batch indexer contributes 16,934 events. The generator's 32 self-checks passed. [Generator](../generate.py) · [Data provenance](../data/README.md)

| Seed-42 load and analysis | Result |
| --- | ---: |
| Accepted records | 5,090 |
| Rejected wrong-dimension inputs | 10 |
| Accepted access events | 27,707 |
| Collections | 4 |
| Findings | 182 |
| Data-quality / governance / usage findings | 24 / 52 / 106 |

These counts were checked against the generated files and PostgreSQL. The development run's [scorecard](../out/standard_seed42/scorecard.json), [findings](../out/standard_seed42/findings.jsonl), [short report](../out/standard_seed42/report.html), and [dashboard](../out/standard_seed42/dashboard.html) are synthetic outputs. The scorecard reports **40** redundant exact-text records, **160** records with a cosine-near neighbor (including exact copies), **10** stored zero vectors, **20** norm outliers, **40** missing-text records, **50** missing-metadata records, **240** PII-bearing records, and **60** aged records across the four collections. No log-coverage attestation was supplied for this run, so unused-data claims remain unavailable there.

## 5. Known-answer evaluation

Development on seed 42 exposed behavioral false alarms. Three policy revisions used earlier own history for service accounts, allowed a supported first-collection-access signal, and required at least 20 events for operation-share comparisons. Across those stages, planted actor-day detections rose from **5/7 to 7/7**, while labeled false alarms fell from **37 to 3**. Those are development figures, not a generalization claim.

The policy was then frozen and run once on **held-out seed 101**. That fixture also used 5,000 base records and 64 dimensions, with **5,090 accepted records**, **26,550 events**, and **10** dimension rejections. It produced **150 findings**. The [evaluation table](evaluation.md) records caught, missed, and false alarms by check. On this single held-out seed, exact and near duplicate pairs, zero vectors, dimension rejections, norm outliers, missing fields, PII, age, sensitive exposure, and eligible unused entities had **zero misses and zero false alarms** under their stated units. Actor deviation caught **7/7 planted actor-days**, missed none, and flagged **2 labeled negative days**: labeled precision **77.8%**, recall **100%**. Eight other actor-day flags were unlabeled and excluded from that precision calculation. The fixture did not provide verifiable source state, so source-staleness detection could not be evaluated. [Evaluation details](evaluation.md) · [Decision rationale](decision-log.md)

The Python unit suite passed **35 tests** at the latest local check. A clean local snapshot clone installed dependencies and completed the documented load/analyze flow against an already-running Docker instance. The [submission checklist](submission-checklist.md) records a later separate-instance rehearsal and alternate-schema test; consult its evidence before presenting that as a fresh-machine guarantee.

## 6. Run and outputs

With Python and Docker Desktop available, set `PGVECTOR_DB_PASSWORD` locally and keep it out of Git. From a fresh checkout, the [README's five commands](../README.md#five-commands-from-a-fresh-checkout) create a virtual environment, install dependencies, start Compose, load the paths, and analyze. The fifth command also writes both HTML views. The loader accepts new paths without code edits; use `--mapping` when the supplied field names differ. The instructor's unseen files must be inspected for semantic differences, optional fields, source lineage, and log coverage before using them for final assigned-data results.

## 7. Portability and decisions

The [two-page roadmap draft](roadmap.md) describes a common record/event adapter and how PostgreSQL/pgvector, Pinecone, Qdrant, Milvus, and Weaviate differ in inventory and logging. Vector, text, metadata, and access-log calculations are portable when those fields exist. Native monitoring, auth, index details, and logging capabilities require database-specific adapters. Application or gateway events remain necessary for reliable end-user and returned-record attribution where native logs do not provide them. Vendor capability links are in the roadmap.

The [decision log](decision-log.md) records scope cuts, AI corrections, behavioral policy changes, and the held-out freeze. The [AI-use note](ai-use.md) discloses assistance with planning, code, research, testing, and documents. Both team members should be able to explain the full pipeline during the walkthrough.

## 8. What remains for final submission

1. Obtain the instructor's dataset and query log, confirm their format and coverage, then generate and inspect **assigned-data** findings, scorecard, and report. Synthetic results do not substitute for them without instructor approval.
2. Rahul and Deepti should confirm actual contributions and enter their own work durations in the [time record](time-record.md). The tool has not attributed hours to either student.
3. Check the roadmap's two-page and decision log's one-page exported versions, then rehearse the [20-minute walkthrough](walkthrough.md) and unfamiliar-file load.

This file consolidates the project as it stands. The detailed catalog, evaluation, roadmap, decision log, AI-use note, setup guide, and generated evidence remain the supporting submission files.
