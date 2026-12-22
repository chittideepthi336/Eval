import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

from vdbanalytics.analyze import _read_specs
from vdbanalytics.governance import _matched_types, compile_detectors, governance, read_deletions
from vdbanalytics.inputs import InputError


SPEC = Path(__file__).resolve().parents[1] / "metrics.yaml"
AS_OF = datetime(2026, 12, 22, tzinfo=timezone.utc)
EMAIL = "sample@example.com"


class GovernanceTests(unittest.TestCase):
    def setUp(self):
        self.specs = _read_specs(SPEC)

    def test_detectors_validate_candidates_and_respect_yaml_count(self):
        detectors = compile_detectors(self.specs["pii_in_text"])
        for label, text in [
            ("email", EMAIL), ("phone", "+1 202 555 0100"), ("phone", "9876543210"),
            ("aadhaar", "0123 4567 8906"), ("pan", "AAAPA1234A"),
            ("payment_card", "4242 4242 4242 4242"),
        ]:
            with self.subTest(detector=label):
                self.assertEqual(_matched_types(text, detectors, 1), [label])
                self.assertEqual(_matched_types(text, detectors, 2), [])
        for decoy in ("bad..dots@example.com", "user@-example.org", "0123 4567 8907",
                      "4242 4242 4242 4241", "0000000000000000", "XAAB12YZ", "987654321012345678901"):
            with self.subTest(decoy=decoy):
                self.assertEqual(_matched_types(decoy, detectors, 1), [])
        self.assertEqual(_matched_types(f"{EMAIL}, {EMAIL}", detectors, 2), ["email"])

    def test_age_staleness_and_actor_exposure_share_the_selected_collection(self):
        before = AS_OF - timedelta(days=400)
        boundary = AS_OF - timedelta(days=365)
        later = AS_OF + timedelta(days=1)
        a_records = [
            ("rec-1", EMAIL, before, boundary, "s1", "DELETED", "v2", "v1"),
            ("rec-2", "Clean", before, None, "s2", "active", "v1", "v1"),
            ("rec-3", None, None, later, "s3", None, None, None),
            ("rec-4", "Other", None, None, "shared", None, None, None),
        ]
        b_records = [("rec-1", "Not a match", None, None, "shared", None, None, None)]
        a_events = [
            ("e1", "service", "member", "service", 1, 1, ["rec-1"]),
            ("e2", "service", "member", "service", 2, 2, ["rec-1", "unknown"]),
            ("e3", "service", None, "service", 3, 0, []),
            ("e4", "service", None, "service", 4, 1, None),
            ("e5", "service", None, "service", 5, 2, ["rec-1"]),
            ("e6", "service", None, "service", 6, 1, ["rec-3"]),
        ]
        b_events = [("e7", "another", None, None, 7, 1, ["rec-1"])]
        conn = MagicMock()
        conn.execute.return_value.fetchone.return_value = (7, before, AS_OF)
        cursors = conn.cursor.return_value.__enter__.return_value
        cursors.__iter__.side_effect = map(iter, [a_records, a_events, b_records, b_events])
        collections = {"alpha": {"metrics": {}}, "beta": {"metrics": {}}}
        findings = []
        result = governance(conn, "run", collections, self.specs, findings, AS_OF, 365,
                            {("alpha", "shared")}, 7)
        alpha, beta = (collections[key]["metrics"] for key in ("alpha", "beta"))
        self.assertEqual((alpha["pii_in_text"]["count"], alpha["pii_in_text"]["denominator"]), (1, 3))
        self.assertEqual(alpha["pii_in_text"]["by_type"]["email"]["count"], 1)
        age = alpha["record_age"]
        self.assertEqual((age["count"], age["denominator"]), (1, 2))
        self.assertEqual((age["median_age_days"], age["p90_age_days"]), (382.5, 396.5))
        self.assertEqual((age["missing_timestamps"], age["future_timestamps"]), (1, 1))
        stale = alpha["source_staleness"]
        self.assertEqual((stale["count"], stale["denominator"]), (2, 3))
        self.assertEqual((stale["source_deleted_count"], stale["version_mismatch_count"]), (2, 1))
        self.assertEqual(beta["source_staleness"]["status"], "unavailable")
        self.assertEqual(beta["sensitive_exposure"]["count"], 0)
        exposure = result["sensitive_exposure"]
        self.assertEqual((exposure["count"], exposure["denominator"], exposure["partial_exposure_events"]),
                         (1, 3, 2))
        self.assertEqual(exposure["missing_returned_ids_events"], 1)
        self.assertEqual(exposure["incomplete_returned_ids_events"], 1)
        self.assertEqual(exposure["unknown_or_uninspected_ids_events"], 2)
        actors = {(a["attribution"], a["actor"]): a for a in exposure["actors"]}
        self.assertEqual(actors["observed_actor", "service"]["partial_exposure_events"], 2)
        self.assertEqual(actors["end_user", "member"]["partial_exposure_events"], 1)
        self.assertEqual(actors["observed_actor", "another"]["actor_types"], ["unknown"])
        self.assertEqual(len([f for f in findings if f["check"] == "sensitive_exposure"]), 2)
        self.assertEqual(result["observed_log"]["end"], AS_OF.isoformat())
        self.assertNotIn(EMAIL, json.dumps([findings, result, collections]))

    def test_missing_inspection_or_superseded_logs_do_not_imply_zero_exposure(self):
        for expected_events, reason in [(1, "inspection coverage"), (2, "original access events")]:
            with self.subTest(expected_events=expected_events):
                conn = MagicMock()
                conn.execute.return_value.fetchone.return_value = (1, AS_OF, AS_OF)
                cur = conn.cursor.return_value.__enter__.return_value
                cur.__iter__.side_effect = iter([iter([
                    ("r", None, None, None, None, None, None, None),
                ]), iter([("e", "actor", None, None, 1, 0, [])])])
                collections = {"test": {"metrics": {}}}
                result = governance(conn, "load", collections, self.specs, [], AS_OF, 30, set(),
                                    expected_events)
                self.assertIsNone(result["sensitive_exposure"]["value"])
                self.assertIn(reason, result["sensitive_exposure"]["reason"])

    def test_source_deletions_require_scoped_source_ids(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "deleted.json"
            file.write_text('[{"collection":"a","source_id":"s"}]', encoding="utf-8")
            self.assertEqual(read_deletions(file), {("a", "s")})
            file.write_text('[{"source_id":"s"}]', encoding="utf-8")
            with self.assertRaises(InputError):
                read_deletions(file)
