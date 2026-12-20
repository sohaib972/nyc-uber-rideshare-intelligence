"""The full-data zone-hour rollup path, without needing Spark or the 1 GB source files.

A stand-in rollup is written in Spark's output format from the sample warehouse.
The real one comes from `python3 bigdata/run.py full` (Spark reading HDFS).
"""

import json

import duckdb
import pytest

from src import config
from src.config import DB, ROOT, sql_path
from src.pipeline import build


@pytest.fixture(scope="module")
def rollup(tmp_path_factory):
    folder = tmp_path_factory.mktemp("full_zone_hour")
    with duckdb.connect(str(DB), read_only=True) as warehouse:
        warehouse.execute(
            f"""COPY (SELECT date_key, hour_key, pickup_zone_key AS PULocationID,
                             provider_key AS hvfhs_license_num, trips, driver_pay_sum,
                             wait_observations, wait_minutes_sum, seconds_sum, base_fare_sum,
                             miles_sum, tips_sum
                      FROM fact_zone_hour) TO '{sql_path(folder / "part-0.parquet")}' (FORMAT parquet)"""
        )
        trips, pay, waits = warehouse.execute(
            "SELECT sum(trips), sum(driver_pay_sum), sum(wait_observations) FROM fact_zone_hour"
        ).fetchone()
    metrics = {
        "input_rows": 415152,
        "aggregate_trips": trips,
        "driver_pay_sum": pay,
        "valid_wait_rows": waits,
    }
    (folder / "spark_metrics.json").write_text(json.dumps(metrics))
    return folder


@pytest.fixture(scope="module")
def warehouse(rollup, tmp_path_factory):
    path = tmp_path_factory.mktemp("warehouse") / "warehouse.duckdb"
    audit = build(None, path, None, None, rollup)
    assert audit["full_rollup"]["loaded"] is True
    return path


def test_full_rollup_loads_with_keys_and_matches_metrics(warehouse, rollup):
    metrics = json.loads((rollup / "spark_metrics.json").read_text())
    with duckdb.connect(str(warehouse), read_only=True) as con:
        trips, orphans = con.execute(
            """SELECT sum(trips),
                      count(*) FILTER (WHERE d.date_key IS NULL OR z.zone_key IS NULL)
               FROM fact_zone_hour_full f
               LEFT JOIN dim_date d USING (date_key)
               LEFT JOIN dim_zone z ON f.pickup_zone_key = z.zone_key"""
        ).fetchone()
    assert trips == metrics["aggregate_trips"] and orphans == 0


def test_mismatched_metrics_stop_the_build(rollup, tmp_path):
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "part-0.parquet").write_bytes((rollup / "part-0.parquet").read_bytes())
    metrics = json.loads((rollup / "spark_metrics.json").read_text())
    metrics["aggregate_trips"] += 1
    (bad / "spark_metrics.json").write_text(json.dumps(metrics))
    with pytest.raises(ValueError, match="differ from Spark"):
        build(None, tmp_path / "warehouse.duckdb", None, None, bad)


def test_dashboard_switches_to_full_scope(warehouse, monkeypatch):
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    monkeypatch.setattr(config, "DB", warehouse)
    st.cache_data.clear()
    try:
        app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60).run()
        assert not app.exception
        assert app.sidebar.radio[0].options == ["1% sample", "Full two months"]
        app.sidebar.radio[0].set_value("Full two months").run()
        assert not app.exception
        assert app.metric[0].label == "Trips (all)"
        assert app.metric[0].value == "313,307"  # The stand-in rollup is the sample's.
    finally:
        st.cache_data.clear()
