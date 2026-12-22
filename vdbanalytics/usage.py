"""Chronological actor scoring and log-coverage-aware unused-data checks."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone
from statistics import median

from .inputs import InputError, timestamp
from .results import EVIDENCE_LIMIT, finding, rate


CHECKS = ("actor_deviation", "unused_records_and_collections")
OPERATIONS = ("query", "fetch", "upsert", "delete")
ORDER_FIELDS = ("max_daily_score_desc", "flagged_days_desc",
                "sensitive_exposure_count_desc", "actor_id_asc")


@dataclass(frozen=True)
class LogCoverage:
    start: datetime
    end: datetime
    collection_events_complete: bool
    retrieval_events_complete: bool
    collections_present_at_start: frozenset[str]

    def contains(self, stamp):
        return self.start <= stamp < self.end

    def covers_day(self, day):
        midnight = datetime.combine(day, time.min, timezone.utc)
        return self.start <= midnight and midnight + timedelta(days=1) <= self.end


def read_coverage(path):
    if path is None:
        return None
    try:
        with path.open(encoding="utf-8-sig") as stream:
            obj = json.load(stream)
        start = timestamp(obj["start"], "log coverage start")
        end = timestamp(obj["end"], "log coverage end")
        collection_complete = obj["collection_events_complete"]
        retrieval_complete = obj["retrieval_events_complete"]
        collections = obj["collections_present_at_start"]
        if (start is None or end is None or start >= end or type(collection_complete) is not bool
                or type(retrieval_complete) is not bool or not isinstance(collections, list)
                or any(not isinstance(name, str) or not name.strip() for name in collections)):
            raise ValueError
    except (ValueError, KeyError, TypeError) as exc:
        raise InputError("Invalid log coverage. Supply an ordered UTC window, both completeness "
                         "flags, and collections_present_at_start.") from exc
    return LogCoverage(start, end, collection_complete, retrieval_complete,
                       frozenset(name.strip() for name in collections))


@dataclass
class Day:
    operations: Counter = field(default_factory=Counter)
    hours: Counter = field(default_factory=Counter)
    collections: dict = field(default_factory=dict)
    actor_ids: set = field(default_factory=set)
    actor_types: set = field(default_factory=set)
    returned: int = 0
    missing_returned: int = 0
    evidence: list = field(default_factory=list)

    def add(self, stamp, operation, collection, returned, actor, actor_type, event_id):
        self.operations[operation] += 1
        self.hours[stamp.hour] += 1
        self.collections.setdefault(collection, event_id)
        self.actor_ids.add(actor)
        if actor_type:
            self.actor_types.add(actor_type)
        if operation == "query":
            self.returned += returned or 0
            self.missing_returned += returned is None
        if len(self.evidence) < EVIDENCE_LIMIT:
            self.evidence.append(event_id)

    def features(self):
        n = self.operations.total()
        values = {
            "query_count": self.operations["query"], "active_hour_count": len(self.hours),
            "distinct_collection_count": len(self.collections),
            **{f"operation_share.{op}": self.operations[op] / n for op in OPERATIONS},
        }
        if self.operations["query"] and not self.missing_returned:
            values.update(total_records_returned=self.returned,
                          records_returned_per_query=self.returned / self.operations["query"])
        return values


def _numeric(value, history, floor, params, direction):
    center = median(history)
    mad = median(abs(previous - center) for previous in history)
    scale = max(mad, floor, params["median_floor_fraction"] * abs(center))
    z = params["robust_z_factor"] * (value - center) / scale
    clip = params["contribution_clip"]
    return {"median": center, "mad": mad, "scale_used": scale, "robust_z": z,
            "days": len(history), "score": min(clip["max"], max(
                clip["min"], abs(z) if direction == "absolute" else z))}


def _references(own, peers, policy, field=None, min_events=0):
    def eligible(day):
        values, bucket = day
        return (field is None or field in values) and (
            not min_events or bucket.operations.total() >= min_events
        )

    own = [day for day in own if eligible(day)]
    peers = [(key, day) for key, day in peers if eligible(day)]
    distinct = len({key for key, _ in peers})
    refs = {}
    if len(own) >= policy["min_own_days"]:
        refs["own"] = (own, 0)
    if len(peers) >= policy["min_peer_actor_days"] and distinct >= policy["min_distinct_peers"]:
        refs["peer"] = ([day for _, day in peers], distinct)
    return refs


def _blend(references, weights):
    total = sum(weights[name] for name in references)
    return sum(weights[name] * ref["score"] for name, ref in references.items()) / total


def _daily_score(bucket, day, history, peer_days, spec, coverage):
    params, policy = spec["parameters"], spec["baseline"]
    weights = params["reference_weights"]
    own = [(values, prior) for _, values, prior in history]
    values = bucket.features()
    contributions = {}
    for feature, value in values.items():
        base = feature.split(".", 1)[0]
        min_events = params["min_operation_share_events"] if base == "operation_share" else 0
        if min_events and bucket.operations.total() < min_events:
            continue
        direction = (params["operation_share_direction"] if base == "operation_share"
                     else params["count_direction"])
        refs = {}
        for name, (days, distinct) in _references(own, peer_days, policy, feature, min_events).items():
            refs[name] = {
                **_numeric(value, [prior[feature] for prior, _ in days],
                           params["absolute_mad_floors"][base], params, direction),
                "distinct_peers": distinct,
            }
        if refs:
            contributions[feature] = {"observed": value, "references": refs,
                                      "score": _blend(refs, weights)}

    refs = {}
    for name, (days, distinct) in _references(own, peer_days, policy).items():
        usual = {hour for _, prior in days for hour in prior.hours}
        unusual = {hour: count for hour, count in bucket.hours.items() if hour not in usual}
        share = sum(unusual.values()) / bucket.operations.total()
        raw = share * params["special_features"]["unusual_hour"]["full_share_contribution"]
        clip = params["contribution_clip"]
        refs[name] = {"observed_unusual_share": share, "unusual_hours_utc": sorted(unusual),
                      "usual_hours_utc": sorted(usual), "days": len(days), "distinct_peers": distinct,
                      "score": min(clip["max"], max(clip["min"], raw))}
    if refs:
        contributions["unusual_hour"] = {"references": refs, "score": _blend(refs, weights)}

    if coverage and coverage.collection_events_complete and coverage.covers_day(day):
        covered_days = [prior for prior, _, _ in history if coverage.covers_day(prior)]
        if len(covered_days) >= policy["min_own_days"]:
            visited = {collection for _, _, prior in history for collection in prior.collections}
            new = sorted(bucket.collections.keys() - visited)
            configured = params["special_features"]["first_observed_collection_access"]["score_if_observed"]
            score = min(params["contribution_clip"]["max"], configured) if new else 0
            contributions["first_observed_collection_access"] = {
                "observed": len(new), "new_collections": new,
                "event_ids": [bucket.collections[name] for name in new[:EVIDENCE_LIMIT]],
                "references": {"own": {"days": len(covered_days), "score": score}}, "score": score,
            }

    if not contributions:
        return values, {"status": "unavailable", "reason": "Insufficient earlier actor or peer history.",
                        "score": None, "contributions": {}}
    score = max(c["score"] for c in contributions.values())
    bands = spec["threshold"]["severity_min_inclusive"]
    severity = next((level for level in ("high", "medium", "low") if score >= bands[level]), None)
    confidence = spec["confidence_parameters"]
    own_n = max((c["references"].get("own", {}).get("days", 0)
                 for c in contributions.values()), default=0)
    peer_n = max((c["references"].get("peer", {}).get("days", 0)
                  for c in contributions.values()), default=0)
    # Related volume and operation features should not count as independent agreement.
    families = {
        "query_count": "volume", "total_records_returned": "volume",
        "records_returned_per_query": "volume", "active_hour_count": "hours",
        "unusual_hour": "hours", "distinct_collection_count": "collections",
        "first_observed_collection_access": "collections",
    }
    agreement = {families.get(key, "operation_mix") for key, c in contributions.items()
                 if c["score"] >= bands["low"]}
    base = confidence["own_history_base"] if own_n else confidence["peer_only_base"]
    sample = own_n or peer_n
    level = min(1, base + confidence["history_bonus_max"] * min(
        1, sample / confidence["history_days_for_full_bonus"]
    ) + confidence["agreement_bonus_max"] * min(
        1, len(agreement) / confidence["supporting_features_for_full_bonus"]
    ))
    return values, {"score": score, "severity": severity, "confidence": level,
                    "own_history_days": own_n, "peer_actor_days": peer_n,
                    "supporting_feature_groups": len(agreement), "contributions": contributions}


def _reasons(contributions):
    lines = []
    strongest = sorted(contributions.items(), key=lambda item: (-item[1]["score"], item[0]))
    for name, item in strongest[:3]:
        references = item["references"]
        if name == "first_observed_collection_access":
            detail = f"{item['observed']} new collections after {references['own']['days']} covered days"
            if item["new_collections"]:
                detail += f" ({', '.join(item['new_collections'][:EVIDENCE_LIMIT])})"
        elif name == "unusual_hour":
            detail = ", ".join(
                f"{value['observed_unusual_share']:.0%} of events outside {ref} hours"
                f" ({value['days']} earlier actor-days)" for ref, value in references.items()
            )
        else:
            labels = ", ".join(f"{ref} median {value['median']:.3g} over {value['days']} actor-days"
                               for ref, value in references.items())
            detail = f"{item['observed']:.3g} observed vs {labels}"
        lines.append(f"{name.replace('_', ' ')} ({item['score']:.2f}): {detail}")
    return lines


def _actor_days(days, spec, coverage, exposure, findings, unavailable):
    history, pools, observed_types = defaultdict(list), defaultdict(list), defaultdict(set)
    daily, per_actor = [], defaultdict(list)
    service_accounts = set(spec["parameters"]["service_accounts"])
    for day, buckets in sorted(days.items()):
        pending = []
        for key, bucket in sorted(buckets.items()):
            view, actor = key
            types = observed_types[key]
            types.update(bucket.actor_types)
            actor_type = ("user" if view == "end_user" else next(iter(types)) if len(types) == 1
                          else "service" if not types and actor in service_accounts else "unknown")
            group = (view, actor_type)
            if unavailable:
                values, info = bucket.features(), {"score": None, "contributions": {},
                                                  "status": "unavailable", "reason": unavailable}
            else:
                peers = [] if actor_type == "service" else [
                    (other, prior) for other, prior in pools[group] if other != key
                ]
                values, info = _daily_score(bucket, day, history[key], peers, spec, coverage)
            reasons = _reasons(info["contributions"])
            entry = {"actor": actor, "attribution": view, "actor_type": actor_type,
                     "date": day.isoformat(), "features": values, "reasons": reasons, **info}
            daily.append(entry)
            per_actor[key].append(entry)
            pending.append((key, group, values, bucket))
            if info.get("severity"):
                first = info["contributions"].get("first_observed_collection_access", {})
                evidence = list(dict.fromkeys(first.get("event_ids", []) + bucket.evidence))
                finding(findings, actor, "actor_deviation", info["score"],
                        f"Daily score below {spec['threshold']['severity_min_inclusive']['low']:g}",
                        info["severity"], evidence[:EVIDENCE_LIMIT],
                        f"{day.isoformat()} UTC, {view.replace('_', ' ')}. " + ". ".join(reasons),
                        info["confidence"], area="usage_behavior", entity_type="actor")
        # Publish a day's observations only after every actor on that date has been scored.
        for key, group, values, bucket in pending:
            history[key].append((day, values, bucket))
            pools[group].append((key, (values, bucket)))

    exposures = {}
    for row in exposure.get("actors", []):
        count = row["count"] + row["partial_exposure_events"]
        exposures[(row["attribution"], row["actor"])] = count if count or row["denominator"] else None

    ranked, unranked = [], []
    for (view, actor), rows in sorted(per_actor.items()):
        scored = [row for row in rows if row["score"] is not None]
        worst = max(scored, key=lambda row: row["score"], default=None)
        flagged = sum(row.get("severity") is not None for row in scored)
        exposure_count = exposures.get((view, actor))
        risk = worst["score"] if worst else None
        entry = {"actor": actor, "attribution": view, "risk_score": risk,
                 "actor_type": rows[-1]["actor_type"], "scored_days": len(scored),
                 "unscored_days": len(rows) - len(scored),
                 "components": {"max_daily_score": risk, "flagged_days": flagged if scored else None,
                                "sensitive_exposure_count": exposure_count},
                 "reasons": worst["reasons"] if worst else [rows[-1]["reason"]]}
        if worst:
            entry.update(max_score_date=worst["date"], confidence=worst["confidence"],
                         severity=worst["severity"])
            ranked.append(entry)
        else:
            unranked.append(entry)

    def ranking_key(row):
        components = row["components"]
        exposure_count = components["sensitive_exposure_count"]
        keys = {"max_daily_score_desc": -row["risk_score"],
                "flagged_days_desc": -components["flagged_days"],
                "sensitive_exposure_count_desc": -(exposure_count if exposure_count is not None else -1),
                "actor_id_asc": row["actor"]}
        order = spec["parameters"]["risk_ranking"]["tie_break_order"]
        return (*[keys[key] for key in order], row["attribution"])

    ranked.sort(key=ranking_key)
    return daily, ranked, unranked


def _collection_context(rows, spec, coverage, unavailable):
    params = spec["parameters"]
    minimum = spec["baseline"]["min_own_days"]
    context = params["collection_context"]
    history, output = [], []
    for day, bucket in sorted(rows.items()):
        events = bucket.operations.total()
        values = {"event_count": events, "distinct_actor_count": len(bucket.actor_ids),
                  **{f"operation_share.{op}": bucket.operations[op] / events for op in OPERATIONS}}
        comparisons = {}
        if not unavailable and len(history) >= minimum:
            for key, value in values.items():
                floor = (params["absolute_mad_floors"]["operation_share"] if "." in key
                         else context[f"{key}_mad_floor"])
                direction = params["operation_share_direction"] if "." in key else params["count_direction"]
                comparisons[key] = _numeric(value, [vals[key] for vals in history], floor, params,
                                            direction)
        first = None
        if coverage and coverage.collection_events_complete and coverage.covers_day(day):
            start_day = coverage.start.date()
            if not coverage.covers_day(start_day):
                start_day += timedelta(days=1)
            if (day - start_day).days >= minimum:
                first = not history
        entry = {"date": day.isoformat(), **values, "comparisons": comparisons,
                 "first_observed_access": first,
                 "first_observed_access_evidence": bucket.evidence if first else [],
                 "earlier_days": len(history)}
        if not comparisons:
            entry.update(status="unavailable", reason=unavailable or "Insufficient prior collection days.")
        output.append(entry)
        history.append(values)
    return output


def _unused(conn, run_id, collections, settings, coverage, blocked, observed, returned, bad_ids, findings):
    per_collection = defaultdict(Counter)
    samples = defaultdict(list)
    present = coverage.collections_present_at_start if coverage else frozenset()
    with conn.cursor(name="usage_inventory") as cursor:
        cursor.execute(
            "SELECT collection_id, record_id, created_at FROM records "
            "WHERE load_id = %s ORDER BY collection_id, record_id", (run_id,),
        )
        for collection, record_id, created in cursor:
            stats = per_collection[collection]
            stats["loaded"] += 1
            has_use = record_id in returned[collection]
            stats["observed_returned"] += has_use
            if coverage and collection in present and created is not None and created <= coverage.start:
                stats["eligible"] += 1
                if not has_use:
                    stats["unused"] += 1
                    if len(samples[collection]) < EVIDENCE_LIMIT:
                        samples[collection].append(record_id)

    col_count = col_n = record_count = record_n = 0
    col_covered = record_covered = 0
    severity = settings["severity"]["default"]
    col_unit = "% of eligible collections"
    for collection, data in collections.items():
        stats = per_collection[collection]
        col_reason = blocked
        if coverage and col_reason is None:
            if not coverage.collection_events_complete:
                col_reason = "Collection event coverage is not attested."
            elif collection not in present:
                col_reason = "Collection presence at the window start is unverified."
        rec_reason = blocked
        if coverage and rec_reason is None:
            if not coverage.retrieval_events_complete:
                rec_reason = "Retrieval event coverage is not attested."
            elif collection not in present or not stats["eligible"]:
                rec_reason = "No records have documented presence at the window start."
            elif bad_ids[collection]:
                rec_reason = "Some in-window retrievals lack complete returned record IDs."
        n = int(col_reason is None)
        count = int(observed[collection] == settings["threshold"]["observed_access_count"]) if n else None
        rec_n = stats["eligible"]
        rec_count = stats["unused"] if rec_reason is None else None
        data["metrics"]["unused_collection"] = {
            **rate(count, n, col_reason, unit=col_unit), "observed_events": observed[collection],
        }
        data["metrics"]["unused_records"] = {
            **rate(rec_count, rec_n, rec_reason),
            "observed_returned_records": stats["observed_returned"],
            "records_without_observed_returns": stats["loaded"] - stats["observed_returned"],
            "records_without_confirmed_presence": stats["loaded"] - rec_n,
            "retrievals_with_incomplete_ids": bad_ids[collection],
        }
        window = f"{coverage.start.isoformat()} to {coverage.end.isoformat()} (end exclusive)" if coverage else ""
        if count:
            finding(findings, collection, "unused_collection", observed[collection], "At least one event",
                    severity, [collection], f"Zero events for this eligible collection during {window}.",
                    area="usage_behavior")
        if rec_count:
            finding(findings, collection, "unused_records", rec_count, 0, severity, samples[collection],
                    f"{rec_count} of {rec_n} eligible records had zero observed returns during {window}.",
                    area="usage_behavior")
        if n:
            col_count += count
            col_n += 1
            col_covered += 1
        if rec_reason is None:
            record_count += rec_count
            record_n += rec_n
            record_covered += 1

    def total(count, denominator, covered, unit):
        reason = None if covered else blocked or "No collections have usable coverage and eligibility at this level."
        summary = rate(count if covered else None, denominator, reason, unit=unit)
        if 0 < covered < len(collections):
            summary.update(status="partial", reason="Some collections lack coverage or eligibility.")
        return {**summary, "excluded_collections": len(collections) - covered}

    return {"collections": total(col_count, col_n, col_covered, col_unit),
            "records": total(record_count, record_n, record_covered, "% of eligible records")}


def usage_behavior(conn, run_id, collections, specs, governance, findings, coverage, rejected_events):
    actor_days, collection_days = defaultdict(lambda: defaultdict(Day)), defaultdict(lambda: defaultdict(Day))
    observed, returned, bad_ids = Counter(), defaultdict(set), Counter()
    observed_log = governance["observed_log"]
    missing_events = observed_log["event_count"] != observed_log["expected_event_count"]
    unavailable = "This load no longer has its original access events." if missing_events else None
    coverage_reason = (unavailable or ("Some access events were rejected during loading." if rejected_events
                                      else "No attested observation window." if coverage is None else None))
    retrievals = specs["sensitive_exposure"]["parameters"]["retrieval_operations"]
    with conn.cursor(name="usage_events") as events:
        events.execute(
            "SELECT event_id, occurred_at, actor_id, collection_id, operation, "
            "records_returned, returned_ids, end_user_id, actor_type FROM access_events "
            "WHERE load_id = %s ORDER BY occurred_at, event_id", (run_id,),
        )
        for event_id, stamp, actor, collection, operation, count, ids, user, actor_type in events:
            stamp = stamp.astimezone(timezone.utc)
            day = stamp.date()
            collection_days[collection][day].add(stamp, operation, collection, count, actor, actor_type, event_id)
            actor_days[day]["observed_actor", actor].add(
                stamp, operation, collection, count, actor, actor_type, event_id
            )
            if user and user.strip():
                actor_days[day]["end_user", user].add(stamp, operation, collection, count, actor, "user", event_id)
            if coverage is None or coverage.contains(stamp):
                observed[collection] += 1
                if operation in retrievals:
                    invalid = ids is None or any(not item.strip() for item in ids)
                    invalid = invalid or (count is not None and count != len(ids))
                    bad_ids[collection] += invalid
                    returned[collection].update(item for item in ids or () if item.strip())

    trusted = coverage if coverage_reason is None else None
    spec = specs["actor_deviation"]
    daily, ranking, unranked = _actor_days(actor_days, spec, trusted, governance["sensitive_exposure"],
                                          findings, unavailable)
    for collection, data in collections.items():
        data["usage_behavior"] = _collection_context(collection_days[collection], spec, trusted, unavailable)
    unused = _unused(conn, run_id, collections, specs["unused_records_and_collections"], coverage,
                     coverage_reason, observed, returned, bad_ids, findings)
    window = None if coverage is None else {
        "start": coverage.start.isoformat(), "end": coverage.end.isoformat(),
        "end_inclusive": False, "collection_events_complete": coverage.collection_events_complete,
        "retrieval_events_complete": coverage.retrieval_events_complete,
    }
    actor_reason = (None if ranking else unavailable or
                    ("No access events to score." if not daily else "Insufficient earlier actor or peer history."))
    return ranking, {"actor_days": daily, "unranked_actors": unranked,
                     "actor_deviation_status": "available" if ranking else "unavailable",
                     "actor_deviation_reason": actor_reason,
                     "coverage": {"window": window, "limitation": coverage_reason,
                                  "retrieval_operations": retrievals,
                                  "collections_present_at_start": sorted(coverage.collections_present_at_start)
                                  if coverage else [],
                                  "rejected_access_events": rejected_events},
                     "unused": unused}
