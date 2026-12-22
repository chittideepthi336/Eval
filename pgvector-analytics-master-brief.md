# MASTER BRIEF: pgvector Analytics Tool

Give this whole document to an AI assistant at the start of a session. It contains the assignment, the decisions already made, the required outputs and the working rules. Treat every section marked LOCKED as a decision the team has made and defended. Do not re-open it unless you find a concrete technical flaw, and if you do, say so explicitly and explain why.

---

## 0. How you (the AI) should work with us

- We are a team of two university students. We make the final decision on everything. You explain, propose, draft and check. We must be able to defend every choice in a 20-minute oral walkthrough, so **explain the reasoning behind everything you produce, in simple terms first, technical detail second.**
- **Do not invent database features.** Any claim about PostgreSQL or pgvector behavior must come with a link to official documentation, and you must say "I could not verify this" if you cannot. Primary sources: https://github.com/pgvector/pgvector and https://www.postgresql.org/docs/current/ . Verify before relying on any function, view, extension, or setting.
- If something is unclear, state a reasonable assumption, label it ASSUMPTION, add it to the decision log draft, and keep going. Do not stall.
- Work in small, testable increments. After each module, show how to run it and what output to expect.
- Never tune a threshold to the provided dataset. Every threshold is either a documented policy or computed from the data itself (see section 7).
- Prefer fewer, well-proven metrics over many weak ones.
- No fixed dataset or log was provided. Use generated synthetic data as the known-answer evaluation input. The walkthrough may provide unseen files with different problems; section 4 is the documented input contract the loader must accept or map.

---

## 1. The assignment in plain words

Companies copy documents, tickets, code and customer records into vector databases so AI can search them. These databases are hard to inspect: embeddings are just numbers, so bad data causes no errors and silently makes search worse; data deleted at the source can live on; most access goes through applications, so it is hard to tell who saw what; built-in monitoring covers latency and memory, not the data or how it is used.

**Task:** build an analytics tool that connects to a vector database and tells its owner what they need to know. Deciding what "need to know" means is half the assignment.

**Our database:** pgvector (PostgreSQL) running locally in Docker. Team B uses Pinecone or Qdrant. Compare their capabilities in the required Part C roadmap.

**Time:** about 8 hours of work each, due 4 PM Tuesday, followed by a 20-minute walkthrough.

**Walkthrough:** the examiner loads a **new dataset and query log we have not seen** (same format, different problems) and runs our tool on it. Both of us are questioned on all parts of the work. One of us, chosen by the examiner, makes a small code change live. One shared score; individual contribution is judged in the walkthrough.

**Three required areas**
1. **Data quality:** is the data in the database any good?
2. **Governance and risk:** is anything sensitive, outdated or exposed?
3. **Usage and behavioral risk:** who uses what, what goes unused, does any access look suspicious?

Operational health (latency, index state, memory) is optional and **out of scope for us**.

**Grading emphasis:** fewer, well-defined, well-proven metrics beat a long list. Part A research 35%, Part B build 45%, Part C roadmap 20%.

---

## 2. Deliverables (all required)

1. Source code with a README. Setup must take **5 commands or fewer**.
2. Metrics catalog with a spec for every metric (Part A), ranked by importance, plus a list of metrics considered and rejected with reasons. Every claim about a database feature has a docs link.
3. `findings.jsonl`, `scorecard.json` and a short human-readable report (plain HTML or CLI) for the synthetic known-answer data; exercise the same pipeline on unseen walkthrough files when supplied.
4. Results on our own test data: for each check, how many planted problems it caught, how many it missed, how many false alarms it raised (Part B).
5. Roadmap, **2 pages max** (Part C).
6. Decision log, **1 page max**: key choices, what we cut, where the AI got things wrong, who did what.
7. AI session transcripts or a short note on how AI was used.
8. A record of how we spent our roughly 8 hours each.

The tool must take **data paths as inputs** and include a **load script that ingests any dataset in the provided format**.

---

## 3. Required output formats

### 3.1 `findings.jsonl` (one JSON object per line)

Fields, exactly:

| Field | Type | Notes |
|---|---|---|
| `finding_id` | string | unique, e.g. `DQ-DUP-0001`, `GOV-PII-0003`, `UB-DEV-0007` |
| `area` | enum | `data_quality`, `governance`, `usage_behavior` |
| `check` | string | metric name, e.g. `near_duplicates` |
| `entity_type` | enum | `collection`, `record`, `actor` |
| `entity_id` | string | collection name, record id, or actor id |
| `observed_value` | number or string | what was measured |
| `expected_value` | number or string | the baseline or threshold it was compared to |
| `severity` | enum | `low`, `medium`, `high` |
| `confidence` | number | 0 to 1 |
| `evidence` | list | sample record IDs or log lines |
| `explanation` | string | plain-language reason, naming the driving factors with numbers |

Rule: report rates with counts, e.g. "3.8% of records are near-duplicates (1,912 of 50,000)".

### 3.2 `scorecard.json`

One summary per collection: for each metric the `value`, `unit`, and the underlying `count` (and `denominator`). Plus a **ranked actor risk list**: actor id, risk score, main reasons (top contributing factors with numbers). Any single roll-up score must decompose into its parts; do not output an unexplained number.

Suggested shape:

```json
{
  "generated_at": "...",
  "collections": {
    "<name>": {
      "record_count": 50000,
      "metrics": {
        "near_duplicates": {"value": 3.8, "unit": "% of records", "count": 1912, "denominator": 50000}
      }
    }
  },
  "actor_risk_ranking": [
    {"actor": "...", "risk_score": 7.2, "components": {"records_returned": 4.0, "new_collection": 2.0, "unusual_hour": 1.2}, "reasons": ["40x normal rows returned", "first access to collection X", "active at 02:00"]}
  ]
}
```

### 3.3 Report

A short human-readable page generated **only from** `findings.jsonl` and `scorecard.json`. Design earns no points; plain HTML or CLI text is fine.

---

## 4. Gate 0: the input format (files not yet received)

No fixed dataset or access log was provided. Use generated synthetic data with a known answer key for development and the required caught, missed, and false-alarm evaluation. The walkthrough may provide unseen files in the same format with different problems; the loader must accept those paths and the tool must skip checks whose inputs are unavailable. Keep seed 101 held out until the policy is frozen, and record the synthetic data source and input assumptions in the decision log.

### 4.1 Assumed input schema (ASSUMPTION, working standard)

**Records file** (provisional canonical JSONL; support the supplied format once known):
- required: `record_id`, `collection`, `text`, `embedding` (JSON array of floats)
- optional: `metadata` (JSON), `created_at`, `updated_at`, `expected_dimension`, `source_id`, `source_status`, `source_version`, `indexed_source_version`

**Access log file** (provisional canonical JSONL; one row per event):
- required: `timestamp`, `actor`, `collection`, `operation` (query, fetch, upsert, delete)
- optional: `event_id`, `records_returned` (int), `returned_ids` (list), `on_behalf_of` (end user), `actor_type` (service or user)
- `record_id` is unique within a collection. A returned ID refers to a record in that event's collection. Use the source `event_id` as evidence when present and a stable file/line reference otherwise.
- Parse timestamps with an explicit timezone; use UTC for daily buckets unless the input specifies a justified local timezone. Distinguish a missing `records_returned` value from an observed zero. Validate embeddings before insertion and report rejected input rows.

### 4.2 Loader requirements (the walkthrough uses files we have not seen)

- Accept the provided format and the documented canonical JSONL format. Add CSV or Parquet when the actual files or a deliberate portability test calls for them.
- A column-mapping config maps incoming fields to internal names. Accept explicit mappings before trying documented aliases. An alias such as `account` must not silently become an actor when its meaning is ambiguous.
- Required columns missing: stop with a clear error naming the column. Optional columns missing: skip the dependent metric and print which metric was skipped and why. Never crash silently.
- If the files differ only in column names, edit the mapping config. If their structure or semantics differ, update the adapter and document the change.

### 4.3 Synthetic dataset requirements

- Realistic-looking text (for example support tickets or FAQs). Start with a small known-answer fixture, then use a larger dataset within the available runtime. Real sentence embeddings are needed for claims about semantic similarity; planted close vectors can test the numerical near-duplicate rule, but random vectors do not validate semantic duplicate detection.
- Several collections, several actors including service accounts, and a log spanning multiple weeks.
- The generator writes an answer key of everything planted (see D10).
- A second generated dataset with different counts and missing optional columns tests robustness. Test renamed columns when column mapping is implemented.

### 4.4 Metric dependencies

| Metric | Needs |
|---|---|
| 1 to 4 (duplicates, broken vectors, missing fields, PII) | records only |
| 5 Age policy | `created_at` or `updated_at`; source staleness additionally needs source status or version |
| 6 Sensitive exposure | `returned_ids` |
| 7 Behavior | `timestamp`, `actor`, `collection`, `operation` (plus `records_returned` for volume features) |
| 8 Unused records | `returned_ids` (a collection-level version works without it) |

Consequences when optional columns are absent:
- No returned record IDs in the log: skip **sensitive exposure** and **unused records** at record level. Collection access counts can still run if collection and operation are present. If logging coverage is incomplete, avoid calling any collection unused.
- No end-user field: use the service-account attribution fallback (D8).
- No timestamp on records: skip **age policy**. No source status or version: make no claim that a record is stale relative to its source. A source-version comparison requires both the indexed version and the current source version.

If anything in the loader or schema is ambiguous, state an ASSUMPTION and keep going.

---

## 5. LOCKED decisions (D1–D12)

### D1. Scope: eight planned metrics, subject to input coverage

| # | Area | Metric | Entity |
|---|---|---|---|
| 1 | data_quality | Duplicates: exact and near, reported separately | record / collection |
| 2 | data_quality | Broken vectors: zero vector, wrong dimension, norm outlier | record / collection |
| 3 | data_quality | Missing or empty text and metadata | collection |
| 4 | governance | PII in stored text | record / collection |
| 5 | governance | Aged records; source staleness only when source status/version exists | record / collection |
| 6 | governance | Sensitive exposure: PII-bearing records returned to which actors | actor |
| 7 | usage_behavior | Actor deviation score against own baseline and peers, with factors | actor |
| 8 | usage_behavior | Unused records and collections | record / collection |

Metrics 5, 6 and 8 depend on Gate 0. Report a dependent check as unavailable with a reason when its input is absent. Operational health is out of scope.

### D2. Duplicates
- **Exact:** hash of normalized text (lowercase, collapsed whitespace). Report count and rate.
- **Near:** cosine similarity ≥ **0.98** as a documented definition. Count a record once when it has at least one qualifying neighbour in the same collection; report qualifying pair counts separately. Exclude zero-norm vectors. A blocked exact scan remains quadratic in comparisons, so cap the exact fixture size and measure runtime before scaling it. Publish counts at 0.95, 0.98 and 0.99 to show threshold sensitivity. This is a policy definition, not a tuned value.
- **Scale plan to document (not necessarily build):** at 50 million vectors, all-pairs comparison is impossible, so for each record fetch top-k neighbors through the pgvector HNSW index (verify operators and index behavior in the pgvector docs), or sample.
- Evidence: example duplicate groups with record IDs.

### D3. Broken vectors
- Rules: all-zero vector, dimension different from the collection's declared expected dimension, and non-finite input values rejected during loading. If no expected dimension is declared, use the modal dimension only as an inferred reference and lower confidence. Keep rejected input rows separate from stored-row defects. pgvector requires finite stored `vector` elements. [pgvector vector type](https://github.com/pgvector/pgvector#vector-type)
- Statistical: vector L2 norm outlier using **median and MAD of the collection's own norms** (not fixed numbers).
- "Mixed embedding models" detection is unreliable; list it under **rejected metrics** with that reason.
- Verify in the pgvector docs what the database already rejects at insert, so we do not claim a check is needed when the database prevents it.

### D4. PII
Regex plus validators, no ML:
- email
- phone numbers (Indian 10-digit starting 6–9, and international formats)
- Aadhaar-style 12 digits with the Verhoeff checksum
- PAN pattern
- payment card numbers with the Luhn check

Report counts and rates per PII type per collection. Evidence uses record IDs, **never the raw PII value** (mask it in the findings). A named-entity model (e.g. Presidio) goes in the roadmap, not the build.

### D5. Age and source staleness
A configurable age policy, `--stale-days` (provisional default 365), applied to the record's updated timestamp (fall back to created). Call this **age**, since an old but still-current source record is not necessarily stale. Report median and p90 age. If source status, version or a deleted-at-source list is available, separately report verified source staleness. Record the assessment date and timezone used for age calculations.

### D6. Behavioral scoring method: robust z-score
For each feature: `robust_z = 0.6745 * (x - median) / MAD`.
- **MAD floor:** if MAD is zero or tiny, use a documented, feature-specific scale based on peer variation or a minimum meaningful change. Do not use an undefined fraction of a zero median. Record the scale used with each score.
- Rejected: plain z-score (one spike distorts its own baseline) and Isolation Forest (cannot explain why, too few points per actor).

### D7. Baseline definition: daily buckets, chronological history
- Bucket each actor's activity per day.
- Score each actor-day against that actor's **earlier days** and earlier days of comparable peers. Using later days would let future activity influence an earlier finding. Peer groups should separate known service accounts from human users. For the final evaluation, hold out entire generated logs or seeds from development.
- Features per actor-day: query volume, number of distinct active hours, hours-of-day distribution, distinct collections touched, operation mix (share of each operation type), records returned (total and per query).
- Build a per-collection baseline for daily event volume, distinct actors, and access mix. Add a binary **first observed access** signal for a collection when earlier log coverage is sufficient.
- Handle thin history: an actor with fewer than N earlier days (N configurable, default 5) uses a supported peer reference with lower confidence. If neither own history nor a peer reference exists, report insufficient baseline and do not invent a deviation score. Apply the same rule to a collection with no earlier observations.

### D8. Attribution of service accounts
- If the log has an end-user field: score **end users and the service account separately**.
- If not: use an explicit actor-type field or configured list when available. A name pattern such as `svc-*` is an optional, lower-confidence heuristic. Mark unclassified actors as unknown and use a separate fallback peer group rather than treating them as humans.
- State the heuristic used and flag it as an assumption in the decision log. A service account's per-user mix cannot be recovered without the end-user field; say that limit plainly in the report.
- Record log coverage. First observed access and unused-record claims depend on a known observation window and complete-enough events. Missing `returned_ids` means the tool cannot determine which individual records were viewed.

### D9. Severity, confidence, explanations
- Deviation score = a documented combination of per-feature own-history and peer deviations. Define the feature transforms, weights, handling of missing features, clipping and aggregation in `metrics.yaml` before implementing this score. Store every contribution. Hour-of-day and first-access signals need their own documented mappings because they are not ordinary numeric z-scores.
- Proposed severity bands on the final score (configurable in `metrics.yaml`, defined by convention, not tuned): below 3 = no finding; 3 to <4 = low; 4 to <6 = medium; ≥6 = high. Validate these bands against the finalized score formula and known-answer fixtures before locking them. Non-behavioral metrics have their own written bands in the spec.
- Confidence: increases with baseline sample size (days of history) and with the number of agreeing features; low for new actors.
- Every flag's `explanation` lists the **top 3 driving factors with numbers**, e.g. "40x normal records returned (z=9.1), first-ever access to collection X, activity at 02:00 (usual hours 09:00–18:00)".
- **Actor risk ranking:** per actor, report max daily score, number of flagged days and sensitive-exposure count as separate components. Define any combined ordering formula before using it. The ranking shows reasons beside each score.

### D10. Testing strategy (proof)
Build a **synthetic data generator** with parameters and a fixed seed that produces a vector table and a query log and writes an **answer key** of everything planted.

Plant three kinds of cases for each metric:
1. **Obvious:** e.g. 100x volume spike, exact duplicates, zero vectors.
2. **Subtle:** e.g. 3x normal volume, first-time collection access at normal hours, near-duplicates at similarity 0.985, norm slightly outside the MAD band.
3. **Decoys:** odd but legitimate behavior that must **not** be flagged, e.g. a batch job that is always high-volume, a seasonal actor active only on month-end, a vector close to but below the duplicate threshold, a document that mentions an email-like pattern that fails validation.

Develop on some seeds, and report final results on **held-out seeds never used for development**. For each check output a table: planted count, caught, missed, false alarms, precision, recall (as counts, not just rates). Use at least one generated dataset that differs structurally from the main development fixture (different actor counts, volumes, collections), to demonstrate generalization.

### D11. Stack and commands
Python CLI. SQL does counts, nulls, exact duplicates, sizes. numpy and pandas do vector math and statistics. HTML report via a simple template.

Target no more than five setup and run commands from a fresh clone. The commands below are a proposed interface and must be tested after code, dependencies and connection configuration exist:
```
docker compose up -d
pip install -r requirements.txt
python -m vdbanalytics load --data <path-to-dataset> --log <path-to-log>
python -m vdbanalytics analyze --out out/
python -m vdbanalytics report --in out/ --out out/report.html
```
Inputs (data paths, database connection, thresholds) are command-line arguments or a config file, never hard-coded. Document how connection settings are supplied without committing credentials.
The `load` command stores records and normalized log events with stable IDs. The `analyze` command reads the loaded pgvector records and events; confirm this with a database query and a known-answer result so the tool demonstrates actual database integration. Synthetic fixtures are generated through a separate development command and do not count as setup commands for a supplied dataset.

### D12. Single source of truth for metric specs
A file `metrics.yaml` holds each metric's definition, parameters, thresholds, bands and unit. The code reads thresholds from it, and the metrics catalog is generated or checked against it, so documentation and code cannot disagree. A threshold change must be a one-line edit.

---

## 6. Metric spec template (required for every metric in the catalog)

Fill every field. No blanks; write "n/a" with a reason if truly not applicable.

1. **Name and area**
2. **Question it answers, and who asks it** (ML engineer, DBA, security or compliance)
3. **Definition:** exact formula or method
4. **Unit** (% of records, count, queries per hour, ...)
5. **Entity** (collection, record, or actor)
6. **Time window**, where relevant
7. **Baseline:** what "normal" is and how it was obtained
8. **Threshold and severity:** when it becomes a finding and how serious
9. **Cost:** compute cost at 50,000 vs 50 million vectors, how the larger case is handled. (Pinecone read units are not relevant to us.)
10. **Source:** provided natively by pgvector/PostgreSQL (with docs link) or computed by us
11. **Portability:** computed from vectors, metadata and logs (portable) or depends on pgvector (database-specific). Needed for Part C.

Rank all metrics by importance with a one-line reason each. Also list **considered and rejected** metrics with reasons (examples to evaluate: mixed embedding model detection, embedding-text mismatch, index recall measurement, embedding drift over time, ML-based PII detection).

---

## 7. Generalization rules (non-negotiable)

- The tool will run on a dataset we have never seen. No hard-coded actor names, collection names, dates, row counts or column assumptions beyond the documented input format.
- Thresholds are either (a) documented policy parameters in `metrics.yaml` with a stated justification, or (b) computed from the data being analyzed (medians, MAD, peer distributions).
- Never choose a value because it makes the provided dataset look good.
- Handle gracefully: empty collections, one-actor logs, actors with a single day of history, missing optional columns (skip the dependent metric and say so in the output).

---

## 8. Part C roadmap content (2 pages max)

Cover:
1. **How the tool extends** to Pinecone, Qdrant, Milvus and Weaviate.
2. **Portable vs database-specific metrics:** portable ones are computed from vectors, metadata and logs (duplicates, norm outliers, null rates, PII, age, verified source staleness and behavioral scoring). Database-specific ones depend on native stats, index internals, native auth and logging. Portability still depends on input-field coverage.
3. **A common adapter layer:** propose an interface, e.g. `iter_records(collection)`, `get_vectors(ids)`, `list_collections()`, `read_access_log(since)`, `get_capabilities()` (so unsupported metrics are skipped with a reason), plus a normalized record and log schema that the analytics core consumes.
4. **What query and access logging each database actually offers**, and where behavioral data would come from in a real deployment (application-layer logging, proxy or gateway logs, database audit logs, cloud audit trails). **Research this from official documentation and cite links for each database. Do not answer from memory; if a database's docs do not confirm a capability, say it is unconfirmed.**
5. For pgvector specifically: what PostgreSQL offers for logging and activity (e.g. `pg_stat_statements`, statement logging, auditing extensions) with verified links, and which of those could replace the provided log in production.

---

## 9. Decision log (1 page) should include

Key choices made (point to D1–D12), what we cut and why (operational health, mixed-model detection, ML-based PII, anything cut at Gate 0), every ASSUMPTION made, **places where the AI was wrong or had to be corrected**, and who did what. We will fill in the last item ourselves.

---

## 10. Schedule

Due Tuesday 16:00. Code freeze Tuesday 13:00. After the freeze only run from a fresh clone, rehearse the walkthrough, and fix breakages. Sequence:

1. Gate 0 and environment (Docker up, data loaded).
2. Lock the metric list and write the specs into `metrics.yaml`.
3. Build the shared finding-writer and the loader.
4. Build the data quality, then governance, then behavioral checks.
5. Build the generator and the answer key; measure caught, missed, false alarms; fix.
6. Scorecard, report.
7. Catalog, roadmap, decision log, README, AI note, time record.
8. Fresh-clone dry run and walkthrough rehearsal (explain every module to each other).

---

## 11. Definition of done

- Five commands or fewer run end to end from a fresh clone after supplying documented local connection settings.
- `findings.jsonl` and `scorecard.json` match the formats in section 3 and validate against a schema check.
- Every finding's explanation names its drivers with numbers; every rate is shown with its count.
- Test results table exists for every implemented metric on held-out seeds, with decoys. Any skipped planned metric has a stated missing-input reason.
- Running on a differently shaped synthetic dataset works without code changes.
- Every doc claim has a link; nothing is invented.
- We can each explain every module, every threshold and every decision in this brief.

---

## 12. First message for the AI

Start by (1) confirming you understood sections 1, 5 and 7 in your own words, in a few sentences, (2) reviewing the provisional input schema in section 4.1 and proposing any changes with reasons, and (3) outlining the synthetic data generator (section 4.3 and D10). Ask for the provided files when they become available. Do not write code until we have agreed the provisional schema or inspected the real one.

---

## 13. Implementation decisions still to settle

These details affect correctness and must be recorded before their dependent modules are built:

1. **Dataset source and file format:** document the synthetic generator and canonical file schema. During the walkthrough, inspect the unseen files and map their fields to the canonical schema.
2. **Collection boundary and dimensions:** state how source collections map to PostgreSQL tables or rows, and where each collection's expected vector dimension comes from.
3. **Near-duplicate budget:** choose a fixture size that completes an exact comparison in the available time. Record the measured runtime and how approximate candidates would be checked for missed pairs.
4. **Behavior score formula:** define transforms, weights, missing-feature handling, peer grouping, and the minimum baseline support. Confirm severity bands only after this formula exists.
5. **Logging coverage:** state the observed time range, whether the log includes all relevant retrievals, and whether `returned_ids` and end-user identities are trustworthy. Use these facts to decide which exposure and unused-data findings are supported.
6. **Reproducible setup:** test the five-command target from a fresh clone, including how database connection settings are supplied without committing credentials.
