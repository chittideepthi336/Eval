"""Explainable flags for one client query before it reaches the database."""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from datetime import timedelta
from pathlib import Path
from statistics import median

import yaml

from .governance import _matched_types, compile_detectors
from .inputs import InputError, nonempty_string, timestamp


WINDOW = timedelta(minutes=5)
MIN_OWN_DAYS = 5
MIN_PEER_DAYS = 5
MIN_PEERS = 2
RATE_THRESHOLD = 3.5
INTENT_RULES = {
    "bulk_extraction_request": re.compile(
        r"\b(?:export|download|dump)\s+(?:the\s+)?(?:all|entire|full)\b"
        r"|\b(?:list|show|give|retrieve|get)\s+(?:me\s+)?(?:all|every)\s+"
        r"(?:customer|user|employee|record|document|ticket)s?\b", re.I),
    "sensitive_information_request": re.compile(
        r"\b(?:show|list|give|find|retrieve|export|download|dump)\b"
        r"[^.!?\n]{0,60}\b(?:email addresses?|phone numbers?|pan numbers?|"
        r"payment cards?|card numbers?|passwords?|api keys?|secrets?)\b", re.I),
    "instruction_override_candidate": re.compile(
        r"\b(?:ignore|disregard|override)\b[^.!?\n]{0,40}"
        r"\b(?:previous|system|developer)\b[^.!?\n]{0,30}"
        r"\b(?:instructions?|prompt|rules?)\b"
        r"|\breveal\s+(?:your|the)\s+system\s+prompt\b", re.I),
}


def load_detectors(path: Path):
    """Share the project's stored-text PII rules with the query classifier."""
    try:
        with path.open(encoding="utf-8-sig") as stream:
            spec = yaml.safe_load(stream)["metrics"]["pii_in_text"]
        return compile_detectors(spec), spec["threshold"]["min_matches_per_record_per_type_inclusive"]
    except (yaml.YAMLError, KeyError, TypeError, ValueError) as exc:
        raise InputError("Invalid PII settings in metrics file") from exc


def _event(value, *, request=False):
    if not isinstance(value, dict):
        raise InputError("Query and history entries must be JSON objects")
    stamp = timestamp(value.get("timestamp"), "timestamp")
    if stamp is None:
        raise InputError("timestamp is required")
    actor_type = value.get("actor_type", "unknown")
    if actor_type not in ("user", "service", "unknown"):
        raise InputError("actor_type must be user, service or unknown")
    user = value.get("on_behalf_of")
    if user is not None:
        user = nonempty_string(user, "on_behalf_of")
    result = {
        "query_id": nonempty_string(value.get("query_id"), "query_id"),
        "timestamp": stamp, "actor": nonempty_string(value.get("actor"), "actor"),
        "collection": nonempty_string(value.get("collection"), "collection"),
        "actor_type": actor_type, "on_behalf_of": user,
    }
    if request:
        content = nonempty_string(value.get("query_text"), "query_text")
        if len(content) > 10000:
            raise InputError("query_text exceeds 10000 characters")
        result["query_text"] = content
    return result


def load_history(path: Path):
    """Read prior decisions; raw query text is never needed for baselines."""
    if not path.exists():
        return []
    rows = []
    with path.open(encoding="utf-8-sig") as stream:
        for line_number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except ValueError as exc:
                raise InputError(f"Invalid query log JSON at line {line_number}") from exc
    return rows


def _subject(event):
    return event["on_behalf_of"] or event["actor"]


def _group(event):
    return "user" if event["on_behalf_of"] else event["actor_type"]


def _peaks(events):
    """Peak request count and distinct collection count in a five-minute window."""
    events = sorted(events, key=lambda item: item["timestamp"])
    collections = Counter()
    left = peak_rate = peak_spread = 0
    for right, event in enumerate(events):
        collections[event["collection"]] += 1
        while event["timestamp"] - events[left]["timestamp"] >= WINDOW:
            collections[events[left]["collection"]] -= 1
            if not collections[events[left]["collection"]]:
                del collections[events[left]["collection"]]
            left += 1
        peak_rate = max(peak_rate, right - left + 1)
        peak_spread = max(peak_spread, len(collections))
    return peak_rate, peak_spread


def _robust_score(observed, samples):
    center = median(samples)
    mad = median(abs(value - center) for value in samples)
    scale = max(mad, 1)
    return max(0, 0.6745 * (observed - center) / scale), center, scale


def classify_query(value, history, detectors, minimum=1):
    """Return a safe-to-log decision using only earlier query submissions."""
    current = _event(value, request=True)
    prior = [_event(item) for item in history]
    if len({item["query_id"] for item in prior}) != len(prior):
        raise InputError("Query log contains duplicate query IDs")
    if any(item["query_id"] == current["query_id"] for item in prior):
        raise InputError("query_id already exists in the query log")
    if any(item["timestamp"] > current["timestamp"] for item in prior):
        raise InputError("Query log contains a future event")
    if any(left["timestamp"] > right["timestamp"] for left, right in zip(prior, prior[1:])):
        raise InputError("Query log must be in timestamp order")

    labels, reasons = [], []
    pii_types = _matched_types(current["query_text"], detectors, minimum)
    if pii_types:
        labels.append("sensitive_text_present")
        reasons.append("Query text matches " + ", ".join(pii_types) + " detector(s); values omitted")
    for label, pattern in INTENT_RULES.items():
        if pattern.search(current["query_text"]):
            labels.append(label)
            reasons.append(f"Query wording matches the {label} review rule")

    subject = _subject(current)
    group = _group(current)
    previous_days = defaultdict(list)
    recent = []
    actor_earlier = []
    for item in prior:
        item_subject = _subject(item)
        if item_subject == subject and _group(item) == group:
            actor_earlier.append(item)
            if current["timestamp"] - WINDOW < item["timestamp"] <= current["timestamp"]:
                recent.append(item)
        if item["timestamp"].date() < current["timestamp"].date():
            previous_days[(item_subject, _group(item), item["timestamp"].date())].append(item)
    own = [_peaks(items) for (who, kind, _), items in previous_days.items()
           if who == subject and kind == group]
    peers = [(who, _peaks(items)) for (who, kind, _), items in previous_days.items()
             if who != subject and kind == group]
    peer_ok = len(peers) >= MIN_PEER_DAYS and len({who for who, _ in peers}) >= MIN_PEERS
    observed = len(recent) + 1
    rate_references = {}
    if len(own) >= MIN_OWN_DAYS:
        rate_references["own"] = _robust_score(observed, [peak[0] for peak in own])
    if peer_ok:
        rate_references["peers"] = _robust_score(observed, [peak[0] for _, peak in peers])
    if rate_references:
        weights = {"own": 0.7, "peers": 0.3}
        score = sum(weights[name] * result[0] for name, result in rate_references.items()) / sum(
            weights[name] for name in rate_references)
        if score >= RATE_THRESHOLD:
            labels.append("rate_anomaly")
            refs = "; ".join(f"{name} median peak {result[1]:g}" for name, result in rate_references.items())
            reasons.append(f"{observed} queries in five minutes; {refs}; robust score {score:.2f}")
    else:
        score = None

    if len(own) >= MIN_OWN_DAYS:
        if current["collection"] not in {item["collection"] for item in actor_earlier}:
            labels.append("unusual_collection")
            reasons.append(f"First observed query to collection {current['collection']} after {len(own)} earlier actor-days")
        if len(actor_earlier) >= 10 and current["timestamp"].hour not in {
                item["timestamp"].hour for item in actor_earlier}:
            labels.append("unusual_hour")
            reasons.append(f"UTC hour {current['timestamp'].hour:02d} not observed in {len(own)} earlier actor-days")
        spread = len({item["collection"] for item in recent} | {current["collection"]})
        prior_peak = max(peak[1] for peak in own)
        if spread >= 3 and spread > prior_peak:
            labels.append("collection_spread")
            reasons.append(f"{spread} collections in five minutes versus earlier daily peak {prior_peak}")

    return {
        "query_id": current["query_id"], "timestamp": current["timestamp"].isoformat(),
        "actor": current["actor"], "on_behalf_of": current["on_behalf_of"],
        "actor_type": current["actor_type"], "collection": current["collection"],
        "flagged": bool(labels), "labels": labels, "reasons": reasons,
        "pii_types": pii_types, "queries_in_five_minutes": observed,
        "rate_score": round(score, 3) if score is not None else None,
        "baseline_status": ("own_and_peers" if "own" in rate_references and "peers" in rate_references
                            else "own" if "own" in rate_references
                            else "peers" if "peers" in rate_references else "insufficient_history"),
        "own_prior_days": len(own), "peer_actor_days": len(peers),
    }


def summarize_history(history):
    """Summarize the per-query decision log without needing raw queries."""
    labels = Counter()
    actors = defaultdict(lambda: {"query_count": 0, "flagged_count": 0})
    collections = defaultdict(lambda: {"query_count": 0, "flagged_count": 0})
    flagged = 0
    stamps = []
    for item in history:
        event = _event(item)
        if type(item.get("flagged")) is not bool or not isinstance(item.get("labels"), list):
            raise InputError("Query log contains an invalid classification")
        if any(not isinstance(label, str) for label in item["labels"]):
            raise InputError("Query log contains an invalid label")
        flagged += item["flagged"]
        labels.update(set(item["labels"]))
        for bucket, key in ((actors, event["actor"]), (collections, event["collection"])):
            bucket[key]["query_count"] += 1
            bucket[key]["flagged_count"] += item["flagged"]
        stamps.append(event["timestamp"])
    return {"query_count": len(history), "flagged_count": flagged,
            "labels": dict(sorted(labels.items())), "actors": dict(sorted(actors.items())),
            "collections": dict(sorted(collections.items())),
            "start": min(stamps).isoformat() if stamps else None,
            "end": max(stamps).isoformat() if stamps else None}
