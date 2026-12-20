Single-host HDFS and Spark demonstration

Run commands from uber_nyc_project on the AWS Linux host.
This configuration creates one HDFS NameNode and one DataNode on the same EC2
instance. Replication is 1. It demonstrates HDFS, not a multi-host production
cluster. HDFS RPC and data-transfer ports stay on the Docker network; the
NameNode web UI binds only to 127.0.0.1:9870.

Memory plan for the current 8 GiB host:
  Stop Ollama during the batch work: sudo docker compose stop ollama
  Hadoop daemon containers: 768 MiB each, with 384 MiB JVM heaps.
  Spark: one local process with two worker threads; 3 GiB driver heap,
         4 GiB container limit, 48 shuffle partitions.
  Start Ollama again afterward: sudo docker compose --profile llm up -d ollama

Setup and verification:
  python3 bigdata/run.py setup
  python3 bigdata/run.py sample
  python3 bigdata/run.py full

The setup command pulls apache/hadoop:3.4.2 and apache/spark:3.5.3, starts the
HDFS services, and requires one live DataNode before returning successfully.
Images and data require outbound Internet access. The December 4, 2026 EC2 sample and full runs passed; see
the dated evidence/hdfs folders. The configuration-only check is separate.

The sample command stages BOTH bundled monthly sample files into HDFS, runs
the existing Spark ETL with HDFS input AND output, checks filesystem blocks,
copies curated/zone-hour/quarantine output locally, and loads a SEPARATE DuckDB
warehouse. The loader compares every imported aggregate cell to its trip fact.
The application warehouse at build/warehouse.duckdb is not replaced.

The full command downloads BOTH official full monthly files, stages them in
HDFS and executes the existing Spark quality/zone-hour aggregation pipeline
with --aggregates-only: only the zone-hour rollup is written back to HDFS. The
rollup is copied to build/full_zone_hour/ and the warehouse is rebuilt with it as
fact_zone_hour_full, reconciled with Spark's totals (src/pipeline.load_full_rollup).
It compares Spark's input count with an independent sum
of the Parquet metadata row counts. It records totals, quality counts, time,
exit status and requested event-log location. No event files were present in
the downloaded evidence; the supplied logs and metrics support the run results. It does NOT write all 41M curated trip records: trip-level analysis stays on
the 1% sample, while the zone-hour views can switch to all trips. The December 4
evidence predates this change and used --validate-only.

Results:
  evidence/hdfs/<run-id>/run_status.json   Only status=passed means success.
  evidence/hdfs/<run-id>/spark_metrics.json
  evidence/hdfs/<run-id>/spark.log
  evidence/hdfs/<run-id>/spark-events/
  evidence/hdfs/<sample-run-id>/warehouse_quality.json
  evidence/hdfs/<sample-run-id>/warehouse.log
  build/bigdata/<sample-run-id>/warehouse.duckdb

The pipeline quality report for already-curated sample input counts accepted
rows only. Keep Spark's original-input quality report alongside it, including
rejected rows. Both facts are needed to explain the accounting.

For a run that should survive an SSH disconnect:
  mkdir -p evidence/hdfs
  nohup python3 -u bigdata/run.py full > evidence/hdfs/full-console.log 2>&1 < /dev/null &
  tail -n 40 evidence/hdfs/full-console.log
Do this only after setup and the sample run succeed. Ensure sudo docker works
without an interactive password prompt first. Do not start multiple batch runs.

After preserving evidence, HDFS daemons can be stopped without deleting volumes:
  sudo docker compose -f bigdata/compose.yaml stop
Do not remove volumes until their files are no longer needed.

Configuration references:
https://github.com/apache/hadoop/tree/docker-hadoop-3.4.2
https://hadoop.apache.org/docs/r3.4.2/hadoop-project-dist/hadoop-common/SingleCluster.html
https://spark.apache.org/docs/3.5.3/submitting-applications.html

Audit fields in this revision:
  scope: sample | full | unspecified (the HDFS sample runner passes sample)
  scope_basis: explicit argument or known bundled-sample path
  input_path: actual input directory
  input_is_bundled_sample: path check only, never a full-volume claim
  warehouse_loaded: true after the warehouse replacement succeeds
Older captured AWS manifests are unchanged. They use sample_only as a path check;
use their enclosing run_status.json to determine the original run's scope.
