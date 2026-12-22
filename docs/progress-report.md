# Project progress report

Reviewed: 2026-12-22 (UTC)

This is a historical progress snapshot. See the [current submission checklist](submission-checklist.md) and [held-out evaluation](evaluation.md) for the updated status and results.

## Project and reporting basis

Team A (Rahul and Deepti) is building a local PostgreSQL and pgvector analytics tool for vector records and access events. The required areas are data quality, governance, and usage behavior. This report describes work visible in this repository and checks performed during this review. It does not assign personal authorship; the proposed work split still needs confirmation with Deepti.

## Tasks completed so far

| Area | Completed work | Evidence and verification |
| --- | --- | --- |
| Project definition | The master brief records the assessment, required outputs, provisional input contract, eight planned checks, testing approach, and portability roadmap. The earlier SQL dashboard plan is marked superseded. | `pgvector-analytics-master-brief.md`, `README.md`, `docs/project-split.md` |
| Local database | Docker Compose and initialization SQL define the local PostgreSQL and pgvector database and provisional collections, records, and access-events tables. | `compose.yaml`, `db/init.sql`; `eval-db-1` was healthy during this review (`pgvector/pgvector:1.0.0-pg17`). |
| Input loading | The Python `load` command reads records and events from JSONL paths, accepts explicit YAML field mappings, validates rows, writes rejection and summary files, and stores accepted rows under a load ID. It distinguishes missing fields from explicit null values and processes records in batches. | `vdbanalytics/__main__.py`, `vdbanalytics/inputs.py`, `vdbanalytics/load.py`, `tests/test_inputs.py`, `tests/test_load.py` |
| Synthetic data | A generator creates artificial records, access events, planted anomaly cases, and an answer key. It supports a standard and an alternate variant, configurable seed and size, and JSONL or CSV output; Parquet requires an optional dependency. | `generate.py`, `data/README.md`, `data/standard_seed42/`; the generator's standalone helper self-test passed 8 checks during this review. |
| Synthetic database load | The 5,000-base-record fixture has 5,100 rows and 27,707 events. The latest clean-clone load accepted 5,090 records and all events and rejected ten planted wrong-dimension vectors. The event total is 15,384 upserts + 11,280 queries + 1,000 fetches + 43 deletes. | `out/standard_seed42/load-summary.json`; counts were verified against PostgreSQL and the generated answer key. |
| Metric specifications | `metrics.yaml` parses and contains eight metric groups: duplicates, broken vectors, missing fields, PII in text, age and source staleness, sensitive exposure, actor deviation, and unused records and collections. | `metrics.yaml`; several thresholds and scoring rules remain marked provisional. |
| Analysis implementation | The `analyze` command writes `findings.jsonl`, `scorecard.json`, and an HTML report rendered from them. The 5,000-base-record run produced 182 findings. | `vdbanalytics/analyze.py`, `vdbanalytics/report.py`, `out/standard_seed42/`. |
| First known-answer evaluation | A saved run compares analysis outputs against the answer key for synthetic seed 42. It loaded 1,090 records and 20,914 events and produced 170 findings. Most labeled data-quality and governance cases were caught, but actor deviation caught 5 of 7 planted cases and flagged 32 labeled normal or decoy actor-days. This identifies a peer-grouping and ranking problem to resolve before submission. | `out/seed42-evaluation/report.md`, `out/seed42-evaluation/evaluation.json`, `out/seed42-evaluation/evaluate.py`. This review read the saved evaluation report; it did not rerun the evaluation script. |
| Current data-quality and PII evaluation | The 5,000-base-record fixture now has a caught/missed/false-alarm table for twelve data-quality and PII checks. Near-duplicate truth includes exact copies because they meet the cosine threshold. | `evaluate.py`, `docs/evaluation.md`; all planted cases for these checks were caught with zero false alarms on this seed. |
| Human-readable output | A short HTML report and a standalone dashboard can be rendered from `findings.jsonl` and `scorecard.json`. The dashboard shows all findings, collection metrics and daily usage, actor rankings and actor-day details, governance exposure, and coverage, with local search and filters. | `vdbanalytics/report.py`, `vdbanalytics/dashboard.py`, `out/seed42-evaluation/analysis/dashboard.html`. |
| Automated checks | Validation, loading, analysis, reporting, and dashboard unit tests run successfully. | `.venv\Scripts\python.exe -m unittest discover -s tests -v`: **35 tests passed** during this review. |
| Supporting documents | Draft README, glossary, assessment guide, roadmap, decision log, AI-use note, and metrics catalog exist. | `README.md`, `GLOSSARY.md`, `docs/`. |

## Important limits of the completed work

- The generated records and logs are **synthetic test data**, not the instructor's assigned dataset. The assigned files and their actual field format have not been supplied in this repository.
- A known-answer evaluation exists for one synthetic seed, with per-check caught, missed, and false-flag counts. Held-out-seed performance remains unverified. The current actor-deviation policy has substantial false alarms and misses both first-collection-access cases in that seed.
- The short report and dashboard generators exist. Assigned-data `findings.jsonl`, `scorecard.json`, and dashboard outputs remain unavailable until the assigned files arrive.
- `docs/metrics-catalog.md` is an older six-check draft and has not yet been reconciled with the eight checks in the master brief and `metrics.yaml`.
- The five-command workflow passed from a clean local snapshot using an already-running Docker engine. Final metric policies, documentation page limits, individual time entries, and oral walkthrough are not yet verified complete.
- The working tree contains modified and untracked files, including implementation files. Preserve them; do not assume the current work is committed or infer who wrote it from Git status.

## Next required milestone

Resolve and retest the actor-deviation peer grouping and thresholds without tuning only to seed 42. Evaluate on held-out synthetic cases. Obtain the assigned dataset and log, inspect their schema and coverage, then run the current load and analysis pipeline on them. Reconcile the catalog with `metrics.yaml` and rehearse the new-file walkthrough.
