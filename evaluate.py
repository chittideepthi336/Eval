"""Compare data-quality and PII detections with a generated answer key."""

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

import numpy as np
import yaml

from vdbanalytics.governance import _matched_types, compile_detectors


def evaluate(data: Path, analysis: Path):
    key = json.loads((data / "answer_key.json").read_text(encoding="utf-8"))
    score = json.loads((analysis / "scorecard.json").read_text(encoding="utf-8"))
    specs = yaml.safe_load(Path("metrics.yaml").read_text(encoding="utf-8"))["metrics"]
    all_rows = [json.loads(line) for line in (data / "records.jsonl").open(encoding="utf-8")]
    rejected = [json.loads(line) for line in (analysis / "rejected.jsonl").open(encoding="utf-8")]
    rejected_lines = {r["source_line"] for r in rejected if r["input_kind"] == "records"}
    rows = [r for line, r in enumerate(all_rows, 1) if line not in rejected_lines]
    by_collection = defaultdict(list)
    for row in rows:
        by_collection[row["collection"]].append(row)
    predicted = defaultdict(set)
    per_collection = defaultdict(lambda: defaultdict(set))

    def mark(check, row):
        rid = row["record_id"]
        predicted[check].add(rid)
        per_collection[row["collection"]][check].add(rid)

    detectors = compile_detectors(specs["pii_in_text"])
    minimum = specs["pii_in_text"]["threshold"]["min_matches_per_record_per_type_inclusive"]
    norm_policy = specs["broken_vectors"]["threshold"]["norm_outlier"]
    cutoff = specs["duplicates"]["checks"]["near_vector"]["threshold"]["cosine_min_inclusive"]
    for collection, group in by_collection.items():
        texts = defaultdict(list)
        comparable = []
        for row in group:
            text = row["text"]
            if not text or not text.strip():
                mark("missing_text", row)
            else:
                texts[" ".join(text.lower().split())].append(row)
                for kind in _matched_types(text, detectors, minimum):
                    mark("pii_" + kind, row)
                    mark("pii_in_text", row)
            if not row.get("metadata"):
                mark("missing_metadata", row)
            vector = row.get("embedding")
            if vector is not None:
                norm = float(np.linalg.norm(np.asarray(vector, dtype=np.float32).astype(np.float64)))
                if norm == 0:
                    mark("vector_zero_norm", row)
                else:
                    comparable.append((row, norm))
        for copies in texts.values():
            for row in sorted(copies, key=lambda r: r["record_id"])[1:]:
                mark("exact_duplicates", row)
        if len(comparable) >= norm_policy["min_vectors"]:
            center = median(norm for _, norm in comparable)
            mad = median(abs(norm - center) for _, norm in comparable)
            scale = max(mad, norm_policy["mad_floor_absolute"],
                        norm_policy["mad_floor_fraction_of_median"] * center)
            for row, norm in comparable:
                if abs(norm_policy["robust_z_factor"] * (norm - center) / scale) >= norm_policy["robust_z_abs_min_inclusive"]:
                    mark("vector_norm_outlier", row)
        # Blocked exact comparison keeps memory bounded; this fixture is below the configured cap.
        for start in range(0, len(comparable), 128):
            left = comparable[start:start + 128]
            a = np.asarray([r["embedding"] for r, _ in left], dtype=np.float32).astype(np.float64)
            b = np.asarray([r["embedding"] for r, _ in comparable[start:]], dtype=np.float32).astype(np.float64)
            a /= np.linalg.norm(a, axis=1, keepdims=True)
            b /= np.linalg.norm(b, axis=1, keepdims=True)
            sims = a @ b.T
            for i, j in zip(*np.nonzero(sims >= cutoff)):
                if start + i >= start + j:
                    continue
                mark("near_duplicates", left[i][0])
                mark("near_duplicates", comparable[start + j][0])

    for line in rejected:
        if line["input_kind"] == "records" and line["reason"].startswith("embedding dimension mismatch:"):
            predicted["wrong_dimension"].add(all_rows[line["source_line"] - 1]["record_id"])

    checks = {
        "missing_text": {"empty_text", "null_text", "whitespace_text"},
        "missing_metadata": {"null_metadata", "empty_metadata"},
        "exact_duplicates": {"identical", "case_whitespace_variant"},
        "near_duplicates": {"near_dup_0_995", "near_dup_0_985", "identical", "case_whitespace_variant"},
        "vector_zero_norm": {"zero_vector"},
        "vector_norm_outlier": {"norm_outlier_obvious", "norm_outlier_subtle"},
        "wrong_dimension": {"wrong_dimension"},
        "pii_email": {"email"}, "pii_phone": {"phone"},
        "pii_aadhaar": {"aadhaar"}, "pii_pan": {"pan"},
        "pii_payment_card": {"card"},
    }
    for collection, item in score["collections"].items():
        for check in ("missing_text", "missing_metadata", "exact_duplicates", "near_duplicates",
                      "vector_zero_norm", "vector_norm_outlier", "pii_in_text"):
            actual = item["metrics"][check]["count"]
            measured = len(per_collection[collection][check])
            if actual != measured:
                raise ValueError(f"Scorecard disagrees with record detections: {collection}/{check}: {actual} vs {measured}")
    if score["load_rejections"]["wrong_dimension"] != len(predicted["wrong_dimension"]):
        raise ValueError("Scorecard and loader disagree on wrong-dimension count")

    results = []
    for check, labels in checks.items():
        truth = {issue["record_id"] for issue in key["record_issues"] if issue["subtype"] in labels}
        if check == "near_duplicates":
            truth |= {issue["partner_record_id"] for issue in key["record_issues"]
                      if issue["subtype"] in labels}
        truth.discard(None)
        found = predicted[check]
        caught = len(truth & found)
        missed = len(truth - found)
        false = len(found - truth)
        results.append((check, len(truth), caught, missed, false))
    return results, score["run_id"], key["meta"]["n_events"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, default=Path("data/standard_seed42"))
    parser.add_argument("--analysis", type=Path, default=Path("out/standard_seed42"))
    parser.add_argument("--out", type=Path, default=Path("out/standard_seed42/data-quality-evaluation.md"))
    args = parser.parse_args()
    rows, run_id, events = evaluate(args.data, args.analysis)
    lines = ["# Synthetic known-answer evaluation", "",
             f"Run `{run_id}`; {events:,} generated access events. Predictions are checked against the loaded scorecard counts.",
             "", "| Check | Planted | Caught | Missed | False alarms |", "| --- | ---: | ---: | ---: | ---: |"]
    lines += [f"| {name} | {planted} | {caught} | {missed} | {false} |"
              for name, planted, caught, missed, false in rows]
    lines += ["", "A near-duplicate case counts both records in each qualifying pair, including exact copies. Exact duplicates count the copied record. Wrong-dimension cases come from loader rejections. The other record detections are recomputed from stored-eligible input and cross-checked against scorecard totals. This is a synthetic fixture, not assigned data.", ""]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(lines), encoding="utf-8")
    print(f"Wrote {args.out}")


if __name__ == "__main__":
    main()
