# Vector database monitoring and analytics

One local operator uses the dashboard to query a demo vector database and inspect its storage and query activity.

## Language

**Demo Database**:
The local database preloaded with sample vectors for experiments and demonstrations.

**Demo Document**:
A short text with a category label and a synthetic vector in the **Demo Database**. Related documents provide recognizable results in the sample similarity query.

**Query Run**:
One attempt to execute a SQL query from the dashboard. Two submissions of the same SQL are two separate runs.

**Query History**:
The record of completed **Query Runs**, including their duration, returned row count, and any error. It remains available after a restart.

**Vector Storage Summary**:
A view of the storage used by vector tables and their indexes in the **Demo Database**.
