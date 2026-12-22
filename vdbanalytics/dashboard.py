"""Build a standalone HTML dashboard from analysis outputs."""

from __future__ import annotations

import json
import os
from collections import Counter
from html import escape
from pathlib import Path
from urllib.parse import quote

from .inputs import InputError


def _text(value) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, float):
        return f"{value:,.2f}"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def _h(value) -> str:
    return escape(_text(value), quote=True)


def _label(value) -> str:
    return str(value).replace("_", " ").replace(".", " · ").title()


def _details(value, label="Details") -> str:
    body = escape(json.dumps(value, indent=2, ensure_ascii=False), quote=True)
    return f"<details><summary>{escape(label)}</summary><pre>{body}</pre></details>"


def _metric_row(name, metric) -> str:
    if not isinstance(metric, dict):
        return f"<tr><th>{_h(_label(name))}</th><td colspan='4'>{_h(metric)}</td></tr>"
    status = metric.get("status") or ("available" if metric.get("value") is not None else "unavailable")
    value = metric.get("value")
    display = "Unavailable" if value is None else f"{_text(value)} {_text(metric.get('unit', ''))}"
    count = metric.get("count")
    denominator = metric.get("denominator")
    fraction = "—" if count is None else f"{_text(count)} / {_text(denominator)}"
    reason = metric.get("reason") or ""
    return (f"<tr><th>{_h(_label(name))}</th><td>{_h(display)}</td>"
            f"<td>{_h(fraction)}</td><td>{_h(status)}{('<br><small>' + _h(reason) + '</small>') if reason else ''}</td>"
            f"<td>{_details(metric)}</td></tr>")


def _table(headers, rows, *, table_id="") -> str:
    heading = "".join(f"<th>{_h(label)}</th>" for label in headers)
    return (f"<div class='table-wrap'><table{(' id=' + chr(39) + table_id + chr(39)) if table_id else ''}>"
            f"<thead><tr>{heading}</tr></thead><tbody>{''.join(rows)}</tbody></table></div>")


def _collection_sections(collections) -> str:
    blocks = []
    for name, collection in sorted(collections.items()):
        metrics = collection.get("metrics", {})
        metric_rows = [_metric_row(key, value) for key, value in metrics.items()]
        usage_rows = []
        for day in collection.get("usage_behavior", []):
            usage_rows.append(
                f"<tr><td>{_h(day.get('date'))}</td><td>{_h(day.get('event_count'))}</td>"
                f"<td>{_h(day.get('distinct_actor_count'))}</td><td>{_h(day.get('status'))}</td>"
                f"<td>{_details(day)}</td></tr>"
            )
        usage = (_table(["Date", "Events", "Actors", "Status", "Daily details"], usage_rows)
                 if usage_rows else "<p class='muted'>No daily collection activity in this output.</p>")
        blocks.append(
            f"<details class='collection-card'><summary><strong>{_h(name)}</strong>"
            f"<span>{_h(collection.get('record_count', 0))} records · {len(metrics)} metrics</span></summary>"
            f"<h3>Metrics</h3>{_table(['Metric', 'Value', 'Count / base', 'Status', 'Details'], metric_rows)}"
            f"<h3>Daily usage</h3>{usage}</details>"
        )
    return "".join(blocks) or "<p class='muted'>No collections in this analysis.</p>"


def _actor_sections(scorecard) -> str:
    ranking = scorecard.get("actor_risk_ranking", [])
    rows = []
    for index, actor in enumerate(ranking, 1):
        reasons = actor.get("reasons") or []
        rows.append(
            f"<tr><td>{index}</td><th>{_h(actor.get('actor'))}</th>"
            f"<td>{_h(actor.get('attribution'))}</td><td>{_h(actor.get('risk_score'))}</td>"
            f"<td>{_h(actor.get('severity'))}</td><td>{_h(actor.get('confidence'))}</td>"
            f"<td>{_h('; '.join(map(str, reasons)))}</td><td>{_details(actor)}</td></tr>"
        )
    ranked = _table(["Rank", "Actor", "Attribution", "Score", "Severity", "Confidence", "Reasons", "Details"], rows)
    usage = scorecard.get("usage_behavior", {})
    days = []
    for day in usage.get("actor_days", []):
        days.append(
            f"<tr data-actor='{_h(day.get('actor', ''))}'><th>{_h(day.get('actor'))}</th>"
            f"<td>{_h(day.get('date'))}</td><td>{_h(day.get('score'))}</td>"
            f"<td>{_h(day.get('status'))}</td><td>{_h('; '.join(map(str, day.get('reasons') or [])))}</td>"
            f"<td>{_details(day)}</td></tr>"
        )
    unranked = usage.get("unranked_actors", [])
    unranked_html = _details(unranked, f"Unranked actors ({len(unranked)})") if unranked else ""
    return (f"<h3>Risk ranking</h3>{ranked}<p class='muted'>The ranking reflects the configured score. Review its reasons and baseline support before acting on it.</p>"
            f"{unranked_html}<h3>Actor-day analysis</h3>"
            f"<label class='control'>Filter actor <input id='actor-search' type='search' placeholder='Actor name'></label>"
            f"<span class='muted' id='actor-count'></span>"
            f"{_table(['Actor', 'Date', 'Score', 'Status', 'Reasons', 'Feature details'], days, table_id='actor-days')}")


def _finding_section(findings) -> str:
    rows = []
    for item in findings:
        area = item.get("area", "")
        severity = item.get("severity", "")
        rows.append(
            f"<tr data-area='{_h(area)}' data-severity='{_h(severity)}'>"
            f"<td>{_h(item.get('finding_id'))}</td><td>{_h(_label(area))}</td>"
            f"<td><span class='badge {_h(severity)}'>{_h(severity)}</span></td>"
            f"<td>{_h(_label(item.get('check', '')))}</td>"
            f"<td>{_h(item.get('entity_type'))}: {_h(item.get('entity_id'))}</td>"
            f"<td>{_h(item.get('observed_value'))}</td><td>{_h(item.get('expected_value'))}</td>"
            f"<td>{_h(item.get('explanation'))}</td>"
            f"<td>{_details({'confidence': item.get('confidence'), 'evidence': item.get('evidence')}, 'Evidence')}</td></tr>"
        )
    return ("<div class='controls'>"
            "<label class='control'>Search <input id='finding-search' type='search' placeholder='Check, entity or explanation'></label>"
            "<label class='control'>Area <select id='area-filter'><option value=''>All areas</option><option value='data_quality'>Data quality</option><option value='governance'>Governance</option><option value='usage_behavior'>Usage behavior</option></select></label>"
            "<label class='control'>Severity <select id='severity-filter'><option value=''>All severities</option><option value='low'>Low</option><option value='medium'>Medium</option><option value='high'>High</option></select></label>"
            "<span class='muted' id='finding-count'></span></div>"
            + _table(["ID", "Area", "Severity", "Check", "Entity", "Observed", "Expected", "Explanation", "Evidence"], rows, table_id="findings"))


def _governance_section(scorecard) -> str:
    governance = scorecard.get("governance", {})
    exposure = governance.get("sensitive_exposure", {})
    rows = [_metric_row("sensitive_exposure", exposure)]
    actor_rows = []
    for item in exposure.get("actors", []):
        actor_rows.append(
            f"<tr><th>{_h(item.get('actor'))}</th><td>{_h(item.get('attribution'))}</td>"
            f"<td>{_h(item.get('count'))}</td><td>{_h(item.get('denominator'))}</td>"
            f"<td>{_h(item.get('value'))}</td><td>{_details(item)}</td></tr>"
        )
    return (f"<p>Assessment time: <strong>{_h(governance.get('assessment_as_of'))}</strong></p>"
            f"{_table(['Measure', 'Value', 'Count / base', 'Status', 'Details'], rows)}"
            f"<h3>Exposure by actor</h3>"
            f"{_table(['Actor', 'Attribution', 'Count', 'Base', 'Value', 'Details'], actor_rows)}"
            f"<h3>Observed log</h3>{_details(governance.get('observed_log', {}), 'View log coverage')}")


def _coverage_section(scorecard) -> str:
    usage = scorecard.get("usage_behavior", {})
    unused = usage.get("unused", {})
    unused_rows = [_metric_row(name, metric) for name, metric in unused.items()]
    unavailable = scorecard.get("unavailable_metrics", {})
    unavailable_rows = [f"<tr><th>{_h(_label(name))}</th><td>{_h(reason)}</td></tr>"
                        for name, reason in unavailable.items()]
    return (f"<h3>Unused data</h3>{_table(['Level', 'Value', 'Count / base', 'Status', 'Details'], unused_rows)}"
            f"<h3>Coverage and limitations</h3>{_details(usage.get('coverage', {}), 'View coverage declaration')}"
            f"<p>Actor deviation status: <strong>{_h(usage.get('actor_deviation_status'))}</strong>"
            f"{(' — ' + _h(usage.get('actor_deviation_reason'))) if usage.get('actor_deviation_reason') else ''}</p>"
            f"<p>Load rejections: <strong>{_h(scorecard.get('load_rejections', {}).get('count', 0))}</strong></p>"
            f"{_details(scorecard.get('load_rejections', {}), 'Rejection breakdown')}"
            f"<h3>Unavailable checks</h3>"
            f"{_table(['Check', 'Reason'], unavailable_rows) if unavailable_rows else '<p class="muted">No unavailable checks listed.</p>'}")


_STYLE = """
:root{color-scheme:dark;font-family:system-ui,-apple-system,Segoe UI,sans-serif;background:#0b1220;color:#e8eef8}
*{box-sizing:border-box}body{margin:0;line-height:1.5}a{color:#83d7df}header{background:linear-gradient(120deg,#132b43,#102038 55%,#173737);padding:2.4rem max(1.2rem,calc((100vw - 1400px)/2));border-bottom:1px solid #345064}header h1{font-size:clamp(1.8rem,3vw,2.8rem);margin:.2rem 0}.eyebrow{color:#8ae3d9;text-transform:uppercase;letter-spacing:.12em;font-size:.77rem;font-weight:700}nav{display:flex;flex-wrap:wrap;gap:1rem;margin-top:1.4rem}nav a{text-decoration:none;font-weight:600}main{max-width:1440px;margin:auto;padding:1.3rem}section{background:#131e30;border:1px solid #2a3c52;border-radius:14px;padding:1.25rem;margin:1.25rem 0;box-shadow:0 8px 24px #0002}h2{margin:.1rem 0 1rem;font-size:1.45rem}h3{margin:1.4rem 0 .7rem;font-size:1.05rem;color:#b7e8ed}.muted,small{color:#a4b5c8}.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:1rem}.stat{background:#1a2b40;border:1px solid #34536b;border-radius:12px;padding:1rem}.stat strong{display:block;font-size:1.65rem;color:#e9faf8}.stat span{color:#aec2d5}.table-wrap{overflow:auto;max-height:620px;border:1px solid #30445b;border-radius:10px}table{width:100%;border-collapse:collapse;font-size:.9rem}thead{position:sticky;top:0;background:#21344b;z-index:1}th,td{text-align:left;vertical-align:top;padding:.65rem .75rem;border-bottom:1px solid #2b3e54;min-width:90px}tbody tr:hover{background:#1b3048}tbody th{font-weight:600}details{margin:.2rem 0}summary{cursor:pointer;color:#90e0e1}pre{white-space:pre-wrap;overflow-wrap:anywhere;max-height:380px;overflow:auto;background:#091525;border:1px solid #294459;border-radius:8px;padding:.8rem;font-size:.78rem}.collection-card{border:1px solid #34536b;border-radius:10px;padding:.7rem 1rem;margin:.8rem 0;background:#18283b}.collection-card>summary{display:flex;justify-content:space-between;gap:1rem;color:#e8eef8}.collection-card>summary span{color:#a8c5d1}.controls{display:flex;flex-wrap:wrap;gap:.8rem;align-items:end;margin-bottom:1rem}.control{display:flex;flex-direction:column;gap:.25rem;color:#bfd0df;font-size:.85rem}input,select{background:#0e1b2c;border:1px solid #426078;border-radius:7px;color:#f0f7ff;padding:.55rem .65rem;min-width:160px}input:focus,select:focus{outline:2px solid #7cd6dc}.badge{display:inline-block;padding:.15rem .48rem;border-radius:99px;text-transform:capitalize;font-weight:700}.badge.high{background:#713a42;color:#ffccd1}.badge.medium{background:#69502b;color:#ffe2a8}.badge.low{background:#27536c;color:#b9e9ff}footer{padding:2rem;text-align:center;color:#9bb0c3}@media print{body{background:white;color:black}header,section{background:white;color:black;box-shadow:none}nav,.controls{display:none}.table-wrap{max-height:none;overflow:visible}}
"""

_SCRIPT = """
const findings=[...document.querySelectorAll('#findings tbody tr')];
const findingSearch=document.getElementById('finding-search');
const areaFilter=document.getElementById('area-filter');
const severityFilter=document.getElementById('severity-filter');
function filterFindings(){
  const query=findingSearch.value.toLowerCase().trim();let visible=0;
  for(const row of findings){const show=(!areaFilter.value||row.dataset.area===areaFilter.value)&&(!severityFilter.value||row.dataset.severity===severityFilter.value)&&(!query||row.textContent.toLowerCase().includes(query));row.hidden=!show;if(show)visible++;}
  document.getElementById('finding-count').textContent=`${visible} of ${findings.length} findings`;
}
for(const input of [findingSearch,areaFilter,severityFilter]) input.addEventListener('input',filterFindings);
filterFindings();
const actorSearch=document.getElementById('actor-search');
const actorRows=[...document.querySelectorAll('#actor-days tbody tr')];
function filterActors(){const query=actorSearch.value.toLowerCase().trim();let visible=0;for(const row of actorRows){const show=row.dataset.actor.toLowerCase().includes(query);row.hidden=!show;if(show)visible++;}document.getElementById('actor-count').textContent=`${visible} of ${actorRows.length} actor-days`;}
actorSearch.addEventListener('input',filterActors);filterActors();
"""


def report(inputs: Path, output: Path) -> dict:
    """Read one analysis directory and write its standalone dashboard."""
    findings_path = inputs / "findings.jsonl"
    scorecard_path = inputs / "scorecard.json"
    if not findings_path.is_file() or not scorecard_path.is_file():
        raise InputError("Analysis directory needs findings.jsonl and scorecard.json.")
    try:
        findings = [json.loads(line) for line in findings_path.read_text(encoding="utf-8").splitlines()
                    if line.strip()]
        scorecard = json.loads(scorecard_path.read_text(encoding="utf-8"))
    except (ValueError, UnicodeError) as exc:
        raise InputError("Analysis outputs are not valid UTF-8 JSON.") from exc
    if not isinstance(findings, list) or any(not isinstance(item, dict) for item in findings):
        raise InputError("findings.jsonl must contain JSON objects.")
    if not isinstance(scorecard, dict) or not isinstance(scorecard.get("collections"), dict):
        raise InputError("scorecard.json needs a collections object.")
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.is_symlink() or (output.exists() and not output.is_file()):
        raise InputError("Dashboard output must be a regular file.")
    if any(output.resolve() == path.resolve() for path in (findings_path, scorecard_path)):
        raise InputError("Dashboard output cannot replace an analysis input.")
    totals = Counter(item.get("severity", "unknown") for item in findings)
    areas = Counter(item.get("area", "unknown") for item in findings)
    records = sum(int(c.get("record_count", 0)) for c in scorecard["collections"].values())
    cards = [("Collections", len(scorecard["collections"])), ("Stored records", records),
             ("Findings", len(findings)), ("High severity", totals["high"]),
             ("Ranked actors", len(scorecard.get("actor_risk_ranking", [])))]
    stat_html = "".join(f"<div class='stat'><strong>{_h(value)}</strong><span>{_h(label)}</span></div>"
                        for label, value in cards)
    area_html = " · ".join(f"{_h(_label(name))}: {_h(count)}" for name, count in sorted(areas.items()))
    rel_findings = quote(os.path.relpath(findings_path, output.parent).replace("\\", "/"), safe="/.")
    rel_scorecard = quote(os.path.relpath(scorecard_path, output.parent).replace("\\", "/"), safe="/.")
    html = f"""<!doctype html>
<html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>
<title>Vector analytics dashboard</title><style>{_STYLE}</style></head><body>
<header><div class='eyebrow'>Team A · pgvector analytics</div><h1>Vector data dashboard</h1>
<p>Run {_h(scorecard.get('run_id'))} · Generated {_h(scorecard.get('generated_at'))}</p>
<nav><a href='#overview'>Overview</a><a href='#collections'>Collections</a><a href='#actors'>Actors</a>
<a href='#governance'>Governance</a><a href='#findings-section'>Findings</a><a href='#coverage'>Coverage</a></nav></header>
<main><section id='overview'><h2>Overview</h2><div class='stats'>{stat_html}</div>
<p>{area_html or 'No findings.'}</p><p class='muted'>Read findings with their evidence and coverage. Severity and risk scores follow the configured metric policy.</p></section>
<section id='collections'><h2>Collection scorecards</h2>{_collection_sections(scorecard['collections'])}</section>
<section id='actors'><h2>Actor behavior</h2>{_actor_sections(scorecard)}</section>
<section id='governance'><h2>Governance and exposure</h2>{_governance_section(scorecard)}</section>
<section id='findings-section'><h2>Findings</h2>{_finding_section(findings)}</section>
<section id='coverage'><h2>Coverage and unavailable results</h2>{_coverage_section(scorecard)}</section>
<section><h2>Source files</h2><p><a href='{rel_findings}'>findings.jsonl</a> · <a href='{rel_scorecard}'>scorecard.json</a></p>
<p class='muted'>This page is generated from the two linked analysis outputs. It does not query the database or transmit data.</p></section></main>
<footer>Team A · local analysis dashboard</footer><script>{_SCRIPT}</script></body></html>"""
    output.write_text(html, encoding="utf-8")
    return {"dashboard_path": str(output), "findings": len(findings),
            "collections": len(scorecard["collections"]), "ranked_actors": len(scorecard.get("actor_risk_ranking", []))}
