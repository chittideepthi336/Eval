"""Load validated JSONL records and access events into local PostgreSQL."""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from contextlib import ExitStack
from itertools import islice
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import psycopg

from .inputs import EVENT_FIELDS, RECORD_FIELDS, InputError, event, iter_jsonl, load_mapping, record


SETUP_SQL = """
CREATE TABLE IF NOT EXISTS load_runs (
    run_id text PRIMARY KEY,
    loaded_at timestamptz NOT NULL DEFAULT now(),
    record_count integer NOT NULL,
    event_count integer NOT NULL,
    rejected_count integer NOT NULL
);
CREATE TABLE IF NOT EXISTS load_collections (
    run_id text NOT NULL REFERENCES load_runs (run_id),
    collection_id text NOT NULL REFERENCES collections (collection_id),
    expected_dimension integer CHECK (expected_dimension > 0),
    PRIMARY KEY (run_id, collection_id)
);
CREATE TABLE IF NOT EXISTS load_rejections (
    run_id text NOT NULL REFERENCES load_runs (run_id),
    input_kind text NOT NULL,
    source_line integer NOT NULL,
    reason text NOT NULL,
    PRIMARY KEY (run_id, input_kind, source_line)
);
ALTER TABLE records ADD COLUMN IF NOT EXISTS load_id text;
ALTER TABLE access_events ADD COLUMN IF NOT EXISTS load_id text;
CREATE INDEX IF NOT EXISTS records_load_id_idx ON records (load_id);
CREATE INDEX IF NOT EXISTS access_events_load_id_idx ON access_events (load_id);
"""


def connect() -> psycopg.Connection:
    password = os.environ.get("PGVECTOR_DB_PASSWORD")
    if not password:
        raise InputError("Set PGVECTOR_DB_PASSWORD in this shell before running the loader")
    return psycopg.connect(
        host=os.environ.get("PGVECTOR_DB_HOST", "127.0.0.1"),
        port=int(os.environ.get("PGVECTOR_DB_PORT", "5432")),
        dbname=os.environ.get("PGVECTOR_DB_NAME", "vector_analytics"),
        user=os.environ.get("PGVECTOR_DB_USER", "vector_analytics"),
        password=password,
        connect_timeout=10,
    )


BATCH_SIZE = 256
DIMENSION_MISMATCH = "embedding dimension mismatch"
RECORD_SQL = """INSERT INTO records
   (collection_id, record_id, content, embedding, metadata, created_at,
    updated_at, source_id, source_status, source_version,
    indexed_source_version, load_id)
   VALUES (%s, %s, %s, %s::vector, %s::jsonb, %s, %s, %s, %s, %s, %s, %s)
   ON CONFLICT (collection_id, record_id) DO UPDATE SET
     content = EXCLUDED.content, embedding = EXCLUDED.embedding,
     metadata = EXCLUDED.metadata, created_at = EXCLUDED.created_at,
     updated_at = EXCLUDED.updated_at, source_id = EXCLUDED.source_id,
     source_status = EXCLUDED.source_status,
     source_version = EXCLUDED.source_version,
     indexed_source_version = EXCLUDED.indexed_source_version,
     load_id = EXCLUDED.load_id"""
EVENT_SQL = """INSERT INTO access_events
   (event_id, occurred_at, actor_id, collection_id, operation,
    records_returned, returned_ids, end_user_id, actor_type,
    source_line, load_id)
   VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s)
   ON CONFLICT (event_id) DO UPDATE SET
     occurred_at = EXCLUDED.occurred_at, actor_id = EXCLUDED.actor_id,
     collection_id = EXCLUDED.collection_id,
     operation = EXCLUDED.operation,
     records_returned = EXCLUDED.records_returned,
     returned_ids = EXCLUDED.returned_ids,
     end_user_id = EXCLUDED.end_user_id,
     actor_type = EXCLUDED.actor_type,
     source_line = EXCLUDED.source_line, load_id = EXCLUDED.load_id"""


def _declared_dimensions(path, mapping):
    """Find usable declarations before checking records that precede them."""
    declared = {}
    seen_by_collection = {}
    for row in iter_jsonl(path, RECORD_FIELDS, mapping):
        if row.error:
            continue
        value = row.value or {}
        collection = value.get("collection")
        if isinstance(collection, str) and collection.strip() in declared:
            continue
        try:
            item = record(value)
        except InputError:
            continue
        collection = item["collection"]
        dimension = item["expected_dimension"]
        vector = item["embedding"]
        if dimension is not None and vector is not None and len(vector) != dimension:
            continue
        seen = seen_by_collection.setdefault(collection, set())
        if item["record_id"] in seen:
            continue
        if dimension is None:
            seen.add(item["record_id"])
        else:
            declared[collection] = dimension
            del seen_by_collection[collection]
    return declared


def _record_batch(cur, run_id, items, dimensions, rejected, declared):
    # Only look up keys in this batch. Earlier batches are visible in this transaction.
    seen = set(cur.execute(
        """SELECT collection_id, record_id FROM records WHERE load_id = %s
           AND (collection_id, record_id) IN (SELECT * FROM unnest(%s::text[], %s::text[]))""",
        (run_id, [item["collection"] for _, item in items],
         [item["record_id"] for _, item in items])
    ).fetchall())
    params = []
    for line, item in items:
        collection = item["collection"]
        key = collection, item["record_id"]
        if key in seen:
            rejected.append((line, "duplicate record_id within collection in this input"))
            continue
        dimension = item["expected_dimension"]
        expected = declared.get(collection, dimension)
        vector = item["embedding"]
        if vector is not None and expected is not None and len(vector) != expected:
            rejected.append((line, f"{DIMENSION_MISMATCH}: expected {expected}, got {len(vector)}"))
            continue
        if dimension is not None and expected != dimension:
            rejected.append((line, "expected_dimension conflicts with collection declaration"))
            continue
        seen.add(key)
        dimensions[collection] = declared.get(collection)
        params.append((
            collection, item["record_id"], item["text"],
            json.dumps(item["embedding"]) if item["embedding"] is not None else None,
            json.dumps(item["metadata"]), item["created_at"], item["updated_at"],
            item["source_id"], item["source_status"], item["source_version"],
            item["indexed_source_version"], run_id
        ))
    return params


def _event_batch(cur, run_id, items, dimensions, rejected):
    seen = {row[0] for row in cur.execute(
        "SELECT event_id FROM access_events WHERE load_id = %s AND event_id = ANY(%s::text[])",
        (run_id, [item["event_id"] for _, item in items])
    ).fetchall()}
    params = []
    for line, item in items:
        if item["event_id"] in seen:
            rejected.append((line, "duplicate event_id in this input"))
            continue
        seen.add(item["event_id"])
        dimensions.setdefault(item["collection"], None)
        params.append((
            item["event_id"], item["occurred_at"], item["actor_id"], item["collection"],
            item["operation"], item["records_returned"],
            json.dumps(item["returned_ids"]) if item["returned_ids"] is not None else None,
            item["end_user_id"], item["actor_type"], line, run_id
        ))
    return params


def _load_rows(cur, run_id, path, kind, mapping, dimensions, report):
    if kind == "records":
        required, sql = RECORD_FIELDS, RECORD_SQL
        declared = _declared_dimensions(path, mapping)
    else:
        required, sql = EVENT_FIELDS, EVENT_SQL
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            while block := stream.read(1024 * 1024):
                digest.update(block)
        file_id = digest.hexdigest()

    loaded = skipped = 0
    rows = iter_jsonl(path, required, mapping)
    while batch := list(islice(rows, BATCH_SIZE)):
        items, rejected = [], []
        for row in batch:
            if row.error:
                rejected.append((row.line, row.error))
                continue
            try:
                value = row.value or {}
                item = record(value) if kind == "records" else event(value, row.line, file_id)
                items.append((row.line, item))
            except InputError as exc:
                rejected.append((row.line, str(exc)))

        if items:
            new = {item["collection"] for _, item in items if item["collection"] not in dimensions}
            if kind == "records":
                params = _record_batch(cur, run_id, items, dimensions, rejected, declared)
            else:
                params = _event_batch(cur, run_id, items, dimensions, rejected)
            collections = new.intersection(dimensions)
            if collections:
                cur.executemany(
                    "INSERT INTO collections (collection_id) VALUES (%s) "
                    "ON CONFLICT (collection_id) DO NOTHING", [(c,) for c in sorted(collections)]
                )
            if params:
                cur.executemany(sql, params)
                loaded += len(params)
        if rejected:
            rejected.sort()
            cur.executemany(
                "INSERT INTO load_rejections (run_id, input_kind, source_line, reason) "
                "VALUES (%s, %s, %s, %s)",
                [(run_id, kind, line, reason) for line, reason in rejected]
            )
            for line, reason in rejected:
                report.write(json.dumps({"input_kind": kind, "source_line": line,
                                         "reason": reason}) + "\n")
            skipped += len(rejected)
    return loaded, skipped


def _store(cur, run_id, data, log, mapping, report):
    cur.execute(SETUP_SQL)
    cur.execute(
        "INSERT INTO load_runs (run_id, record_count, event_count, rejected_count) "
        "VALUES (%s, 0, 0, 0)", (run_id,)
    )
    dimensions = {}
    records, bad_records = _load_rows(cur, run_id, data, "records", mapping["records"],
                                      dimensions, report)
    events, bad_events = _load_rows(cur, run_id, log, "events", mapping["events"],
                                    dimensions, report)
    if dimensions:
        cur.executemany(
            "INSERT INTO load_collections (run_id, collection_id, expected_dimension) "
            "VALUES (%s, %s, %s)",
            ((run_id, collection, dim) for collection, dim in dimensions.items())
        )
    rejected = bad_records + bad_events
    cur.execute(
        "UPDATE load_runs SET record_count = %s, event_count = %s, "
        "rejected_count = %s WHERE run_id = %s", (records, events, rejected, run_id)
    )
    return {"run_id": run_id, "records_loaded": records, "events_loaded": events,
            "rows_rejected": rejected}


def load(data: Path, log: Path, mapping_path: Path | None, out: Path) -> dict[str, Any]:
    """Publish both reports before commit and restore earlier files on failure."""
    inputs = [path for path in (data, log, mapping_path) if path is not None]
    for path in inputs:
        if not path.is_file():
            raise InputError(f"Input file not found: {path}")
    mapping = load_mapping(mapping_path)
    out.mkdir(parents=True, exist_ok=True)
    targets = (out / "rejected.jsonl", out / "load-summary.json")
    for target in targets:
        if target.exists() and (not target.is_file() or any(target.samefile(p) for p in inputs)):
            raise InputError(f"Invalid output file: {target}")
    run_id = uuid.uuid4().hex
    with TemporaryDirectory(dir=out) as directory, ExitStack() as rollback:
        stage = Path(directory)
        with connect() as conn:
            with conn.cursor() as cur, (stage / targets[0].name).open("w", encoding="utf-8") as report:
                summary = _store(cur, run_id, data, log, mapping, report)
            summary["rejected_path"] = str(targets[0])
            (stage / targets[1].name).write_text(
                json.dumps(summary, indent=2) + "\n", encoding="utf-8"
            )
            for target in targets:
                if target.exists():
                    backup = target.replace(stage / (target.name + ".bak"))
                    rollback.callback(backup.replace, target)
                staged = stage / target.name
                staged.replace(target)
                rollback.callback(target.replace, staged)
        rollback.pop_all()
    return summary
