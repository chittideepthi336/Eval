# Team A pitch and walkthrough

## Opening pitch

We built an analytics tool for pgvector that answers three questions. Is the data usable? Does it present governance risks? Which access patterns deserve a closer look? The loader validates the vector dataset and query log. Analysis runs eight documented checks and produces a findings list, a collection scorecard, and a short report. Every flagged issue comes with a count, a reason, and an evidence reference.

## Suggested 20-minute walkthrough

| Time | What to show |
| --- | --- |
| 0–2 min | State the three questions. Show the flow from the two input files through PostgreSQL to the three outputs. |
| 2–6 min | Use the examiner's file paths to load and analyze. Show accepted rows, rejected rows, collection count, and the selected load ID. |
| 6–11 min | Open one finding from each area. Explain its numerator and denominator, what triggered it, and what the evidence can establish. |
| 11–14 min | Explain actor ranking, earlier-day baselines, and why a service account waits for its own history. Show a coverage limitation if the assigned log lacks returned IDs or attribution. |
| 14–17 min | Show the held-out seed-101 evaluation. Actor deviation caught 7 of 7 planted days with 2 labeled false alarms. Explain one false alert and the limits of a synthetic trial. |
| 17–20 min | Discuss portability and leave time for the examiner's requested live change and questions. |

## Run the instructor's files

1. Check the actual file format and field names. Confirm actor and collection semantics, timestamps with offsets, embedding dimensions, and whether returned IDs, source lineage, and log coverage are documented. For renamed JSONL fields, use `--mapping` with the published field mapping shape. If the files have a different format, confirm how to map or convert them before running the loader.
2. From a configured checkout, substitute the actual file paths.

```powershell
.\.venv\Scripts\python.exe -m vdbanalytics load --data "C:\path\records.jsonl" --log "C:\path\access_log.jsonl" --out out\assigned
$assignedLoad = Get-Content -LiteralPath out\assigned\load-summary.json -Raw | ConvertFrom-Json
.\.venv\Scripts\python.exe -m vdbanalytics analyze --run-id $assignedLoad.run_id --metrics metrics.yaml --out out\assigned
```

Add `--as-of` with an explicit UTC timestamp if the assessment specifies one. Pass `--log-coverage` only with documented bounds and completeness. Pass `--source-deletions` only if a confirmed list is available. Keep the output directory separate from the input data.

3. Check that the load summary and scorecard refer to the same run. Review rejected rows and every unavailable or partial metric. Spot-check finding IDs, evidence and denominators before sharing `findings.jsonl`, `scorecard.json`, and `report.html`. The dashboard is optional.

## Answers both teammates should be ready to give

- **Wrong dimension versus zero norm.** A dimension mismatch is rejected at load time. A zero vector is stored and measured as a quality defect.
- **Exact versus near duplicates.** Exact detection groups equal normalized text. Near detection compares cosine similarity within a collection. A copied vector can qualify for both.
- **Age versus source staleness.** An old timestamp measures age. A verified source deletion or comparable version mismatch establishes staleness.
- **Exposure versus unauthorized access.** A retrieval log can show that a flagged record was returned. Authorization also requires the applicable access policy.
- **Behavior scoring.** Only earlier UTC days contribute to the reference. Services use their own history. Operation shares require 20 events on the scored and reference days. Rank by the largest daily score, then flagged days and exposure count.
- **Unused data.** Zero observed returns supports a finding only for an eligible record in a sufficiently covered window. With missing coverage, say the check is unavailable.
- **Live change.** Find the affected rule in `metrics.yaml` or its implementation, make the requested change in a demo copy, and rerun the relevant test or check. Keep the submitted frozen policy and held-out results intact.
