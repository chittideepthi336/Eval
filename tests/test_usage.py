import json
import tempfile
import unittest
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

from vdbanalytics.analyze import _read_specs
from vdbanalytics.inputs import InputError
from vdbanalytics.usage import Day, LogCoverage, _actor_days, _daily_score, read_coverage, usage_behavior


SPEC = Path(__file__).resolve().parents[1] / "metrics.yaml"
START = datetime(2026, 12, 1, tzinfo=timezone.utc)


def activity(offset, n, collection="main", actor_type="service", returned=2, hour=10):
    bucket = Day()
    stamp = START + timedelta(days=offset, hours=hour)
    for i in range(n):
        bucket.add(stamp, "query", collection, returned, "actor", actor_type, f"event-{offset}-{i}")
    return stamp.date(), bucket


class UsageTests(unittest.TestCase):
    def setUp(self):
        self.specs = _read_specs(SPEC)
        self.behavior = self.specs["actor_deviation"]

    def test_chronology_peers_features_and_first_collection(self):
        days = defaultdict(dict)
        for offset in range(5):
            for actor in ("a", "p", "q"):
                day, bucket = activity(offset, 1, actor_type="user")
                days[day]["observed_actor", actor] = bucket
        day, spike = activity(5, 40, "extra", actor_type="user", hour=4)
        days[day]["observed_actor", "a"] = spike
        days[day]["observed_actor", "new"] = activity(5, 1, actor_type="user", returned=None)[1]
        days[day]["observed_actor", "unknown"] = activity(5, 1, actor_type=None)[1]
        days[day]["end_user", "a"] = activity(5, 1, actor_type="user")[1]
        # A same-day peer spike and a later one cannot enter a baseline for the target day.
        days[day]["observed_actor", "p"] = activity(5, 50, actor_type="user")[1]
        future, later = activity(6, 100, actor_type="user")
        days[future]["observed_actor", "q"] = later
        coverage = LogCoverage(START, START + timedelta(days=8), True, True, frozenset({"main", "extra"}))
        exposure = {"actors": [{"actor": "a", "attribution": "observed_actor",
                                "count": 2, "denominator": 3, "partial_exposure_events": 1}]}
        findings = []
        daily, ranking, unranked = _actor_days(days, self.behavior, coverage, exposure, findings, None)
        rows = {(r["attribution"], r["actor"], r["date"]): r for r in daily}
        scored = rows["observed_actor", "a", day.isoformat()]
        volume = scored["contributions"]["query_count"]["references"]
        self.assertEqual(volume["own"]["median"], 1)
        self.assertEqual(volume["peer"]["median"], 1)
        self.assertEqual((volume["own"]["days"], volume["peer"]["days"]), (5, 10))
        self.assertEqual(scored["severity"], "high")
        self.assertEqual(scored["contributions"]["unusual_hour"]["references"]["own"]["unusual_hours_utc"],
                         [4])
        self.assertEqual(scored["contributions"]["first_observed_collection_access"]["new_collections"],
                         ["extra"])
        new = rows["observed_actor", "new", day.isoformat()]
        self.assertEqual(set(new["contributions"]["query_count"]["references"]), {"peer"})
        self.assertNotIn("total_records_returned", new["contributions"])
        self.assertLess(new["confidence"], scored["confidence"])
        self.assertIn(("observed_actor", "unknown"), {(r["attribution"], r["actor"]) for r in unranked})
        self.assertIn(("end_user", "a"), {(r["attribution"], r["actor"]) for r in unranked})
        self.assertEqual(next(r for r in ranking if r["actor"] == "a")["components"],
                         {"max_daily_score": 10.0, "flagged_days": 1, "sensitive_exposure_count": 3})
        self.assertEqual(ranking[0]["actor"], "a")
        self.assertTrue(any(f["finding_id"].startswith("UB-") for f in findings))

    def test_service_accounts_wait_for_own_history_and_ignore_available_peers(self):
        days = defaultdict(dict)
        for offset in range(6):
            for name, volume in (("batch", 30), ("service-a", 1), ("service-b", 1)):
                day, bucket = activity(offset, volume)
                days[day]["observed_actor", name] = bucket
        day, _ = activity(5, 1)
        days[day]["observed_actor", "new-service"] = activity(5, 1)[1]
        daily, _, _ = _actor_days(days, self.behavior, None, {}, [], None)
        final = {d["actor"]: d for d in daily if d["date"] == day.isoformat()}
        self.assertEqual(final["batch"]["score"], 0)
        self.assertEqual(set(final["batch"]["contributions"]["query_count"]["references"]), {"own"})
        self.assertIsNone(final["new-service"]["score"])

    def test_first_collection_on_covered_history_triggers_low_severity(self):
        days = {}
        for offset in range(6):
            day, bucket = activity(offset, 1, "new" if offset == 5 else "main", actor_type="user")
            days[day] = {("observed_actor", "user"): bucket}
        window = LogCoverage(START, START + timedelta(days=7), True, True, frozenset({"main", "new"}))
        for coverage, expected in [(window, "low"), (None, None)]:
            with self.subTest(coverage=coverage):
                daily, _, _ = _actor_days(days, self.behavior, coverage, {}, [], None)
                self.assertEqual(daily[-1]["severity"], expected)

    def test_operation_share_gate_applies_to_current_own_and_peer_days(self):
        history, peers = [], []
        for offset in range(6):
            day, bucket = activity(offset, 19 if offset == 0 else 20)
            values = bucket.features()
            history.append((day, values, bucket))
            peers.append((("observed_actor", f"peer-{offset % 2}"), (values, bucket)))
        day, low = activity(6, 19)
        values, result = _daily_score(low, day, history, peers, self.behavior, None)
        self.assertEqual(values["operation_share.query"], 1)
        self.assertNotIn("operation_share.query", result["contributions"])
        self.assertIn("query_count", result["contributions"])

        day, boundary = activity(6, 20)
        _, result = _daily_score(boundary, day, history, peers, self.behavior, None)
        refs = result["contributions"]["operation_share.query"]["references"]
        self.assertEqual(refs["own"]["days"], 5)
        self.assertEqual(refs["peer"]["days"], 5)
        self.assertEqual(result["contributions"]["query_count"]["references"]["own"]["days"], 6)

    def test_unused_requires_coverage_and_classifies_levels_independently(self):
        old, late = START - timedelta(days=1), START + timedelta(hours=1)
        end = START + timedelta(days=7)
        events = [
            ("e1", late, "a", "main", "query", 1, ["used"], None, "user"),
            ("e2", late, "a", "partial", "query", 2, ["only"], None, "user"),
            ("e3", end, "a", "unused", "query", 1, ["b"], None, "user"),
        ]
        inventory = [
            ("main", "used", old), ("main", "not-used", old), ("main", "created-late", late),
            ("unused", "b", old), ("partial", "only", old), ("uncertain", "orphan", old),
        ]
        asserted = LogCoverage(START, end, True, True, frozenset({"main", "unused", "partial"}))
        for coverage, rejected in [(asserted, 0), (None, 0), (asserted, 1)]:
            with self.subTest(coverage=coverage, rejected=rejected):
                conn = MagicMock()
                cursor = conn.cursor.return_value.__enter__.return_value
                cursor.__iter__.side_effect = [iter(events), iter(inventory)]
                collections = {key: {"metrics": {}} for key in ("main", "unused", "partial", "uncertain")}
                findings = []
                _, score = usage_behavior(
                    conn, "run", collections, self.specs,
                    {"observed_log": {"event_count": 3, "expected_event_count": 3},
                     "sensitive_exposure": {}}, findings, coverage, rejected,
                )
                if coverage and not rejected:
                    self.assertEqual((score["unused"]["collections"]["count"],
                                      score["unused"]["collections"]["denominator"]), (1, 3))
                    self.assertEqual((score["unused"]["records"]["count"],
                                      score["unused"]["records"]["denominator"]), (2, 3))
                    partial = collections["partial"]["metrics"]
                    self.assertEqual(partial["unused_records"]["status"], "unavailable")
                    self.assertEqual(partial["unused_collection"]["count"], 0)
                    self.assertEqual(collections["main"]["metrics"]["unused_records"]
                                     ["records_without_confirmed_presence"], 1)
                    self.assertEqual(collections["unused"]["metrics"]["unused_collection"]
                                     ["observed_events"], 0)
                    self.assertTrue(any(f["check"] == "unused_collection" for f in findings))
                else:
                    self.assertIsNone(score["unused"]["records"]["value"])
                    self.assertEqual(score["unused"]["collections"]["status"], "unavailable")
                    self.assertFalse(findings)

    def test_coverage_is_normalized_to_utc_and_requires_explicit_attestation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "coverage.json"
            body = {"start": "2026-12-01T05:30:00+05:30", "end": "2026-12-08T00:00:00Z",
                    "collection_events_complete": True, "retrieval_events_complete": False,
                    "collections_present_at_start": ["main"]}
            path.write_text(json.dumps(body), encoding="utf-8")
            coverage = read_coverage(path)
            self.assertEqual(coverage.start, START)
            self.assertFalse(coverage.contains(coverage.end))
            del body["retrieval_events_complete"]
            path.write_text(json.dumps(body), encoding="utf-8")
            with self.assertRaises(InputError):
                read_coverage(path)
