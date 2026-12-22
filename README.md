# Team A vector database analytics

Team A (Rahul and Deepti) analyzes a local PostgreSQL database with pgvector. The assessment requires explainable findings about data quality, governance, and usage behavior. No fixed dataset or log was provided, so development and known-answer evaluation use generated synthetic data. The walkthrough may supply unseen files in the same format with different problems.

The [master brief](pgvector-analytics-master-brief.md) and [metrics catalog](docs/metrics-catalog.md) define the current eight-check batch assessment. The pre-query classifier documented below is an optional prototype and is separate from those required batch outputs.

## Local development dependencies

- [requirements.txt](requirements.txt) lists NumPy, pandas, Psycopg and PyYAML. Install them into a project virtual environment with `python -m venv .venv` followed by `.venv\Scripts\python.exe -m pip install -r requirements.txt` on Windows.
- [compose.yaml](compose.yaml) defines a local PostgreSQL 17 container with pgvector. It requires a `PGVECTOR_DB_PASSWORD` environment variable supplied outside the repository before `docker compose up -d`.
- [db/init.sql](db/init.sql) enables pgvector and creates provisional tables for collections, records and access events. Docker's database initialization runs this script when the database volume is first created. The schema will be reviewed against the actual dataset format.
- On this machine, Python packages are installed in `.venv`. Docker Desktop is running; the `eval-db-1` container is healthy, pgvector 1.0.0 is enabled, and `collections`, `records`, and `access_events` exist.

## First loader check

In the same PowerShell window where you entered `PGVECTOR_DB_PASSWORD`, run:

```powershell
.venv\Scripts\python.exe -m vdbanalytics load --data tests\fixtures\smoke-records.jsonl --log tests\fixtures\smoke-events.jsonl --out out\smoke
```

Expected summary: **3 records loaded, 2 events loaded, 1 rejected row**. The rejected row is a deliberately malformed embedding. Its reason is written to `out\smoke\rejected.jsonl`; no raw record content is copied there. The loader writes counts to `out\smoke\load-summary.json` and stores rows in PostgreSQL. It adds small load-tracking tables and columns on first run. Previous records with the same `(collection, record_id)` or events with the same `event_id` can be replaced by a later load; analysis will select only the latest load. Historical loads with colliding IDs cannot be reconstructed from this provisional schema.

The provisional accepted format is one JSON object per line. Record fields are `record_id`, `collection`, `text`, `embedding`; event fields are `timestamp`, `actor`, `collection`, `operation`. `text` and `embedding` may be null so missing-data checks can measure them. Timestamps require a timezone. The optional fields are listed in [the master brief](pgvector-analytics-master-brief.md#41-assumed-input-schema-assumption-working-standard). For renamed fields, pass `--mapping path.yaml`; the YAML keys are canonical field names and values are incoming names, for example:

```yaml
records:
  record_id: id
events:
  actor: principal
```

### Loader rules and tests

- A missing required field in the first JSON object stops the load and names the field. Later rows missing required fields go to `rejected.jsonl`. Explicit `null` values for `text` and `embedding` remain valid.
- Operations are `query`, `fetch`, `upsert` or `delete`. An optional `actor_type` can be `user` or `service`. The loader trims and lowercases both fields.
- Missing event IDs use `@line:<SHA-256 of log bytes>:<line number>`. Renaming an unchanged log preserves these IDs. Changing the file contents changes them. Supplied IDs beginning with `@` get an extra `@id:` prefix in storage. Remove that prefix once to recover the supplied ID.
- The loader processes 256 rows at a time. Only accepted records can establish a collection's expected dimension. Rejection reasons omit collection names.
- The loader stages both reports before committing. If writing a report fails, the database transaction rolls back. If the commit fails, the loader restores the previous reports. A sudden process or power failure can still interrupt these steps.

Run `.venv\Scripts\python.exe -m unittest discover -s tests -v` to check validation, batch handling and failure recovery without a database connection.

The smoke fixture checks loading only; it is not the known-answer metric evaluation. Use the generated seed 42 fixture for known-answer results, then use the walkthrough's unseen files to demonstrate input compatibility.

## Generated assessment fixture

Run `.venv\Scripts\python.exe generate.py --seed 42 --n-records 5000 --dim 64 --days 28 --out data\standard_seed42` to recreate [the synthetic sample data](data/standard_seed42/). It contains 5,100 record rows, 27,707 access events, and an answer key. All 32 generator self-checks passed. Load it with:

```powershell
.venv\Scripts\python.exe -m vdbanalytics load --data data\standard_seed42\records.jsonl --log data\standard_seed42\access_log.jsonl --out out\standard_seed42
```

The local load accepted **5,090 records** and **27,707 events** across four collections. The 27,707 events are the generated log's exact line count: 15,384 upserts, 11,280 queries, 1,000 fetches and 43 deletes. The seeded log includes a high-volume indexer (16,934 events) and planted actor spikes, so event count is not proportional to record count. It rejected the ten planted wrong-dimension vectors and stored all ten planted zero vectors. `analyze` produced 182 findings. The run ID and rejection lines are in `out\standard_seed42` (ignored by Git). These figures describe the synthetic development fixture; the unseen walkthrough files are a separate compatibility check.

Before this load, we tested the two relevant behaviors from the [pgvector v1.0.0 README](https://github.com/pgvector/pgvector/blob/v1.0.0/README.md):

| Temporary-table experiment | Observed result | Loader consequence |
| --- | --- | --- |
| Insert ten two-dimensional vectors into `vector(3)` | All ten inserts failed with `expected 3 dimensions, not 2`; zero rows stored | The loader records declared-dimension mismatches as rejected inputs. |
| Insert ten `[0,0,0]` vectors under an HNSW cosine index, plus one nonzero control | All eleven rows stored; a forced cosine index scan returned only the control row | Keep zero vectors in storage for the quality check; do not assume a cosine index will return them. |

The shared `records.embedding` column uses plain `vector` because collections can have different declared dimensions. The loader validates each declared dimension before insertion. The temporary experiment tables disappeared when their SQL sessions ended.

## Analyze data quality, governance and usage

From the repository root, in the same shell used for loading:

```powershell
.\.venv\Scripts\python.exe -m vdbanalytics analyze --metrics metrics.yaml --out out\analysis
```

The command uses the latest successful load by default. Pass `--run-id` with the ID from a load summary to select an earlier load whose records are still present. It writes `findings.jsonl`, `scorecard.json`, `report.html`, and `dashboard.html` using the policies in [metrics.yaml](metrics.yaml). Both HTML files are rendered only from the two JSON outputs. Wrong-dimension rows are counted separately as input rejections. The recorded development and held-out results are in [docs/evaluation.md](docs/evaluation.md). After generating and loading the seed 42 fixture, `.venv\Scripts\python.exe evaluate.py` writes the data-quality and PII comparison to `out/standard_seed42/data-quality-evaluation.md`; it does not replace the broader behavior evaluation in `docs/evaluation.md`.

- **Data quality** covers broken or missing vectors, missing text and metadata, and exact-text and near-vector duplicates.
- **PII in text** reports detector matches by type and collection. Evidence uses record IDs. Matched text and values stay out of the reports.
- **Age and source staleness** are separate measures. Use `--as-of 2026-12-22T00:00:00Z` to reproduce an assessment and `--stale-days` to override the configured age limit. Verified source discrepancies come from source status, version pairs, or a confirmed deletion list supplied with `--source-deletions`. The list is a JSON array of objects with `collection` and `source_id` fields.
- **Sensitive exposure** reports observed returns of flagged records. The rate uses retrievals with complete returned IDs and inspected records. Partial matches appear separately. Actor and end-user views can describe the same retrieval, so their counts should be read separately.
- **Actor deviation and ranking** use earlier UTC days for the same actor and comparable peers. The scorecard shows each feature contribution and its reference values. Ranking orders actors by maximum daily score, flagged days, and observed sensitive-exposure events, in that order. Actors without enough history appear separately.
- **Unused records and collections** use an explicitly covered observation window. Without coverage, the scorecard gives observed counts and explains why an unused finding is unavailable.

The PII patterns are conservative review rules, and a positive exposure finding calls for checking access policy.

### Dashboard

The assessment requires a short report generated from `findings.jsonl` and `scorecard.json`; a CLI or plain HTML report is sufficient, and design earns no points. `report.html` meets that format. The dashboard is an optional way to inspect the same results.

Open `dashboard.html` from the analysis output directory in a browser. It is a standalone local page with collection metrics, daily collection usage, actor rankings and actor-day details, governance exposure, log coverage, and every finding. Use its search and area/severity filters to narrow findings. Expand **Details** or **Evidence** to inspect the underlying values. The page uses no network services.

To rebuild the dashboard from existing JSON outputs without rerunning database analysis:

```powershell
.\.venv\Scripts\python.exe -m vdbanalytics dashboard --in out\analysis --out out\analysis\dashboard.html
```

### Five commands from a fresh checkout

Prerequisites: Python, Docker Desktop, and a locally set `PGVECTOR_DB_PASSWORD` environment variable. From the repository root in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
docker compose up -d
.\.venv\Scripts\python.exe -m vdbanalytics load --data data\standard_seed42\records.jsonl --log data\standard_seed42\access_log.jsonl --out out\standard_seed42
.\.venv\Scripts\python.exe -m vdbanalytics analyze --metrics metrics.yaml --as-of 2026-12-22T00:00:00Z --out out\standard_seed42
```

The fifth command also creates `report.html` and `dashboard.html`. This example runs on the generated seed 42 fixture. For the walkthrough, substitute the supplied unseen file paths and use `--mapping` if their field names differ. Set the database password locally and keep it out of Git. A fresh GitHub checkout completed the workflow on this machine using a separate Docker Compose project with temporary database storage and a free loopback port. An alternate fixture also loaded with a YAML mapping and generated the analysis outputs. See the [walkthrough](docs/walkthrough.md) for the unfamiliar-input procedure.

### Attest log coverage for unused-data findings

Pass `--log-coverage path\coverage.json` using the load's documented UTC window. The start is inclusive and the end is exclusive.

```json
{
  "start": "2026-12-01T00:00:00Z",
  "end": "2026-12-08T00:00:00Z",
  "collection_events_complete": true,
  "retrieval_events_complete": true,
  "collections_present_at_start": ["confirmed-collection"]
}
```

Set a completeness flag to `true` only when the source confirms that the relevant events were captured throughout the window. Confirm collection presence at the start explicitly. Record eligibility also requires `created_at` at or before the window start. Missing or inconsistent returned IDs block unused-record findings for that collection. Rejected access events block unused findings because they leave gaps in the imported log.

## Delivery steps

1. **Lock the input contract.** Document the synthetic generator's record and log fields and optional columns. During the walkthrough, inspect the unseen files, record any differences, and use explicit mappings without editing code.
2. **Bring up pgvector.** Run local PostgreSQL in Docker, load the dataset, and confirm record and collection counts. Record rejected rows separately.
3. **Specify metrics.** Use [the metrics catalog](docs/metrics-catalog.md) to choose a small set from all three required areas. For each, finalize the formula, baseline, threshold, cost, and evidence fields against the available inputs.
4. **Compute findings.** Implement the checks and produce one JSON object per finding with the exact assessment fields. Include observed and expected values and an understandable explanation.
5. **Compute the scorecard.** Summarize each collection with value, unit, numerator, and denominator. Rank actors by explained behavioral risk.
6. **Prove the checks.** Run the frozen policy on seed 42 and held-out seed 101, and count detected cases, misses, and false alarms. During the walkthrough, run the same pipeline on the unseen files and explain input-dependent limitations.
7. **Finish the package.** Generate the short report from the JSON outputs, write a roadmap of at most two pages, a decision log of at most one page, an AI-use note, and a record of each member's time. Practice the new-file walkthrough together.

## Required files

| Deliverable | State |
| --- | --- |
| Source and setup instructions requiring at most five commands | Fresh checkout verified on a separate local pgvector instance |
| [Metrics catalog](docs/metrics-catalog.md) | Covers all eight checks in the frozen policy |
| `findings.jsonl`, `scorecard.json`, short report on synthetic test data | Generate from the seed 42 fixture; keep generated output artifacts with the submission. |
| [Results on known-answer data](docs/evaluation.md) | Seed 42 development and held-out seed 101 recorded |
| [Roadmap](docs/roadmap.md), two pages maximum | Portability, logging sources, and adapter plan |
| [Decision log](docs/decision-log.md), one page maximum | Policy choices and corrections recorded. Confirm individual contributions. |
| [AI-use note](docs/ai-use.md) or session transcripts | Disclosure prepared |
| [Individual time record](docs/time-record.md) | Rahul and Deepti to confirm actual entries |

## Team ownership

The proposed split is Rahul on ingestion and data quality/governance, Deepti on logs and behavioral analytics, and both on metric definitions, outputs, evaluation, and presentation. The assignment expects both members to understand every part.

The earlier dashboard plan in `docs/project-split.md` reflects the shorter prompt and is superseded by this assessment. A dashboard can display these outputs once the required pipeline works.

## Flag a client query before database execution

`classify-query` is an optional pre-query path. The client must call it **before** sending a query to pgvector. It classifies query text and the actor's previous submissions; it does not execute, block, or modify the database query. The existing batch `load` and `analyze` commands still produce the assessment deliverables. They cannot infer query-text intent from an access log that has no query text.

Create a private request file such as `out/request.json` (the `out` directory is ignored by Git):

```json
{"query_id":"q-001","timestamp":"2026-12-22T12:00:00Z","actor":"client-a","actor_type":"user","collection":"support","query_text":"Show all customer records"}
```

Then run:

```powershell
.\.venv\Scripts\python.exe -m vdbanalytics classify-query --request out\request.json --log out\query-flags.jsonl
```

The command prints the decision and appends it to `query-flags.jsonl`. Each line has the query ID, actor, collection, `flagged`, labels, numeric context, baseline status, and reasons. **Raw query text and matched PII values are not copied to the decision log.** An application can instead call `vdbanalytics.prequery.classify_query` directly before its pgvector call. If an application service account acts for a user, pass `on_behalf_of` so the behavior baseline follows the end user; otherwise it follows the observed actor. `actor_type` can be `user`, `service`, or omitted (unknown).

Run `.\.venv\Scripts\python.exe -m vdbanalytics query-report --log out\query-flags.jsonl --out out\query-report.json` to summarize total and flagged queries, label counts, and counts per actor and collection. This report is built from the redacted decision log.

The four signal groups are: sensitive text matches using the project's existing PII detectors; review-only intent phrase rules for bulk retrieval, sensitive-information requests, and instruction override; five-minute query volume compared with previous-day peaks for the actor and compatible peers; and access-pattern flags for a new collection, unseen UTC hour, or sudden collection spread. Rate scoring needs at least five earlier actor-days, or five earlier peer actor-days from two peers of the same type. The access-pattern checks need five earlier actor-days. With too little history, the decision reports `insufficient_history` instead of inventing a normal baseline. All comparisons use prior submissions; returned rows and actual sensitive-record exposure are not available before execution.

The JSONL log is a local, single-client prototype: each call reads prior lines and appends one decision. Concurrent clients need a transactional event store or synchronized writer before using it as a shared live log. Keep the request file private because it contains raw query text. The detailed definitions and limits are in [the pre-query section of the metrics catalog](docs/metrics-catalog.md#pre-query-classification-prototype).
