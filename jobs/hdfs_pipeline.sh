#!/usr/bin/env bash
set -euo pipefail

# Run from the project root on an EMR primary node or another Hadoop/Spark host.
# Set HADOOP_CONF_DIR to the live cluster configuration when required.
input_dir=${1:-data/raw}
run_id=${2:-$(date -u +%Y%m%dT%H%M%SZ)}
[[ "$run_id" =~ ^[A-Za-z0-9_-]+$ ]] || { echo "Invalid run ID" >&2; exit 2; }
master=${SPARK_MASTER:-yarn}
output_filesystem=${SPARK_OUTPUT_FILESYSTEM:-hdfs}
destination="hdfs:///tmp/uber-nyc-$run_id"
local_output="build/hdfs/$run_id"

[[ "$(hdfs getconf -confKey fs.defaultFS | tail -n 1)" == hdfs://* ]] || {
  echo 'Configure a running HDFS NameNode and DataNode first.' >&2
  exit 2
}
mkdir -p "$local_output"
shopt -s nullglob
files=("$input_dir"/*.parquet)
(( ${#files[@]} > 0 )) || { echo "No Parquet files under $input_dir" >&2; exit 2; }
hdfs dfs -mkdir -p "${destination%/*}"
hdfs dfs -mkdir "$destination"
hdfs dfs -mkdir "$destination/raw"
hdfs dfs -put "${files[@]}" "$destination/raw/"
hdfs dfs -ls "$destination/raw" | tee "$local_output/hdfs_input.txt"
if [[ "$output_filesystem" == local ]]; then
  # A small HDFS demo volume may have room for input only.
  spark_output="file://$(cd "$local_output" && pwd)"
elif [[ "$output_filesystem" == hdfs ]]; then
  spark_output="$destination/output"
else
  echo 'SPARK_OUTPUT_FILESYSTEM must be hdfs or local.' >&2
  exit 2
fi
spark-submit --master "$master" --deploy-mode client jobs/spark_etl.py \
  --input "$destination/raw" --output "$spark_output" \
  --metrics-json "$local_output/spark_metrics.json" 2>&1 | tee "$local_output/spark.log"
if [[ "$output_filesystem" == hdfs ]]; then
  hdfs dfs -count "$destination/output/"* | tee "$local_output/hdfs_output.txt"
  hdfs dfs -get "$destination/output/curated" "$local_output/"
  hdfs dfs -get "$destination/output/zone_hour" "$local_output/"
else
  du -sh "$local_output/curated" "$local_output/zone_hour" "$local_output/quarantine" \
    | tee "$local_output/local_output.txt"
fi
python -m src.pipeline --input "$local_output/curated" \
  --spark-zone-hour "$local_output/zone_hour" --db "$local_output/warehouse.duckdb" \
  | tee "$local_output/warehouse.log"

