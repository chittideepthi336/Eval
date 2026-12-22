# Team A decision log — draft

- The full assessment makes data quality, governance and usage behavior mandatory. The earlier SQL-editor dashboard plan is superseded. A CLI or plain HTML report fulfills the required presentation format.
- Implement a small number of metrics with explicit formulas, evidence and known-answer cases before adding optional operational checks.
- Use the supplied access log as the behavioral source for the walkthrough. Do not treat `pg_stat_statements` as a per-request or end-user audit trail.
- Distinguish database/service actors from end users. End-user attribution requires an application-supplied field.
- Use an adapter between input files/database access and metric calculations so a new dataset in the same format runs without code changes.
- Exact duplicate text is the first duplication metric. Near-duplicate vector detection remains a candidate because its threshold and scale cost require more analysis.
- The dataset and log format have not been provided. Field mappings, thresholds tied to source policy, measured results, false alarms and individual time spent remain pending.
- ASSUMPTION: until those files arrive, the loader accepts the master brief's canonical JSONL fields and optional explicit YAML field mapping. The smoke fixture is only an integration check. A later load supersedes matching IDs, so previous runs with colliding IDs are not preserved for re-analysis.
- On the local pgvector 1.0.0 container, ten wrong-dimension inserts into `vector(3)` all failed. Ten zero vectors were stored but excluded from an HNSW cosine index scan. We kept a mixed-dimension `vector` storage column and made the loader reject declared-dimension mismatches; zero vectors remain stored for analysis.
- The master brief originally said the instructor directed the team to use only synthetic data. The supplied assessment instead refers to provided data and a new walkthrough dataset. We corrected the brief and will keep synthetic data as known-answer test material unless the instructor clarifies otherwise.
- The master brief originally treated record age as proof of source staleness and used future actor-days in a leave-one-out baseline. We changed these to a separate age policy and chronological historical baseline.
- The master brief's eight planned checks are conditional on the fields available in the supplied files. A skipped check will state its missing-input reason.
- Proposed work split: Rahul handles loading and data quality/governance, Deepti handles log analysis and actor baselines. Both review definitions, outputs, evaluation and roadmap. Confirm this division with Deepti before treating it as assigned.
- AI assisted with planning, feature documentation lookup and drafting. Team A must verify code behavior, metric results and every stated database capability before submission.
