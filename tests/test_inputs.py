import tempfile
import unittest
from pathlib import Path

from vdbanalytics.inputs import InputError, embedding, event, iter_jsonl, load_mapping, record


EVENT = {"actor": "a", "collection": "c", "timestamp": "2026-01-01T00:00:00Z",
         "operation": "query"}


class InputContractTests(unittest.TestCase):
    def test_embedding_rejects_nonfinite_and_non_numeric(self):
        for bad in ([float("nan")], [float("inf")], [10**400], ["x"], [True], []):
            with self.subTest(bad=bad), self.assertRaises(InputError):
                embedding(bad)

    def test_normalizes_and_checks_event_categories(self):
        for operation in ("query", "fetch", "upsert", "delete"):
            item = event(dict(EVENT, operation=operation.upper(), actor_type=" Service "), 1)
            self.assertEqual((item["operation"], item["actor_type"]), (operation, "service"))
        self.assertIsNone(event(EVENT, 1)["actor_type"])
        for field in ("operation", "actor_type"):
            with self.subTest(field=field), self.assertRaisesRegex(InputError, field):
                event({**EVENT, field: "typo"}, 1)

    def test_generated_id_is_stable_and_cannot_shadow_source_ids(self):
        fallback = event(EVENT, 1, "file-a")["event_id"]
        self.assertEqual(fallback, event(EVENT, 1, "file-a")["event_id"])
        self.assertNotEqual(fallback, event(EVENT, 1, "file-b")["event_id"])
        supplied = ["line-1", fallback, "@id:" + fallback]
        ids = [event(dict(EVENT, event_id=x), 1, "file-a")["event_id"] for x in supplied]
        self.assertEqual(ids[0], "line-1")
        self.assertEqual(len(set([fallback] + ids)), 4)

    def test_bad_yaml_and_implicit_mapping_collision(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fields.yaml"
            for content in ("events: [", "events: {actor: collection}"):
                path.write_text(content, encoding="utf-8")
                with self.assertRaises(InputError):
                    load_mapping(path)

    def test_later_missing_mapped_keys_are_distinct_from_null(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rows.jsonl"
            path.write_text('{"txt":null,"embedding":null}\n{"txt":null}\n{"embedding":[]}\n',
                            encoding="utf-8")
            rows = list(iter_jsonl(path, {"text", "embedding"}, {"text": "txt"}))
            self.assertEqual(rows[0].value, {"text": None, "embedding": None})
            self.assertIn("embedding", rows[1].error)
            self.assertIn("text", rows[2].error)

    def test_timestamps_require_timezone(self):
        with self.assertRaisesRegex(InputError, "timezone"):
            event({"timestamp": "2026-01-01T12:00:00", "actor": "a",
                   "collection": "c", "operation": "query"}, 1)

    def test_missing_text_can_be_measured_after_load(self):
        parsed = record({"record_id": "1", "collection": "c", "text": None,
                         "embedding": [1, 0]})
        self.assertIsNone(parsed["text"])

    def test_missing_required_column_names_stops_with_column_name(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "records.jsonl"
            path.write_text('{"record_id":"1","collection":"c","text":"hello"}\n',
                            encoding="utf-8")
            with self.assertRaisesRegex(InputError, "embedding"):
                list(iter_jsonl(path, {"record_id", "collection", "text", "embedding"}, {}))

    def test_mapping_renames_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "records.jsonl"
            path.write_text('{"id":"1","collection":"c","text":"hello","embedding":[1]}\n',
                            encoding="utf-8")
            rows = list(iter_jsonl(path, {"record_id", "collection", "text", "embedding"},
                                   {"record_id": "id"}))
            self.assertEqual(rows[0].value["record_id"], "1")

    def test_smoke_fixture_has_one_rejection(self):
        path = Path(__file__).parent / "fixtures" / "smoke-records.jsonl"
        rows = list(iter_jsonl(path, {"record_id", "collection", "text", "embedding"}, {}))
        accepted = rejected = 0
        for row in rows:
            try:
                record(row.value or {})
                accepted += 1
            except InputError:
                rejected += 1
        self.assertEqual((accepted, rejected), (3, 1))


if __name__ == "__main__":
    unittest.main()
