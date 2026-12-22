CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS collections (
    collection_id text PRIMARY KEY,
    expected_dimension integer CHECK (expected_dimension > 0)
);

CREATE TABLE IF NOT EXISTS records (
    collection_id text NOT NULL REFERENCES collections (collection_id),
    record_id text NOT NULL,
    content text,
    embedding vector,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz,
    updated_at timestamptz,
    source_id text,
    source_status text,
    source_version text,
    indexed_source_version text,
    PRIMARY KEY (collection_id, record_id)
);

CREATE TABLE IF NOT EXISTS access_events (
    event_id text PRIMARY KEY,
    occurred_at timestamptz NOT NULL,
    actor_id text NOT NULL,
    collection_id text NOT NULL REFERENCES collections (collection_id),
    operation text NOT NULL,
    records_returned integer CHECK (records_returned >= 0),
    returned_ids jsonb,
    end_user_id text,
    actor_type text,
    source_line integer CHECK (source_line > 0)
);

CREATE INDEX IF NOT EXISTS access_events_actor_time_idx
    ON access_events (actor_id, occurred_at);

CREATE INDEX IF NOT EXISTS access_events_collection_time_idx
    ON access_events (collection_id, occurred_at);
