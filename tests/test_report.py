import json
import tempfile
import unittest
from pathlib import Path

from vdbanalytics.report import render


class ReportTests(unittest.TestCase):
    def test_report_escapes_data_and_reads_only_json_outputs(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / "findings.jsonl").write_text(json.dumps({
                "area": "data_quality", "check": "missing_text", "entity_id": "<script>",
                "severity": "low", "explanation": "<img src=x>"
            }) + "\n", encoding="utf-8")
            (path / "scorecard.json").write_text(json.dumps({
                "run_id": "test", "collections": {"c": {"record_count": 1, "metrics": {
                    "missing_text": {"count": 1}, "exact_duplicates": {"count": 0},
                    "near_duplicates": {"count": 0}, "pii_in_text": {"count": 0}}}},
                "actor_risk_ranking": []
            }), encoding="utf-8")
            target = path / "report.html"
            self.assertEqual(render(path, target)["findings"], 1)
            report = target.read_text(encoding="utf-8")
            self.assertIn("&lt;script&gt;", report)
            self.assertNotIn("<img src=x>", report)


if __name__ == "__main__":
    unittest.main()
