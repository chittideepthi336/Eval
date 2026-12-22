# Record queries submitted through the dashboard

> Superseded planning assumption. The assessment requires analysis of a supplied query log and a new log at the walkthrough. Dashboard submissions alone cannot satisfy that requirement. See [Team A assessment guide](../team-a-assessment-guide.md).

The first version records the duration, returned row count, and errors of queries submitted through its SQL editor. It combines that history with table and index sizes to support a local demo. Capturing activity from every database client would require a separate collection path and a policy for how to identify and display those queries.
