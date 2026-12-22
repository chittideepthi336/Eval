# Vector database analytics

Team A analyzes a pgvector dataset and its access log to report data quality, governance and usage behavior.

## Language

**Collection**:
A named group of vector records and the unit for a scorecard summary. Team A must map this term to the supplied data format.

**Vector Record**:
An item in a **Collection** with an embedding and any associated text or metadata.

**Actor**:
An identity recorded for an operation in the access log, such as a database role or application service account.

**End User**:
The person on whose behalf an **Actor** may act, when the application supplies that attribution.

**Baseline**:
A reference distribution of earlier or peer activity used to judge a current observation.

**Finding**:
An explainable result of a metric crossing its documented threshold, tied to a **Collection**, **Vector Record** or **Actor**.

**Scorecard**:
A per-**Collection** summary of metric values and counts with a ranked list of **Actors** by risk.
