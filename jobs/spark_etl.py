"""Spark 3.5 / Java 11 scalable ETL. Works with local, HDFS and s3:// paths on EMR.
spark-submit jobs/spark_etl.py --input data/sample --output build/spark
Use --validate-only to execute transformations/aggregations without writing Parquet.
Use --aggregates-only to write only the zone-hour rollup (the full two-month run:
a few hundred thousand rows instead of 41 million curated trips).
Raw input without source_row receives content-hash + duplicate-ordinal IDs, preserving
identical records. File names remain in the ID, preventing cross-month collisions.
"""

import argparse
import json
import os
import time
from pathlib import Path

from pyspark.sql import SparkSession, Window
from pyspark.sql import functions as F


def run(a):
    """Read trips, apply the quality rules, aggregate by zone-hour and write the chosen outputs."""
    start = time.time()
    spark = (
        SparkSession.builder.appName("UberNYC-ETL")
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.shuffle.partitions", str(a.shuffle_partitions))
        .config("spark.sql.parquet.enableVectorizedReader", str(os.name != "nt").lower())
        .getOrCreate()
    )
    spark.sparkContext.setLogLevel("WARN")
    # Explicit leaf paths also avoid Windows' optional Hadoop directory native API.
    local_path = Path(a.input)
    paths = [p.resolve().as_uri() for p in local_path.glob("*.parquet")] if local_path.is_dir() else [a.input]
    raw = spark.read.option("mergeSchema", "true").parquet(*paths)
    if "source_file" not in raw.columns:
        raw = raw.withColumn("source_file", F.regexp_extract(F.input_file_name(), r"([^/]+)$", 1))
    # Filter first so rejected records do not pay the identity shuffle cost.
    needs_source_identity = "source_row" not in raw.columns
    identity_fields = sorted(raw.columns)
    if "cbd_congestion_fee" not in raw.columns:
        raw = raw.withColumn("cbd_congestion_fee", F.lit(None).cast("double"))
    # December schema lacks the CBD column; mergeSchema preserves nulls.
    reason = F.when(
        F.col("hvfhs_license_num").isNull() | ~F.col("hvfhs_license_num").isin("HV0003", "HV0005"),
        "other_provider",
    )
    reason = reason.when(
        F.col("pickup_datetime").isNull() | F.col("dropoff_datetime").isNull(),
        "missing_timestamp",
    )
    reason = reason.when(
        (F.year("pickup_datetime") * 100 + F.month("pickup_datetime"))
        != F.regexp_replace(F.substring("source_file", 16, 7), "-", "").cast("int"),
        "out_of_month",
    )
    reason = reason.when(
        (F.col("dropoff_datetime") <= F.col("pickup_datetime"))
        | F.col("trip_time").isNull()
        | (F.col("trip_time") <= 0)
        | (F.col("trip_time") > 21600),
        "invalid_duration",
    )
    reason = reason.when(
        F.col("trip_miles").isNull() | (F.col("trip_miles") < 0) | (F.col("trip_miles") > 200),
        "invalid_distance",
    )
    reason = reason.when(
        F.col("driver_pay").isNull()
        | (F.col("driver_pay") < 0)
        | F.col("base_passenger_fare").isNull()
        | (F.col("base_passenger_fare") < 0),
        "invalid_money",
    ).otherwise("accepted")
    staged = raw.withColumn("quality_reason", reason)
    wait = F.expr("timestampdiff(SECOND, request_datetime, pickup_datetime)") / F.lit(60.0)
    accepted = F.col("quality_reason") == "accepted"
    prepared = (
        staged.withColumn("wait_minutes", F.when(accepted & wait.between(0, 120), wait))
        .withColumn(
            "date_key",
            F.when(
                accepted,
                F.year("pickup_datetime") * 10000
                + F.month("pickup_datetime") * 100
                + F.dayofmonth("pickup_datetime"),
            ),
        )
        .withColumn("hour_key", F.when(accepted, F.hour("pickup_datetime")))
    )
    clean = (
        prepared.filter(accepted)
        .drop("quality_reason")
        .withColumn("pickup_month", F.date_format("pickup_datetime", "yyyy-MM"))
    )
    # Aggregate quality and accepted trip measures in one scan. Rejected rows
    # collapse by reason so they cannot create synthetic zone-hour cells.
    summary = prepared.withColumn("PULocationID", F.when(accepted, F.col("PULocationID")))
    summary = summary.withColumn("hvfhs_license_num", F.when(accepted, F.col("hvfhs_license_num")))
    grouped = (
        summary.groupBy(
            "quality_reason",
            "date_key",
            "hour_key",
            "PULocationID",
            "hvfhs_license_num",
        )
        .agg(
            F.count("*").alias("trips"),
            F.sum("driver_pay").alias("driver_pay_sum"),
            F.count("wait_minutes").alias("wait_observations"),
            F.sum("wait_minutes").alias("wait_minutes_sum"),
            F.sum("trip_time").alias("seconds_sum"),
            F.sum("base_passenger_fare").alias("base_fare_sum"),
            F.sum("trip_miles").alias("miles_sum"),
            F.sum("tips").alias("tips_sum"),
        )
        .cache()
    )
    quality = {
        row["quality_reason"]: row["rows"]
        for row in grouped.groupBy("quality_reason").agg(F.sum("trips").alias("rows")).collect()
    }
    agg = grouped.filter(accepted).drop("quality_reason")
    check = agg.agg(
        F.sum("trips").alias("trips"),
        F.sum("driver_pay_sum").alias("pay"),
        F.sum("wait_observations").alias("wait_n"),
    ).first()
    assert check["trips"] == quality.get("accepted", 0)
    result = {
        "input": a.input,
        "output": a.output,
        "input_rows": sum(quality.values()),
        "engine": spark.version,
        "quality": quality,
        "aggregate_trips": check["trips"],
        "driver_pay_sum": check["pay"],
        "valid_wait_rows": check["wait_n"],
        "seconds": round(time.time() - start, 2),
        "written": not a.validate_only,
        "outputs": []
        if a.validate_only
        else (["zone_hour"] if a.aggregates_only else ["curated", "zone_hour", "quarantine"]),
    }
    if a.aggregates_only:
        # Small rollup only; the cached grouping is reused, so no second scan of the input.
        agg.write.mode("overwrite").parquet(a.output + "/zone_hour")
        result["zone_hour_rows"] = agg.count()
    elif not a.validate_only:
        # Trip identities are needed only for curated records. Rollup validation
        # can group the original rows directly without a global identity shuffle.
        if needs_source_identity:
            attrs = [F.col(c) for c in identity_fields]
            clean = clean.withColumn(
                "_hash",
                F.sha2(F.to_json(F.struct(*attrs), {"ignoreNullFields": "false"}), 256),
            )
            clean = clean.withColumn(
                "_ordinal",
                F.row_number().over(Window.partitionBy("source_file", "_hash").orderBy("_hash")),
            )
            clean = clean.withColumn(
                "source_row",
                F.concat_ws(":", "_hash", F.col("_ordinal").cast("string")),
            ).drop("_hash", "_ordinal")
        clean.write.mode("overwrite").partitionBy("pickup_month").parquet(a.output + "/curated")
        agg.write.mode("overwrite").parquet(a.output + "/zone_hour")
        staged.filter("quality_reason<>'accepted'").write.mode("overwrite").parquet(a.output + "/quarantine")
    result["seconds"] = round(time.time() - start, 2)
    if a.metrics_json:
        Path(a.metrics_json).write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))
    spark.stop()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--input", required=True)
    p.add_argument("--output", default="build/spark")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--validate-only", action="store_true")
    mode.add_argument("--aggregates-only", action="store_true")
    p.add_argument("--metrics-json")
    p.add_argument("--shuffle-partitions", type=int, default=24)
    run(p.parse_args())
