# AI-use disclosure

We used AI for planning, documentation research, and implementation assistance. It helped draft and review the loader, metric checks, JSON outputs, HTML reports, synthetic generator, testing code, and submission documents. AI also ran local pgvector and Git workflows when authorized.

The evaluation uses generated answer keys, live pgvector checks, and unit tests as evidence. The team directed the service own-history and 20-event operation-share policies. Seed 42 was used for development. The frozen policy was evaluated once on held-out seed 101. Synthetic known-answer results are reported separately from the unseen-input walkthrough exercise.

We corrected several AI-derived assumptions after review. Record age and verified staleness are separate, baselines use earlier days only, and exact pairs count toward near-duplicate truth when the answer key labels both. The [decision log](decision-log.md) records the corrections and trade-offs. Each student should verify and be able to explain the part they present.
