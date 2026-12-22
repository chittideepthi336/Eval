"""Governance checks over the stored records and retrieval log of a load."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import timezone
from statistics import median

import numpy as np

from .inputs import InputError
from .results import EVIDENCE_LIMIT, finding, rate


CHECKS = ("pii_in_text", "age_and_staleness", "sensitive_exposure")

# Standard Verhoeff multiplication and permutation tables.
VERHOEFF_D = (
    "0123456789", "1234067895", "2340178956", "3401289567", "4012395678",
    "5987604321", "6598710432", "7659821043", "8765932104", "9876543210",
)
VERHOEFF_P = (
    "0123456789", "1576283094", "5803796142", "8916043527",
    "9453126870", "4286573901", "2793806415", "7046913258",
)


def _digits(value):
    return [int(char) for char in value if char in "0123456789"]


def _aadhaar(value):
    digits = _digits(value)
    if len(digits) != 12 or len(set(digits)) == 1:
        return False
    checksum = 0
    for index, digit in enumerate(reversed(digits)):
        checksum = int(VERHOEFF_D[checksum][int(VERHOEFF_P[index % 8][digit])])
    return checksum == 0


def _card(value):
    digits = _digits(value)
    if not 13 <= len(digits) <= 19 or len(set(digits)) == 1:
        return False
    total = 0
    for index, digit in enumerate(reversed(digits)):
        total += (digit * 2 - 9 if digit > 4 else digit * 2) if index % 2 else digit
    return total % 10 == 0


def _email(value):
    local, domain = value.rsplit("@", 1)
    return (len(value) <= 254 and len(local) <= 64 and ".." not in local
            and not local.startswith(".") and not local.endswith(".")
            and all(1 <= len(label) <= 63 and not label.startswith("-")
                    and not label.endswith("-") for label in domain.split("."))
            and domain.rsplit(".", 1)[-1].isalpha()
            and len(domain.rsplit(".", 1)[-1]) >= 2)


VALIDATORS = {"email": _email, "aadhaar": _aadhaar, "payment_card": _card}


def compile_detectors(pii_spec):
    patterns = pii_spec["parameters"]["detectors"]
    if not isinstance(patterns, dict) or not patterns or not set(patterns) <= {
        "email", "phone", "aadhaar", "pan", "payment_card"
    }:
        raise ValueError("Unknown or missing PII detectors")
    return {kind: re.compile(entry["pattern"], re.IGNORECASE | re.ASCII)
            for kind, entry in patterns.items()}


def read_deletions(path):
    if path is None:
        return set()
    with path.open(encoding="utf-8-sig") as stream:
        try:
            entries = json.load(stream)
        except ValueError as exc:
            raise InputError("Source deletions must be a JSON array of collection and source_id objects.") from exc
    if not isinstance(entries, list):
        raise InputError("Source deletions must be a JSON array.")
    deletions = set()
    for index, entry in enumerate(entries, 1):
        if not isinstance(entry, dict) or any(
            not isinstance(entry.get(k), str) or not entry[k].strip()
            for k in ("collection", "source_id")
        ):
            raise InputError(f"Source deletion entry {index} needs a collection and source_id.")
        deletions.add((entry["collection"], entry["source_id"]))
    return deletions


def _matched_types(content, detectors, minimum):
    detected = []
    for kind, pattern in detectors.items():
        validate = VALIDATORS.get(kind)
        count = 0
        for match in pattern.finditer(content):
            if validate is None or validate(match.group()):
                count += 1
                if count >= minimum:
                    detected.append(kind)
                    break
    return detected


def _collection_records(conn, run_id, collection, spec, detectors, cutoff, as_of, deletions,
                        metrics, findings):
    pii, staleness = spec["pii_in_text"], spec["age_and_staleness"]["checks"]["source_staleness"]
    age = spec["age_and_staleness"]["checks"]["age"]
    minimum = pii["threshold"]["min_matches_per_record_per_type_inclusive"]
    deleted_statuses = staleness["parameters"]["deleted_statuses"]
    current_statuses = staleness["parameters"]["current_statuses"]
    inspected, flagged = set(), set()
    counts = dict.fromkeys(detectors, 0)
    examples = {kind: [] for kind in detectors}
    ages, old, source_deleted, version_mismatch = [], [], [], []
    missing_ts = future_ts = verified = stale_count = deleted = mismatched = total = 0
    with conn.cursor(name="governance_records") as cursor:
        cursor.execute(
            "SELECT record_id, content, created_at, updated_at, source_id, source_status, "
            "source_version, indexed_source_version FROM records "
            "WHERE load_id = %s AND collection_id = %s ORDER BY record_id", (run_id, collection),
        )
        for record_id, text, created, updated, source_id, status, current, indexed in cursor:
            total += 1
            if text and text.strip():
                inspected.add(record_id)
                for kind in _matched_types(text, detectors, minimum):
                    counts[kind] += 1
                    if len(examples[kind]) < EVIDENCE_LIMIT:
                        examples[kind].append(record_id)
                    flagged.add(record_id)

            stamp = updated if updated is not None else created
            if stamp is None:
                missing_ts += 1
            elif stamp > as_of:
                future_ts += 1
            else:
                days = (as_of - stamp).total_seconds() / 86400
                ages.append(days)
                if days > cutoff and len(old) < EVIDENCE_LIMIT:
                    old.append({"record_id": record_id, "age_days": days})

            state = status.strip().lower() if status else None
            is_deleted = state in deleted_statuses or (collection, source_id) in deletions
            comparable = bool(current and current.strip() and indexed and indexed.strip())
            different = comparable and current != indexed
            if is_deleted or comparable or state in current_statuses:
                verified += 1
                deleted += int(is_deleted)
                mismatched += int(different)
                if is_deleted or different:
                    stale_count += 1
                    sample = source_deleted if is_deleted else version_mismatch
                    if len(sample) < EVIDENCE_LIMIT:
                        sample.append({"record_id": record_id, "source_deleted": is_deleted,
                                       "version_mismatch": different})

    pii_rate = metrics["pii_in_text"] = rate(len(flagged), len(inspected))
    pii_rate["uninspected_records"] = total - len(inspected)
    pii_rate["by_type"] = {kind: rate(count, len(inspected)) for kind, count in counts.items()}
    for kind, count in counts.items():
        if count:
            finding(findings, collection, f"pii_{kind}", count, 0, pii["severity"]["default"],
                    examples[kind],
                    f"{count} of {len(inspected)} inspected records matched the {kind} detector. "
                    "Review the matches in the context of the collection's data policy.",
                    pii["confidence"]["pattern_match"], area="governance")

    aged = sum(days > cutoff for days in ages)
    age_rate = metrics["record_age"] = rate(aged, len(ages), None if ages else "No usable record timestamps.")
    age_rate.update(max_age_days=cutoff, missing_timestamps=missing_ts, future_timestamps=future_ts,
                    median_age_days=median(ages) if ages else None,
                    p90_age_days=float(np.percentile(ages, 90)) if ages else None)
    if aged:
        finding(findings, collection, "record_age", aged, f"Age at most {cutoff:g} days",
                age["severity"]["default"], old,
                f"{aged} of {len(ages)} dated records are older than {cutoff:g} days "
                f"as of {as_of.isoformat()}.", area="governance")

    state_rate = metrics["source_staleness"] = rate(
        stale_count, verified, None if verified else "No verifiable source state."
    )
    state_rate.update(source_deleted_count=deleted, version_mismatch_count=mismatched,
                      unverified_records=total - verified)
    if stale_count >= staleness["threshold"]["min_verified_discrepancies_inclusive"]:
        severity = staleness["severity"]["source_deleted" if deleted else "version_mismatch"]
        finding(findings, collection, "source_staleness", stale_count, 0, severity,
                (source_deleted + version_mismatch)[:EVIDENCE_LIMIT],
                f"{stale_count} of {verified} records with verifiable source state differ: "
                f"{deleted} source deletions and {mismatched} version mismatches. Counts can overlap.",
                area="governance")
    return inspected, flagged


@dataclass
class Exposure:
    retrievals: int = 0
    eligible: int = 0
    matched: int = 0
    partial_matches: int = 0
    missing_ids: int = 0
    incomplete_ids: int = 0
    unknown_or_uninspected_ids: int = 0
    flagged_records: set = field(default_factory=set)
    evidence: list = field(default_factory=list)

    def add(self, collection, event_id, line, hits, missing, incomplete, unknown, can_inspect):
        self.retrievals += 1
        self.missing_ids += missing
        self.incomplete_ids += incomplete
        self.unknown_or_uninspected_ids += unknown
        complete = can_inspect and not (missing or incomplete or unknown)
        self.eligible += complete
        if hits:
            self.matched += complete
            self.partial_matches += not complete
            self.flagged_records.update((collection, record_id) for record_id in hits)
            if len(self.evidence) < EVIDENCE_LIMIT:
                self.evidence.append({"collection": collection, "event_id": event_id,
                                      "source_line": line, "record_ids": sorted(hits)[:EVIDENCE_LIMIT],
                                      "complete": complete})

    def summary(self, reason=None):
        unit = "% of eligible retrieval events"
        if self.eligible == 0 and reason is None:
            reason = ("No retrieval events in this log scope." if not self.retrievals
                      else "No retrieval events have complete returned IDs and inspected records.")
        return {
            **rate(self.matched, self.eligible, reason, unit=unit),
            "retrieval_events": self.retrievals, "partial_exposure_events": self.partial_matches,
            "missing_returned_ids_events": self.missing_ids,
            "incomplete_returned_ids_events": self.incomplete_ids,
            "unknown_or_uninspected_ids_events": self.unknown_or_uninspected_ids,
            "distinct_flagged_records": len(self.flagged_records),
        }


def governance(conn, run_id, collections, specs, findings, as_of, cutoff, deletions, expected_events):
    """Inspect the selected load, then attribute observed exposure with explicit coverage."""
    detectors = compile_detectors(specs["pii_in_text"])
    exposure_spec = specs["sensitive_exposure"]
    event_n, start, end = conn.execute(
        "SELECT count(*), min(occurred_at), max(occurred_at) FROM access_events WHERE load_id = %s",
        (run_id,),
    ).fetchone()
    reason = None if event_n == expected_events else "This load no longer has its original access events."
    collection_coverage = defaultdict(Exposure)
    overall = Exposure()
    actors = defaultdict(Exposure)
    actor_types = defaultdict(set)
    inspected_count = 0
    for collection, data in collections.items():
        metrics = data["metrics"]
        inspected, flagged = _collection_records(conn, run_id, collection, specs, detectors, cutoff,
                                                 as_of, deletions, metrics, findings)
        inspected_count += len(inspected)
        if reason is None:
            with conn.cursor(name="governance_events") as events:
                events.execute(
                    "SELECT event_id, actor_id, end_user_id, actor_type, source_line, "
                    "records_returned, returned_ids FROM access_events "
                    "WHERE load_id = %s AND collection_id = %s AND operation = ANY(%s::text[]) "
                    "ORDER BY occurred_at, event_id",
                    (run_id, collection, exposure_spec["parameters"]["retrieval_operations"]),
                )
                for event_id, actor, end_user, actor_type, line, returned, ids in events:
                    usable = ids is not None
                    ids_set = set(ids or ())
                    incomplete = usable and returned is not None and returned != len(ids)
                    unknown = bool(ids_set - inspected)
                    hits = ids_set & flagged
                    who = [("observed_actor", actor)]
                    actor_types[who[0]].add(actor_type or "unknown")
                    if end_user and end_user.strip():
                        who.append(("end_user", end_user))
                        actor_types[who[-1]].add("user")
                    targets = [overall, collection_coverage[collection], *(actors[key] for key in who)]
                    for coverage in targets:
                        coverage.add(collection, event_id, line, hits, not usable, incomplete,
                                     unknown, bool(inspected))
        metrics["sensitive_exposure"] = collection_coverage[collection].summary(
            reason or (None if inspected else "No PII inspection coverage in this collection.")
        )

    minimum = exposure_spec["threshold"]["min_exposure_events_inclusive"]
    summaries = []
    for (view, actor), coverage in sorted(actors.items()):
        summaries.append({"actor": actor, "attribution": view,
                          "actor_types": sorted(actor_types[(view, actor)]), **coverage.summary()})
        total_hits = coverage.matched + coverage.partial_matches
        if total_hits >= minimum:
            confidence = exposure_spec["confidence"][
                "complete_match" if coverage.matched else "partial_match_only"
            ]
            finding(findings, actor, "sensitive_exposure", total_hits, 0,
                    exposure_spec["severity"]["default"], coverage.evidence,
                    f"{actor} ({view.replace('_', ' ')}) retrieved flagged records in "
                    f"{coverage.matched} of {coverage.eligible} fully assessable retrieval events, "
                    f"with {coverage.partial_matches} more observed matches in partial events. "
                    "Review access policy and detector evidence.", confidence,
                    area="governance", entity_type="actor")

    return {
        "assessment_as_of": as_of.isoformat(),
        "observed_log": {"event_count": event_n, "expected_event_count": expected_events,
                         "start": start.astimezone(timezone.utc).isoformat() if start else None,
                         "end": end.astimezone(timezone.utc).isoformat() if end else None},
        "sensitive_exposure": {
            **overall.summary(reason or (None if inspected_count else "No PII inspection coverage.")),
            "actors": summaries,
        },
    }
