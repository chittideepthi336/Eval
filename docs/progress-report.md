# Project progress report

Reviewed: 2026-12-22 (UTC)

This is a historical progress snapshot. The latest repository update also adds the optional [pre-query classifier](../README.md#flag-a-client-query-before-database-execution) and records the frozen-policy seed 101 results in the [evaluation report](evaluation.md). The batch assessment remains the required submission path; the pre-query prototype does not replace it. See the [current submission checklist](submission-checklist.md) for remaining handoff items.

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

## Current limits after the held-out policy freeze

- No fixed dataset or access log was provided. Seed 42 is the known-answer development fixture; seed 101 is a single held-out evaluation. The walkthrough's unseen files are a separate compatibility exercise.
- The latest evaluation records 7 of 7 planted behavior days caught on seed 101 with 2 labeled false alarms. Data-quality and PII results are also recorded in `docs/evaluation.md`. These are synthetic results, not production guarantees.
- The short report and dashboard generators exist. The generated JSON and HTML output directories are ignored by Git, so regenerate and retain the required output artifacts with the submission.
- The metrics catalog covers the eight frozen batch checks. The pre-query classifier is an optional separate prototype and does not replace the required batch outputs.
- The documented five-command workflow and alternate mapping fixture are reported as completed. Confirm actual individual time entries, page limits, and the oral walkthrough with both teammates.

## Next required milestone

Generate and inspect the seed 42 findings, scorecard, and short report; preserve the seed 101 policy as held out. Confirm each teammate's time and contribution entries, check the roadmap and decision-log page limits, and rehearse loading unfamiliar same-format files with the documented field mapping.
