"""Render the assessment's JSON outputs as a small, escaped HTML report."""

import html
import json
from collections import Counter
from pathlib import Path

from .inputs import InputError


def _cell(value):
    return html.escape(str(value), quote=True)


def render(source: Path, target: Path) -> dict:
    findings_path, scorecard_path = source / "findings.jsonl", source / "scorecard.json"
    if not findings_path.is_file() or not scorecard_path.is_file():
        raise InputError("Report needs findings.jsonl and scorecard.json in --in")
    with findings_path.open(encoding="utf-8") as stream:
        findings = [json.loads(line) for line in stream if line.strip()]
    score = json.loads(scorecard_path.read_text(encoding="utf-8"))
    if target.resolve() in {findings_path.resolve(), scorecard_path.resolve()}:
        raise InputError("Report output cannot replace an input file")
    counts = Counter(item["area"] for item in findings)
    parts = ["<!doctype html><html lang='en'><meta charset='utf-8'>",
             "<title>Vector database assessment</title>",
             "<style>body{font:16px system-ui;max-width:1100px;margin:2rem auto;padding:0 1rem}"
             "table{border-collapse:collapse;width:100%;margin:1rem 0}th,td{border:1px solid #bbb;padding:.4rem;text-align:left;vertical-align:top}"
             "th{background:#eee}small{color:#555}</style>",
             "<h1>Vector database assessment</h1>",
             f"<p>Run {_cell(score['run_id'])} · {_cell(len(findings))} findings · "
             f"data quality {_cell(counts['data_quality'])}, governance {_cell(counts['governance'])}, "
             f"usage {_cell(counts['usage_behavior'])}</p>",
             "<h2>Collections</h2><table><tr><th>Collection</th><th>Records</th><th>Missing text</th>"
             "<th>Exact duplicates</th><th>Near duplicates</th><th>PII matches</th></tr>"]
    for name, item in score["collections"].items():
        metrics = item["metrics"]
        def count(key):
            return metrics.get(key, {}).get("count", "Unavailable")
        parts.append("<tr>" + "".join(f"<td>{_cell(value)}</td>" for value in (
            name, item["record_count"], count("missing_text"),
            count("exact_duplicates"), count("near_duplicates"),
            count("pii_in_text"))) + "</tr>")
    parts.append("</table><h2>Actor risk ranking</h2><table><tr><th>Actor</th><th>Score</th><th>Reasons</th></tr>")
    for actor in score.get("actor_risk_ranking", [])[:20]:
        parts.append("<tr>" + "".join(f"<td>{_cell(value)}</td>" for value in (
            actor.get("actor"), actor.get("risk_score"), "; ".join(actor.get("reasons", [])))) + "</tr>")
    parts.append("</table><h2>Findings</h2><table><tr><th>Area</th><th>Check</th><th>Entity</th>"
                 "<th>Severity</th><th>Explanation</th></tr>")
    for item in findings[:40]:
        parts.append("<tr>" + "".join(f"<td>{_cell(value)}</td>" for value in (
            item["area"], item["check"], item["entity_id"], item["severity"],
            item["explanation"])) + "</tr>")
    parts.append(f"</table><small>Showing {_cell(min(40, len(findings)))} of {_cell(len(findings))} findings. "
                 "Use findings.jsonl for the complete evidence.</small></html>")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(parts), encoding="utf-8")
    return {"report_path": str(target), "findings": len(findings)}
