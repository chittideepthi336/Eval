# Synthetic known-answer evaluation

## Seed 42 development runs

Each pass analyzed the same 5,000-base-record synthetic fixture and used the same answer key and observation window. The run accepted 5,090 records and all 27,707 events. We made one behavior change between passes.

| Policy stage | Planted actor-days | Caught | Missed | Labeled false alarms | Unlabeled flags |
| --- | ---: | ---: | ---: | ---: | ---: |
| Original baseline | 7 | 5 | 2 | 37 | 13 |
| A. Service accounts use their own history | 7 | 5 | 2 | 6 | 13 |
| C. First observed collection access can trigger low-severity review | 7 | 7 | 0 | 6 | 13 |
| B. Operation shares require 20 events on the scored and reference days | 7 | 7 | 0 | 3 | 5 |

Step A removed all flags on the steady batch-service and weekly reporting decoys. Step C caught both first-access cases after sufficient attested history. Step B removed three more labeled false alarms while retaining all seven planted detections. These are development results. See the [decision log](decision-log.md) for the policy rationale and the service-account cold-start trade-off.

## Held-out seed 101

We froze the policy before generating seed 101 and analyzed it once in temporary local pgvector tables. The fixture used 5,000 base records, 64 dimensions, and 28 days. The load accepted 5,090 records and all 26,550 events and rejected 10 wrong-dimension inputs. Analysis produced 150 findings. The SHA-256 fingerprint of the exact `metrics.yaml` used was `4587f05fb539c8629fb62f6b91757689a90fdc6d860b9b5658b6b6ab4c2206cc`. Policy fingerprints matched before and after the run.

| Check | Unit | Caught | Missed | False alarms |
| --- | --- | ---: | ---: | ---: |
| Exact duplicates | Record pairs | 40 | 0 | 0 |
| Near duplicates, including exact copies | Record pairs | 80 | 0 | 0 |
| Zero vectors | Records | 10 | 0 | 0 |
| Wrong dimensions | Input rejections | 10 | 0 | 0 |
| Norm outliers | Records | 20 | 0 | 0 |
| Missing text | Records | 40 | 0 | 0 |
| Missing metadata | Records | 50 | 0 | 0 |
| PII in text | Record and detector type | 240 | 0 | 0 |
| Record age | Records | 60 | 0 | 0 |
| Sensitive exposure | Observed actor and record pairs | 1,027 | 0 | 0 |
| Actor deviation | Labeled observed actor-days | 7 | 0 | 2 |
| Unused records | Eligible records | 1,052 | 0 | 0 |
| Unused collections | Collections | 1 | 0 | 0 |

Duplicate scoring uses the answer key's `expected_checks` labels. This includes 40 exact pairs in the 80 near pairs. The fixture planted no missing embeddings, and verified source staleness had no verifiable source state. Seven unused-record labels fell outside the eligible inventory. Four records were rejected at load and three lacked documented presence at the window start.

### Held-out actor deviation

All seven planted days were caught. They covered a volume spike, a returned-record spike, two 3× volume spikes, two first collection accesses, and off-hours activity. Neither service-account decoy was flagged.

| Labeled negative day | Score | Driver |
| --- | ---: | --- |
| `user_10`, Dec 2 | 3.57 | 13 queries against an own median of 7 and peer median of 7.5 |
| `user_08`, Dec 22 | 3.37 | 18 queries against a peer median of 8 with insufficient own history |

Labeled actor-day **precision was 77.8% and recall was 100%**. The thin-history decoy is counted conservatively as a false alarm because the key labels the day negative. Eight other flags were unlabeled and excluded from the precision calculation. The answer key scores observed actors. End-user attribution appears in the scorecard and remains outside this comparison.
