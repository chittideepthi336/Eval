import json
import tempfile
import unittest
from pathlib import Path

from vdbanalytics.dashboard import report
from vdbanalytics.inputs import InputError


class DashboardTests(unittest.TestCase):
    def test_displays_all_findings_and_escapes_input(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            finding = {
                "finding_id": "DQ-1", "area": "data_quality", "severity": "high",
                "check": "missing_text", "entity_type": "record", "entity_id": "<script>alert(1)</script>",
                "observed_value": 1, "expected_value": 0, "confidence": 1,
                "explanation": "Needs review", "evidence": ["r1"],
            }
            (root / "findings.jsonl").write_text(
                "\n".join(json.dumps({**finding, "finding_id": f"DQ-{index}"})
                          for index in range(45)), encoding="utf-8"
            )
            scorecard = {
                "run_id": "run-1", "generated_at": "2026-12-22T00:00:00Z",
                "collections": {"c": {"record_count": 3, "metrics": {
                    "missing_text": {"value": 33.3, "unit": "% of records", "count": 1,
                                     "denominator": 3}}, "usage_behavior": []}},
                "actor_risk_ranking": [{"actor": "a", "risk_score": 4,
                                        "reasons": ["Unusual volume"]}],
                "governance": {}, "usage_behavior": {}, "load_rejections": {"count": 0},
                "unavailable_metrics": {},
            }
            (root / "scorecard.json").write_text(json.dumps(scorecard), encoding="utf-8")
            output = root / "dashboard.html"
            result = report(root, output)
            html = output.read_text(encoding="utf-8")
            self.assertEqual(result["findings"], 45)
            self.assertIn("DQ-44", html)
            self.assertIn("33.30 % of records", html)
            self.assertIn("Unusual volume", html)
            self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
            self.assertNotIn("<script>alert(1)</script>", html)
            self.assertIn("id='finding-search'", html)

    def test_refuses_to_replace_analysis_input(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "findings.jsonl").write_text("", encoding="utf-8")
            (root / "scorecard.json").write_text('{"collections": {}}', encoding="utf-8")
            with self.assertRaises(InputError):
                report(root, root / "scorecard.json")


if __name__ == "__main__":
    unittest.main()
