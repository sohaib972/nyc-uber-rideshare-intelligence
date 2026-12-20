"""Build the analytical star and auditable quality outputs.
Run: python -m src.pipeline. DuckDB spills to build/tmp for bounded memory.
Default input is the bundled 1% real TLC sample, not simulated trip records.

If build/full_zone_hour/ holds the zone-hour rollup that Spark computed from all
41.5 million rows on HDFS (python3 bigdata/run.py full), it is loaded into
fact_zone_hour_full and checked against Spark's own totals.
"""

import argparse
import json
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb

from src.config import BUILD, DATA, DB, ROOT, sql_path
from src.reference import synthetic_sessions, weather


def input_context(input_dir, scope=None):
    """A custom path is not evidence of full input; callers must declare its scope."""
    directory = (input_dir or DATA / "sample").resolve()
    bundled_sample = directory == (DATA / "sample").resolve()
    if scope not in {None, "sample", "full"}:
        raise ValueError("scope must be sample, full, or unspecified")
    if bundled_sample and scope == "full":
        raise ValueError("The bundled sample cannot be declared full input")
    return {
        "scope": scope or ("sample" if bundled_sample else "unspecified"),
        "scope_basis": "explicit argument"
        if scope
        else ("bundled sample path" if bundled_sample else "not declared"),
        "input_path": str(directory),
        "input_is_bundled_sample": bundled_sample,
    }


FULL_ROLLUP = BUILD / "full_zone_hour"


def run(input_dir=None, db_path=DB, spark_zone_hour=None, scope=None, full_rollup=FULL_ROLLUP):
    """Build the warehouse in a temporary file and swap it in only if every check passes."""
    # Build in a sibling directory so a failed load leaves the prior warehouse usable.
    with TemporaryDirectory(prefix="warehouse-", dir=db_path.parent) as temporary:
        candidate = Path(temporary) / db_path.name
        audits = build(input_dir, candidate, spark_zone_hour, scope, full_rollup)
        synthetic_sessions()
        candidate.replace(db_path)
    audits["warehouse_loaded"] = True
    (db_path.parent / "quality.json").write_text(json.dumps(audits, indent=2))
    print(json.dumps(audits, indent=2))


def build(input_dir, db_path, spark_zone_hour, scope=None, full_rollup=None):
    """Load dimensions, the trip fact and the zone-hour facts; return the audit record."""
    t0 = time.time()
    input_dir = input_dir or DATA / "sample"
    context = input_context(input_dir, scope)
    files = sorted(input_dir.rglob("*.parquet"))
    if not files:
        raise FileNotFoundError(f"No trip files under {input_dir}")
    with duckdb.connect(str(db_path)) as con:
        con.execute("SET memory_limit='2GB'")
        con.execute("SET threads=4")
        con.execute(f"SET temp_directory='{sql_path(BUILD / 'tmp')}'")
        paths = ",".join("'" + sql_path(p) + "'" for p in files)
        con.execute(
            f"CREATE OR REPLACE TEMP VIEW raw AS SELECT * FROM read_parquet([{paths}],union_by_name=true)"
        )
        cols = {r[0] for r in con.execute("DESCRIBE raw").fetchall()}
        if not {"source_file", "source_row"}.issubset(cols):
            raise ValueError(
                "Input needs source_file/source_row. Run make_sample.py --rate 1 for full data, or use the Spark job."
            )
        cbd = "cbd_congestion_fee" if "cbd_congestion_fee" in cols else "NULL::DOUBLE"
        con.execute(
            f"""CREATE OR REPLACE TEMP VIEW staged AS SELECT *,
          date_diff('second',request_datetime,pickup_datetime)/60.0 AS raw_wait,
          CASE WHEN hvfhs_license_num NOT IN ('HV0003','HV0005') OR hvfhs_license_num IS NULL THEN 'other_provider'
            WHEN pickup_datetime IS NULL OR dropoff_datetime IS NULL THEN 'missing_timestamp'
            WHEN strftime(pickup_datetime,'%Y-%m')<>substr(source_file,16,7) THEN 'out_of_month'
            WHEN dropoff_datetime<=pickup_datetime OR trip_time IS NULL OR trip_time<=0 OR trip_time>21600 THEN 'invalid_duration'
            WHEN trip_miles<0 OR trip_miles>200 OR trip_miles IS NULL THEN 'invalid_distance'
            WHEN driver_pay<0 OR driver_pay IS NULL OR base_passenger_fare<0 OR base_passenger_fare IS NULL THEN 'invalid_money'
            ELSE 'accepted' END AS quality_reason,
          {cbd} AS cbd_fee FROM raw"""
        )
        con.execute(
            "CREATE OR REPLACE TABLE quality_summary AS SELECT quality_reason,count(*) AS rows FROM staged GROUP BY 1"
        )
        con.execute((ROOT / "sql/warehouse.sql").read_text())
        # Never deduplicate by visible trip attributes: the source has no durable trip ID.
        con.execute(
            f"INSERT INTO dim_zone SELECT LocationID::INTEGER,coalesce(Borough,'Unknown'),coalesce(Zone,'Unknown'),coalesce(service_zone,'Unknown') FROM read_csv_auto('{sql_path(DATA / 'reference/taxi_zone_lookup.csv')}')"
        )
        con.execute("INSERT INTO dim_zone VALUES(-1,'Unknown','Unmapped location','Unknown')")
        con.execute("INSERT INTO dim_provider VALUES ('HV0003','Uber'),('HV0005','Lyft')")
        con.execute(
            "INSERT INTO dim_hour SELECT i::INTEGER, i BETWEEN 7 AND 9 OR i BETWEEN 16 AND 19, CASE WHEN i < 6 THEN 'Overnight' WHEN i < 12 THEN 'Morning' WHEN i < 17 THEN 'Afternoon' ELSE 'Evening' END FROM range(24) r(i)"
        )
        con.execute(
            """INSERT INTO dim_date SELECT strftime(d,'%Y%m%d')::INTEGER date_key,d::DATE calendar_date,
          year(d)::INTEGER AS calendar_year,month(d)::INTEGER AS calendar_month,dayofweek(d)::INTEGER AS weekday,
          dayofweek(d) IN (0,6),
          d::DATE IN (DATE '2024-12-25', DATE '2025-01-01', DATE '2025-01-20'),
          CASE d::DATE WHEN DATE '2024-12-25' THEN 'Christmas Day'
                      WHEN DATE '2025-01-01' THEN 'New Year''s Day'
                      WHEN DATE '2025-01-20' THEN 'Birthday of Martin Luther King, Jr.' END,
          d::DATE = DATE '2025-01-05' FROM generate_series(
          (SELECT min(pickup_datetime)::DATE FROM staged WHERE quality_reason='accepted'),
          (SELECT max(pickup_datetime)::DATE FROM staged WHERE quality_reason='accepted'),INTERVAL 1 DAY) t(d)"""
        )
        w = weather()
        con.register("weather_frame", w)
        con.execute(
            "INSERT INTO dim_weather SELECT weather_date,temp_c,precip_mm,snow_mm,weather_type,weather_key,station,is_citywide_proxy FROM weather_frame"
        )
        con.execute("INSERT INTO dim_weather VALUES(NULL,NULL,NULL,NULL,'Unknown',-1,'Unknown',true)")
        con.execute(
            """INSERT INTO fact_trip SELECT
          s.source_file||':'||s.source_row::VARCHAR trip_key,s.source_file,s.source_row,
          strftime(s.pickup_datetime,'%Y%m%d')::INTEGER date_key,hour(s.pickup_datetime)::INTEGER hour_key,
          coalesce(p.zone_key,-1) pickup_zone_key,coalesce(d.zone_key,-1) dropoff_zone_key,
          s.hvfhs_license_num provider_key,coalesce(w.weather_key,-1) weather_key,
          s.request_datetime,s.pickup_datetime,s.dropoff_datetime,s.trip_miles,s.trip_time,
          s.base_passenger_fare,s.driver_pay,s.tips,s.tolls,s.bcf,s.sales_tax,s.congestion_surcharge,s.airport_fee,
          s.cbd_fee AS cbd_congestion_fee,
          CASE WHEN raw_wait BETWEEN 0 AND 120 THEN raw_wait END wait_minutes,
          NOT coalesce(raw_wait BETWEEN 0 AND 120,false) invalid_wait,
          s.wav_request_flag,s.wav_match_flag,s.shared_request_flag,s.shared_match_flag
          FROM staged s LEFT JOIN dim_zone p ON s.PULocationID=p.zone_key
          LEFT JOIN dim_zone d ON s.DOLocationID=d.zone_key
          LEFT JOIN dim_weather w ON s.pickup_datetime::DATE=w.weather_date
          WHERE s.quality_reason='accepted'"""
        )
        aggregate_sql = """SELECT date_key,hour_key,pickup_zone_key,provider_key,
          count(*) trips,count(wait_minutes) wait_observations,sum(wait_minutes) wait_minutes_sum,
          sum(driver_pay) driver_pay_sum,sum(base_passenger_fare) base_fare_sum,
          sum(trip_miles) miles_sum,sum(trip_time) seconds_sum,sum(tips) tips_sum
          FROM fact_trip GROUP BY 1,2,3,4"""
        if spark_zone_hour is None:
            con.execute("INSERT INTO fact_zone_hour " + aggregate_sql)
        else:
            load_spark_rollup(con, spark_zone_hour, aggregate_sql)
        full_audit = load_full_rollup(con, full_rollup) if full_rollup else None
        audits = {
            "input_rows": con.execute("SELECT count(*) FROM raw").fetchone()[0],
            "accepted_rows": con.execute("SELECT count(*) FROM fact_trip").fetchone()[0],
            "invalid_wait_rows": con.execute("SELECT count(*) FROM fact_trip WHERE invalid_wait").fetchone()[
                0
            ],
            "unknown_zone_rows": con.execute(
                "SELECT count(*) FROM fact_trip WHERE pickup_zone_key=-1 OR dropoff_zone_key=-1"
            ).fetchone()[0],
            "weather_missing_rows": con.execute(
                "SELECT count(*) FROM fact_trip WHERE weather_key=-1"
            ).fetchone()[0],
            "quality": dict(con.execute("SELECT quality_reason,rows FROM quality_summary").fetchall()),
            "zone_hour_source": "DuckDB" if spark_zone_hour is None else "Spark",
            "full_rollup": full_audit or {"loaded": False},
            **context,
            "seconds": round(time.time() - t0, 2),
        }
        assert audits["input_rows"] == sum(audits["quality"].values())
        assert audits["accepted_rows"] == con.execute("SELECT sum(trips) FROM fact_zone_hour").fetchone()[0]
        assert not con.execute("SELECT count(*)-count(DISTINCT trip_key) FROM fact_trip").fetchone()[0]
        con.execute("CHECKPOINT")
        return audits


def load_full_rollup(con, directory):
    """Load Spark's full-data zone-hour rollup and reconcile it with Spark's metrics.

    The rollup comes from every accepted trip in both months, so it cannot be
    checked against the sample fact_trip. Instead its totals must equal the
    totals Spark reported for the same run (spark_metrics.json).
    """
    directory = Path(directory)
    files = sorted(directory.rglob("*.parquet"))
    metrics_path = directory / "spark_metrics.json"
    if not files or not metrics_path.exists():
        return None
    metrics = json.loads(metrics_path.read_text())
    con.execute(
        """
        INSERT INTO fact_zone_hour_full
        SELECT a.date_key, a.hour_key, coalesce(z.zone_key, -1), a.hvfhs_license_num,
               sum(a.trips), sum(a.wait_observations), sum(a.wait_minutes_sum),
               sum(a.driver_pay_sum), sum(a.base_fare_sum), sum(a.miles_sum),
               sum(a.seconds_sum), sum(a.tips_sum)
        FROM read_parquet(?) a LEFT JOIN dim_zone z ON a.PULocationID = z.zone_key
        GROUP BY 1,2,3,4
        """,
        [[str(file) for file in files]],
    )
    trips, waits, pay, cells = con.execute(
        "SELECT sum(trips), sum(wait_observations), sum(driver_pay_sum), count(*) FROM fact_zone_hour_full"
    ).fetchone()
    if trips != metrics["aggregate_trips"] or waits != metrics["valid_wait_rows"]:
        raise ValueError("Full rollup trips or wait counts differ from Spark's metrics")
    if abs(pay - metrics["driver_pay_sum"]) > 1e-6 * max(1.0, abs(pay)):
        raise ValueError("Full rollup driver pay differs from Spark's metrics")
    return {
        "loaded": True,
        "source": str(directory),
        "spark_input_rows": metrics["input_rows"],
        "accepted_trips": trips,
        "zone_hour_cells": cells,
        "reconciled_with": "spark_metrics.json (trips, valid waits, driver pay)",
    }


def load_spark_rollup(con, directory, aggregate_sql):
    """Load Spark's sample zone-hour rollup and compare every cell with DuckDB's own."""
    # Collapse unmapped Spark source zones onto the same unknown key as fact_trip.
    files = sorted(directory.rglob("*.parquet"))
    if not files:
        raise FileNotFoundError(f"No Spark zone-hour output under {directory}")
    con.execute(
        """
        INSERT INTO fact_zone_hour
        SELECT a.date_key, a.hour_key, coalesce(z.zone_key, -1), a.hvfhs_license_num,
               sum(a.trips), sum(a.wait_observations), sum(a.wait_minutes_sum),
               sum(a.driver_pay_sum), sum(a.base_fare_sum), sum(a.miles_sum),
               sum(a.seconds_sum), sum(a.tips_sum)
        FROM read_parquet(?) a LEFT JOIN dim_zone z ON a.PULocationID = z.zone_key
        GROUP BY 1,2,3,4
        """,
        [[str(file) for file in files]],
    )
    con.execute(
        """
        CREATE TEMP MACRO close_sum(a, b) AS
        CASE WHEN a IS NULL OR b IS NULL THEN a IS NOT DISTINCT FROM b
             ELSE abs(a-b) <= 1e-7 * greatest(1, abs(a), abs(b)) END
        """
    )
    actual = "SELECT * FROM fact_zone_hour"
    mismatches = con.execute(
        f"""
        SELECT count(*) FROM ({aggregate_sql}) expected
        FULL JOIN ({actual}) actual USING (date_key,hour_key,pickup_zone_key,provider_key)
        WHERE expected.trips IS DISTINCT FROM actual.trips
           OR expected.wait_observations IS DISTINCT FROM actual.wait_observations
           OR expected.seconds_sum IS DISTINCT FROM actual.seconds_sum
           OR NOT (
              close_sum(expected.wait_minutes_sum, actual.wait_minutes_sum)
              AND close_sum(expected.driver_pay_sum, actual.driver_pay_sum)
              AND close_sum(expected.base_fare_sum, actual.base_fare_sum)
              AND close_sum(expected.miles_sum, actual.miles_sum)
              AND close_sum(expected.tips_sum, actual.tips_sum)
           )
        """
    ).fetchone()[0]
    if mismatches:
        raise ValueError(f"Spark aggregate mismatch in {mismatches} zone-hour cells")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path)
    parser.add_argument("--db", type=Path, default=DB)
    parser.add_argument("--spark-zone-hour", type=Path)
    parser.add_argument(
        "--scope",
        choices=["sample", "full"],
        help="Declare the source extent for custom/curated input; custom paths otherwise remain unspecified.",
    )
    parser.add_argument(
        "--full-rollup",
        type=Path,
        default=FULL_ROLLUP,
        help="Folder with Spark's full-data zone_hour Parquet and spark_metrics.json (default build/full_zone_hour).",
    )
    options = parser.parse_args()
    if options.spark_zone_hour and not options.input:
        parser.error("--spark-zone-hour requires --input pointing to Spark curated data")
    options.db.parent.mkdir(parents=True, exist_ok=True)
    run(options.input, options.db, options.spark_zone_hour, options.scope, options.full_rollup)
