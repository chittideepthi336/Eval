import io
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import psycopg

from vdbanalytics.__main__ import main
from vdbanalytics.load import EVENT_SQL, RECORD_SQL, load


FIXTURES = Path(__file__).parent / "fixtures"


class LoaderTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.out = Path(directory.name)
        self.records = FIXTURES / "smoke-records.jsonl"
        self.events = FIXTURES / "smoke-events.jsonl"
        self.report = self.out / "rejected.jsonl"
        self.summary = self.out / "load-summary.json"
        connection = patch("vdbanalytics.load.connect")
        self.addCleanup(connection.stop)
        self.connection = connection.start().return_value
        self.cur = self.connection.__enter__.return_value.cursor.return_value.__enter__.return_value
        self.cur.execute.return_value.fetchall.return_value = []

    def run_load(self):
        return load(self.records, self.events, None, self.out)

    def test_smoke_batches_and_reports(self):
        result = self.run_load()
        self.assertEqual(json.loads(self.summary.read_text()), result)
        self.assertEqual((result["records_loaded"], result["events_loaded"],
                          result["rows_rejected"]), (3, 2, 1))
        self.assertEqual(json.loads(self.report.read_text())["source_line"], 4)
        writes = [call.args for call in self.cur.executemany.call_args_list]
        self.assertEqual([len(rows) for sql, rows in writes if sql == RECORD_SQL], [3])
        self.assertEqual([len(rows) for sql, rows in writes if sql == EVENT_SQL], [2])
        self.assertEqual(sum(sql.startswith("INSERT INTO collections ") for sql, _ in writes), 1)

    def test_rejections_never_set_dimensions_or_disclose_collection(self):
        record = dict(collection="private-name", text=None, embedding=[1, 2, 3])
        rows = [dict(record, record_id="a"),
                dict(record, record_id="a", embedding=[1] * 9, expected_dimension=9),
                dict(record, record_id="b", expected_dimension=3),
                dict(record, record_id="c", expected_dimension=4),
                dict(record, record_id="d", embedding=[10**400]),
                dict(record, record_id="c", expected_dimension=3)]
        self.records = self.out / "in.jsonl"
        self.records.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
        self.assertEqual(self.run_load()["records_loaded"], 3)
        rejected = self.report.read_text()
        self.assertNotIn("private-name", rejected)
        self.assertEqual([json.loads(r)["source_line"] for r in rejected.splitlines()], [2, 4, 5])

    @patch("vdbanalytics.load.BATCH_SIZE", 1)
    def test_dimension_rejections_cover_rows_before_and_after_declaration(self):
        row = dict(text=None, collection="support")
        records = [
            dict(row, record_id="early", embedding=[1]),
            dict(row, record_id="declaration", embedding=[1, 2], expected_dimension=2),
            dict(row, record_id="later", embedding=[1, 2, 3]),
            dict(row, record_id="missing", embedding=None),
            dict(row, record_id="match", embedding=[1, 2]),
            dict(row, record_id="other", collection="other", embedding=[1, 2, 3],
                 expected_dimension=3),
        ]
        self.records = self.out / "records.jsonl"
        self.records.write_text("\n".join(map(json.dumps, records)), encoding="utf-8")

        result = self.run_load()
        self.assertEqual((result["records_loaded"], result["rows_rejected"]), (4, 2))
        rejections = [json.loads(line) for line in self.report.read_text().splitlines()]
        self.assertEqual(
            [(r["source_line"], r["reason"]) for r in rejections],
            [(1, "embedding dimension mismatch: expected 2, got 1"),
             (3, "embedding dimension mismatch: expected 2, got 3")],
        )
        writes = [call.args for call in self.cur.executemany.call_args_list]
        self.assertEqual([p[1] for sql, rows in writes if sql == RECORD_SQL for p in rows],
                         ["declaration", "missing", "match", "other"])
        rejection_inserts = [p for sql, rows in writes if "INSERT INTO load_rejections" in sql
                             for p in rows]
        self.assertEqual(rejection_inserts, [
            (result["run_id"], "records", r["source_line"], r["reason"]) for r in rejections
        ])

    def test_no_dimension_is_inferred_from_undeclared_vectors(self):
        row = dict(collection="support", text=None)
        self.records = self.out / "records.jsonl"
        self.records.write_text("\n".join(map(json.dumps, [
            dict(row, record_id="one", embedding=[1]),
            dict(row, record_id="two", embedding=[1, 2]),
            dict(row, record_id="bad_declaration", embedding=[1], expected_dimension=3),
        ])), encoding="utf-8")
        result = self.run_load()
        self.assertEqual((result["records_loaded"], result["rows_rejected"]), (2, 1))
        self.assertEqual(json.loads(self.report.read_text())["reason"],
                         "embedding dimension mismatch: expected 3, got 1")

    def test_timestamps_sent_to_database_are_utc(self):
        self.records = self.out / "records.jsonl"
        self.events = self.out / "events.jsonl"
        stamp = "2026-12-03T01:30:00+05:30"
        self.records.write_text(json.dumps(
            dict(collection="support", record_id="a", text=None, embedding=None,
                 created_at=stamp, updated_at=stamp)), encoding="utf-8")
        self.events.write_text(json.dumps(
            dict(collection="support", actor="a", operation="query", timestamp=stamp)),
            encoding="utf-8")
        self.run_load()
        writes = [call.args for call in self.cur.executemany.call_args_list]
        record_params = next(rows[0] for sql, rows in writes if sql == RECORD_SQL)
        event_params = next(rows[0] for sql, rows in writes if sql == EVENT_SQL)
        for stamp in (record_params[5], record_params[6], event_params[1]):
            self.assertEqual(stamp, datetime(2026, 12, 2, 20, tzinfo=timezone.utc))
            self.assertIs(stamp.tzinfo, timezone.utc)

    @patch("vdbanalytics.load.BATCH_SIZE", 1)
    def test_previous_batches_are_checked_for_duplicate_ids(self):
        self.cur.execute.return_value.fetchall.side_effect = [
            [], [("support", "faq-2")], [], [], [("event-2",)]
        ]
        result = self.run_load()
        self.assertEqual((result["records_loaded"], result["events_loaded"]), (2, 1))
        lines = [json.loads(r)["source_line"] for r in self.report.read_text().splitlines()]
        self.assertEqual(lines, [2, 4, 2])

    def test_failed_publication_rolls_back_transaction_and_restores_files(self):
        self.report.write_text("prior report")
        self.summary.write_text("prior summary")
        replace = Path.replace

        def locked(path, target):
            if path.name == self.summary.name and target == self.summary:
                raise PermissionError("locked")
            return replace(path, target)

        with patch.object(Path, "replace", locked), self.assertRaises(PermissionError):
            self.run_load()
        self.assertIs(self.connection.__exit__.call_args.args[0], PermissionError)
        self.assertEqual(self.report.read_text(), "prior report")
        self.assertEqual(self.summary.read_text(), "prior summary")

    def test_failed_commit_restores_old_report_and_retracts_new_summary(self):
        self.report.write_text("prior")
        self.connection.__exit__.side_effect = psycopg.OperationalError()
        with self.assertRaises(psycopg.OperationalError):
            self.run_load()
        self.assertEqual(self.report.read_text(), "prior")
        self.assertFalse(self.summary.exists())

    def test_cli_distinguishes_failures_without_exposing_driver_messages(self):
        args = ["vdbanalytics", "load", "--data", "r", "--log", "e"]
        for error, label in [(RuntimeError, "Unexpected loader"), (psycopg.Error, "Database"),
                             (PermissionError, "File")]:
            with self.subTest(error=error), patch("sys.argv", args), \
                    patch("sys.stderr", new_callable=io.StringIO) as err, \
                    patch("vdbanalytics.__main__.load", side_effect=error("details")):
                self.assertEqual(main(), 1)
                self.assertIn(label, err.getvalue())
                if error is not PermissionError:
                    self.assertNotIn("details", err.getvalue())
