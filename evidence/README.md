# Run records

Raw outputs saved during the AWS EC2 runs (December 4, 2026) and local reviews. They
are kept as recorded; numbers quoted in the main README come from these files.

| Record | What it shows |
|---|---|
| [`hdfs/full-20261204T182218468118Z/`](hdfs/full-20261204T182218468118Z/run_status.json) | Full two-month Spark scan on HDFS input: 41,474,517 rows read, 41,468,602 accepted (141 invalid distance, 5,720 invalid money, 54 invalid duration) in 819.93 Spark seconds on one t3.large host |
| [`hdfs/sample-20261204T181638738296Z/`](hdfs/sample-20261204T181638738296Z/run_status.json) | 1% sample through HDFS → Spark → DuckDB, every zone-hour cell reconciled against the trip fact (Spark 76.62 s) |
| [`aws/notice-fix/`](aws/notice-fix/tests.txt) | 50 tests passed on EC2 against live MySQL and MongoDB, plus health, container and source-hash checks |
| [`aws/screenshots/`](aws/screenshots/) | The deployed dashboard and live-database panel on EC2 (an earlier version of the assistant) |
| [`rag_review/`](rag_review/REVIEW.md) | RAG development review: 20 fixed questions, before/after retrieval, raw model answers, and the offline replay of the sentence-level citation check (14 of 18 accepted, both known factual errors rejected) |
| [`spark_stages.json`](spark_stages.json), [`runtime_versions.txt`](runtime_versions.txt) | Spark stage summary and runtime versions |

Spark event-log directories were empty in the downloaded archive, so no replayable
event trace is included. Hadoop ran one DataNode with Spark `local[2]`: this shows
processing on one host, not multi-node scaling.
