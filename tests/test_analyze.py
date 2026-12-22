import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from vdbanalytics.analyze import _cosine_pairs, _near_duplicates, _read_specs, _stored_vector_checks
from vdbanalytics.inputs import InputError


SPEC = Path(__file__).resolve().parents[1] / "metrics.yaml"


class DataQualityTests(unittest.TestCase):
    def setUp(self):
        self.specs = _read_specs(SPEC)

    def test_vector_defects_and_eligibility(self):
        metrics, findings = {}, []
        stats = [("missing", None, None), ("zero", 2, 0), ("another_dim", 3, 20),
                 ("big", 2, 100), *[(str(i), 2, 1) for i in range(4)]]
        _stored_vector_checks("test", stats, 2, self.specs["broken_vectors"], metrics, findings)
        for key, expected in [("vector_missing", (1, 8)), ("vector_zero_norm", (1, 7)),
                              ("vector_norm_outlier", (1, 5)), ("stored_vector_defects", (3, 8))]:
            self.assertEqual((metrics[key]["count"], metrics[key]["denominator"]), expected)
        norm_finding = next(f for f in findings if f["check"] == "vector_norm_outlier")
        self.assertEqual(norm_finding["evidence"][0]["record_id"], "big")
        self.assertEqual(norm_finding["severity"], "low")

    def test_tied_dimensions_and_thin_baseline_are_unavailable(self):
        for stats, declared, reason in [
            ([("x", 2, 1), ("y", 3, 1)], None, "unique modal"),
            ([("x", 2, 1)], 2, "at least 5"),
        ]:
            with self.subTest(stats=stats):
                metrics = {}
                _stored_vector_checks("test", stats, declared, self.specs["broken_vectors"],
                                      metrics, [])
                self.assertIn(reason, metrics["vector_norm_outlier"]["reason"])
                self.assertIsNone(metrics["vector_norm_outlier"]["value"])
                self.assertEqual(metrics["stored_vector_defects"]["status"], "partial")

    def test_cosine_counts_pairs_once_across_blocks_and_dimensions(self):
        groups = {2: [(str(i), [1, 0]) for i in range(129)],
                  3: [("a", [1, 0, 0]), ("b", [0.97, 0.2431049156, 0]), ("c", [0, 0, 1])]}
        pairs, records, evidence = _cosine_pairs(groups, [0.95, 0.98, 0.99])
        self.assertEqual(pairs, {0.95: 8257, 0.98: 8256, 0.99: 8256})
        self.assertEqual(records, {0.95: 131, 0.98: 129, 0.99: 129})
        self.assertEqual(len(evidence[0.98]), 5)
        for pair in evidence[0.98]:
            self.assertNotEqual(*pair["record_ids"])

    def test_near_cap_reports_unavailable_without_reading_embeddings(self):
        spec = self.specs["duplicates"]["checks"]["near_vector"]
        spec["exact_scan"]["max_vectors_per_collection"] = 2
        metrics = {}
        with patch("vdbanalytics.analyze.connect") as connect:
            conn = connect.return_value
            stats = [("x", 2, 1), ("y", 2, 1), ("z", 2, 1), ("solo", 3, 1)]
            _near_duplicates(conn, "run", "test", stats, spec, metrics, [])
            conn.execute.assert_not_called()
        result = metrics["near_duplicates"]
        self.assertEqual(result["denominator"], 3)
        self.assertEqual(result["status"], "unavailable")
        self.assertIsNone(result["value"])

    def test_cli_uses_yaml_override_and_selected_load(self):
        from vdbanalytics.__main__ import main

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "custom.yaml"
            config = yaml.safe_load(SPEC.read_text(encoding="utf-8"))
            config["metrics"]["missing_fields"]["threshold"]["min_count_inclusive"] = 2
            path.write_text(yaml.safe_dump(config), encoding="utf-8")
            args = ["vdbanalytics", "analyze", "--metrics", str(path), "--run-id", "test-run",
                    "--out", directory]
            with patch("sys.argv", args), patch("builtins.print"), \
                    patch("vdbanalytics.analyze.governance", return_value={}), \
                    patch("vdbanalytics.analyze.usage_behavior", return_value=([], {})), \
                    patch("vdbanalytics.analyze.connect") as connect:
                conn = connect.return_value.__enter__.return_value
                conn.execute.return_value.fetchone.side_effect = [
                    ("test-run", 1, 0, 0), (1, 1, 0, "x", None, 0, 0, []), (0, 0, 0)
                ]
                conn.execute.return_value.fetchall.side_effect = [[("test", None)], [("x", 2, 1)]]
                self.assertEqual(main(), 0)
            self.assertEqual((Path(directory) / "findings.jsonl").read_text(), "")
            score = json.loads((Path(directory) / "scorecard.json").read_text())
            self.assertEqual(score["run_id"], "test-run")
            self.assertEqual(score["collections"]["test"]["metrics"]["missing_text"]["count"], 1)

    def test_invalid_config_fails_before_connecting(self):
        from vdbanalytics.analyze import analyze

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "invalid.yaml"
            path.write_text("version: 1\nmetrics: {}\n", encoding="utf-8")
            with patch("vdbanalytics.analyze.connect") as connect, self.assertRaises(InputError):
                analyze(path, Path(directory))
            connect.assert_not_called()
