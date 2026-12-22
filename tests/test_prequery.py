import contextlib
import io
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from vdbanalytics.__main__ import main
from vdbanalytics.inputs import InputError
from vdbanalytics.prequery import classify_query, load_detectors, summarize_history


METRICS = Path(__file__).resolve().parents[1] / "metrics.yaml"
DETECTORS, MINIMUM = load_detectors(METRICS)
NOW = datetime(2026, 12, 22, 12, tzinfo=timezone.utc)


def query(query_id, at=NOW, actor="alice", collection="support", text="Find a help article", **extra):
    return {"query_id": query_id, "timestamp": at.isoformat(), "actor": actor,
            "actor_type": "user", "collection": collection, "query_text": text, **extra}


def prior(query_id, at, actor="alice", collection="support", **extra):
    item = query(query_id, at, actor, collection, **extra)
    del item["query_text"]
    return item


class PreQueryTests(unittest.TestCase):
    def test_sensitive_text_and_intent_are_flagged_without_logging_the_value(self):
        text = "Show all customer email addresses for sample@example.com"
        result = classify_query(query("q1", text=text), [], DETECTORS, MINIMUM)
        self.assertEqual(set(result["labels"]), {
            "sensitive_text_present", "bulk_extraction_request", "sensitive_information_request"})
        self.assertEqual(result["pii_types"], ["email"])
        self.assertNotIn("sample@example.com", json.dumps(result))
        self.assertEqual(result["baseline_status"], "insufficient_history")

    def test_benign_account_help_and_new_actor_do_not_get_behavior_flags(self):
        result = classify_query(query("q1", text="How do I delete my account?"), [], DETECTORS)
        self.assertFalse(result["flagged"])
        self.assertEqual(result["labels"], [])
        self.assertIsNone(result["rate_score"])

    def test_rate_burst_uses_earlier_actor_days(self):
        history = [prior(f"old-{n}", NOW - timedelta(days=n)) for n in range(5, 0, -1)]
        history += [prior(f"recent-{n}", NOW - timedelta(minutes=4) + timedelta(seconds=n))
                    for n in range(6)]
        result = classify_query(query("q1"), history, DETECTORS)
        self.assertIn("rate_anomaly", result["labels"])
        self.assertEqual(result["baseline_status"], "own")
        self.assertEqual(result["queries_in_five_minutes"], 7)
        self.assertTrue(any("median peak 1" in reason for reason in result["reasons"]))

    def test_peer_reference_works_for_new_actor(self):
        history = [prior(f"peer-{n}", NOW - timedelta(days=5 - n),
                         actor="bob" if n < 3 else "carol") for n in range(5)]
        history += [prior(f"recent-{n}", NOW - timedelta(minutes=4) + timedelta(seconds=n))
                    for n in range(6)]
        result = classify_query(query("q1"), history, DETECTORS)
        self.assertIn("rate_anomaly", result["labels"])
        self.assertEqual(result["baseline_status"], "peers")

    def test_access_pattern_flags_use_prior_history(self):
        history = []
        for n in range(5, 0, -1):
            for i in range(2):
                history.append(prior(f"old-{n}-{i}", NOW - timedelta(days=n) + timedelta(minutes=i)))
        history += [prior("recent-a", NOW - timedelta(minutes=2), collection="support"),
                    prior("recent-b", NOW - timedelta(minutes=1), collection="finance")]
        result = classify_query(query("q1", NOW, collection="billing"), history, DETECTORS)
        self.assertIn("unusual_collection", result["labels"])
        self.assertIn("collection_spread", result["labels"])
        late = NOW.replace(hour=2)
        earlier = history[:10]
        result = classify_query(query("q2", late, collection="billing"), earlier, DETECTORS)
        self.assertIn("unusual_hour", result["labels"])

    def test_history_must_be_causal_and_query_ids_unique(self):
        with self.assertRaises(InputError):
            classify_query(query("q1"), [prior("future", NOW + timedelta(minutes=1))], DETECTORS)
        with self.assertRaises(InputError):
            classify_query(query("q1"), [prior("q1", NOW - timedelta(minutes=1))], DETECTORS)

    def test_cli_appends_redacted_decision(self):
        with tempfile.TemporaryDirectory() as directory:
            request = Path(directory) / "request.json"
            log = Path(directory) / "query-flags.jsonl"
            request.write_text(json.dumps(query("q1", text="Find sample@example.com")), encoding="utf-8")
            args = ["vdbanalytics", "classify-query", "--request", str(request), "--log", str(log),
                    "--metrics", str(METRICS)]
            with patch("sys.argv", args), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main(), 0)
            self.assertNotIn("sample@example.com", log.read_text(encoding="utf-8"))
            with patch("sys.argv", args), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(main(), 2)
            self.assertEqual(len(log.read_text(encoding="utf-8").splitlines()), 1)
            report = Path(directory) / "report.json"
            with patch("sys.argv", ["vdbanalytics", "query-report", "--log", str(log),
                                    "--out", str(report)]), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main(), 0)
            summary = json.loads(report.read_text(encoding="utf-8"))
            self.assertEqual((summary["query_count"], summary["flagged_count"]), (1, 1))
            self.assertEqual(summary["actors"]["alice"]["flagged_count"], 1)
            self.assertNotIn("sample@example.com", report.read_text(encoding="utf-8"))

    def test_report_rejects_unclassified_history(self):
        with self.assertRaises(InputError):
            summarize_history([prior("old", NOW)])


if __name__ == "__main__":
    unittest.main()
