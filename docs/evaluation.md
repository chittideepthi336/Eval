# Synthetic known-answer evaluation

Run `53432be7d8dc468bab527ee9531076da`; 27,707 generated access events. Predictions are checked against the loaded scorecard counts.

| Check | Planted | Caught | Missed | False alarms |
| --- | ---: | ---: | ---: | ---: |
| missing_text | 40 | 40 | 0 | 0 |
| missing_metadata | 50 | 50 | 0 | 0 |
| exact_duplicates | 40 | 40 | 0 | 0 |
| near_duplicates | 160 | 160 | 0 | 0 |
| vector_zero_norm | 10 | 10 | 0 | 0 |
| vector_norm_outlier | 20 | 20 | 0 | 0 |
| wrong_dimension | 10 | 10 | 0 | 0 |
| pii_email | 60 | 60 | 0 | 0 |
| pii_phone | 60 | 60 | 0 | 0 |
| pii_aadhaar | 40 | 40 | 0 | 0 |
| pii_pan | 40 | 40 | 0 | 0 |
| pii_payment_card | 40 | 40 | 0 | 0 |

A near-duplicate case counts both records in each qualifying pair, including exact copies. Exact duplicates count the copied record. Wrong-dimension cases come from loader rejections. The other record detections are recomputed from stored-eligible input and cross-checked against scorecard totals. This is a synthetic fixture, not assigned data.
