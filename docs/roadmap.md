# Portability roadmap

Team A starts with PostgreSQL and pgvector. A common adapter should expose collections, record IDs, vectors, text and metadata, source lineage, and normalized access events. The metric engine should receive these canonical records rather than database-specific query results. Missing fields must be recorded as coverage gaps.

## Portable checks

Embedding validity, exact duplicate text, sensitive-content patterns, and source deletion/version checks can run on exported vectors, text and metadata. Actor and collection baselines can run on normalized event logs. These checks still depend on whether the source supplies text, lineage, actor IDs, timestamps and returned-record counts.

## Database-specific access

| Database | Record access | Monitoring and behavioral source |
| --- | --- | --- |
| PostgreSQL + pgvector | SQL tables and `vector` columns; pgvector distance operators. | `pg_stat_statements` tracks aggregated normalized statements. Configured PostgreSQL server logs can include database user and application name. For end-user attribution and returned record IDs, capture application events. [pgvector](https://github.com/pgvector/pgvector) · [PostgreSQL statistics](https://www.postgresql.org/docs/current/pgstatstatements.html) · [PostgreSQL logging](https://www.postgresql.org/docs/current/runtime-config-logging.html) |
| Pinecone Starter | API access to indexes, namespaces and records subject to read-unit limits. | Console performance metrics are documented, while Prometheus and Datadog monitoring require Builder or above. Enterprise includes audit logs, so a Starter deployment needs application-side events for behavioral attribution. Count read units for every scan or fetch used by metrics. [Pinecone monitoring](https://docs.pinecone.io/guides/production/monitor-performance) · [Pinecone plans](https://www.pinecone.io/pricing/) |
| Qdrant | Collections, points, vectors and payload through its API. | The `/metrics` endpoint supplies counters and performance measures. Slow-request logs and deployment-specific audit logging can add context; application events remain the reliable source for end-user and returned-record detail. [Qdrant monitoring](https://qdrant.tech/documentation/ops-monitoring/) · [Qdrant logging responsibility](https://qdrant.tech/documentation/shared-responsibility/) |
| Milvus | Collections, entities, vectors and metadata through its API. | Configurable access logs can include user, method, collection, status and duration. Choose a log format that preserves fields needed by the metric engine. Application events fill any end-user attribution gap. [Milvus access-log documentation](https://milvus.io/docs/v2.4.x/configure_access_logs.md) |
| Weaviate | Collections, objects, vectors and properties through its API. | Prometheus metrics, structured logs, configurable slow-query logging, and RBAC authorization logs provide different slices of activity. Application events supply detailed retrieval outcomes. [Weaviate monitoring](https://docs.weaviate.io/deploy/configuration/monitoring) · [Weaviate logging](https://docs.weaviate.io/deploy/configuration/logging) |

## Adapter interface

`list_collections()` gives collection IDs and declared dimensions. `stream_records(collection, cursor)` yields canonical records in batches. `stream_events(start, end)` yields normalized access events or a stated coverage gap. `capabilities()` declares which fields and log sources are available. The metric engine computes the same formulas on these canonical streams; each adapter handles pagination, rate limits and database-specific naming.

For Pinecone, include read-unit consumption in each scan cost estimate. For all systems, keep the distinction between database or service-account identity and the application's end-user identity. A reliable real-deployment behavior feed should be emitted at the application gateway or retrieval service with actor, end-user when available, collection, operation, timestamp, result count and request ID.
