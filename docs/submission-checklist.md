# Team A submission checklist

| Deliverable | Status |
| --- | --- |
| Source and five-command README | Published checkout verified on a separate local pgvector instance. |
| Ranked metrics catalog | All eight frozen checks documented. |
| Synthetic findings, scorecard, and report | Generate from the seed 42 known-answer fixture; run unseen same-format files during the walkthrough when supplied. See the [input walkthrough](walkthrough.md#run-the-instructors-files). |
| Known-answer evaluation | Seed 42 development results and seed 101 held-out results recorded. |
| Portability roadmap | Ready for review in the page-capped export. |
| Decision log | Design choices and corrections recorded. Confirm actual individual contributions. |
| AI-use disclosure | Prepared. |
| Individual time record | Rahul and Deepti must enter and confirm actual hours. |

## Technical rehearsal completed

A fresh GitHub checkout installed the documented dependencies and ran on a separate local PostgreSQL/pgvector instance. The standard synthetic load accepted 5,090 records and 27,707 events with 10 rejections. A differently shaped synthetic JSONL fixture mapped renamed fields and accepted 1,090 records and 19,913 events with 10 rejections. Both produced findings, a scorecard, and HTML. Output checks verified the required finding fields, unique finding IDs, run ID agreement, and reported collection-rate arithmetic. The alternate log's missing returned IDs correctly made record-level exposure and unused-record rates unavailable.

## Final handoff

1. Generate and inspect seed 42 known-answer outputs. Keep seed 101 held out until the policy is frozen, and use the unseen walkthrough files for compatibility practice.
2. Confirm individual contributions and time entries. Review the roadmap and decision-log exports.
3. Rehearse the [pitch and walkthrough](walkthrough.md) together, including unfamiliar inputs and a small live change.
