# Record queries submitted through the dashboard

The first version records the duration, returned row count, and errors of queries submitted through its SQL editor. It combines that history with table and index sizes to support a local demo. Capturing activity from every database client would require a separate collection path and a policy for how to identify and display those queries.
