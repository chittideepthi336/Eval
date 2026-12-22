# pgvector monitoring dashboard project split

> Superseded planning draft. The assessment supplied later assigns Rahul and Deepti to Team A and makes data quality, governance, and usage behavior the required scope. The SQL editor and dashboard described below are optional. Use [Team A assessment guide](team-a-assessment-guide.md) for the current plan.

The first version is a local dashboard for one operator. It uses a seeded PostgreSQL database with pgvector and provides a SQL editor, query results, query history, and vector storage metrics.

## Part 1 · Dashboard and analytics

Suggested owner: you.

- Build the SQL editor, sample query picker, and Run button. Include a vector similarity example supplied by Part 2.
- Build the results table and show execution time, returned rows, and errors. Handle the loading, empty result, and failure states. Indicate when a result hits the row limit and there are more rows.
- Build the query history view and a chart of query duration over time.
- Show the table and index sizes supplied by the backend.
- Build screens against sample responses while Part 2 implements the API.

## Part 2 · pgvector database and backend

Suggested owner: your friends.

- Set up local PostgreSQL and pgvector. Seed a vector table with short labeled documents and synthetic embeddings, and create a cosine distance index.
- Supply sample SQL that ranks documents by cosine distance and document how to start the local database and API. [pgvector cosine distance reference](https://github.com/pgvector/pgvector#querying).
- Run one read-only statement per submission. Enforce a server side timeout and a cap on returned rows. Return columns, rows, duration, and errors in a form the dashboard can display.
- Persist successful and failed query runs and serve their history after a restart.
- Collect vector table and index sizes and expose them through the API.

## Where the two parts meet

Agree on example responses for these proposed endpoints before working in parallel. Keep PostgreSQL access in Part 2 and have Part 1 call the API.

| Proposed endpoint | Sends or returns |
| --- | --- |
| `POST /api/queries` | Receives SQL. Returns a run ID and duration in milliseconds. On success, returns columns, rows, and whether the result is truncated. On failure, returns an error. |
| `GET /api/query-history` | Returns run IDs, query text, timestamps, status, duration, returned row count, and error details where applicable. |
| `GET /api/storage` | Returns vector table and index names with sizes in bytes. The dashboard formats the units for display. |

## Proposed implementation defaults

- Keep both parts in this repository. Put the React and Vite dashboard in `frontend/` and the Python and FastAPI service in `backend/`.
- Provide a Docker Compose definition for the seeded PostgreSQL and pgvector database. Keep the backend connection configurable so it can also use a teammate's local demo instance.
- Start with a five second statement timeout and a 200 row response cap. Show how many rows the API returned so the operator can distinguish a capped result from a full result. [PostgreSQL statement timeout documentation](https://www.postgresql.org/docs/current/runtime-config-client.html#GUC-STATEMENT-TIMEOUT).
- Run editor queries under a dedicated database role with read access to demo data. Use separate application permissions to write query history, including after a query fails. [PostgreSQL transaction access modes](https://www.postgresql.org/docs/current/sql-set-transaction.html).

## Shared demo

Start with the seeded database. Load the supplied cosine similarity query, run it from the editor, and show its results and duration. Submit a query that fails, restart the app, and show both attempts in the history. Open the storage view and identify the demo table and its vector index.
