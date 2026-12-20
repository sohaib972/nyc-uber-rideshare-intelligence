"""Business invariants for the built project. Run python -m pytest -q."""

import json

import duckdb
import pandas as pd
import pytest

from src.config import BUILD, DATA, DB, ROOT


@pytest.fixture(scope="module")
def con():
    c = duckdb.connect(str(DB), read_only=True)
    yield c
    c.close()


def test_accounting_and_identities(con):
    q = json.loads((BUILD / "quality.json").read_text())
    assert q["input_rows"] == sum(q["quality"].values())
    assert q["accepted_rows"] == con.execute("SELECT sum(trips) FROM fact_zone_hour").fetchone()[0]
    assert con.execute("SELECT count(*)-count(DISTINCT trip_key) FROM fact_trip").fetchone()[0] == 0


@pytest.mark.parametrize(
    "column,table,key",
    [
        ("date_key", "dim_date", "date_key"),
        ("hour_key", "dim_hour", "hour_key"),
        ("pickup_zone_key", "dim_zone", "zone_key"),
        ("dropoff_zone_key", "dim_zone", "zone_key"),
        ("provider_key", "dim_provider", "provider_key"),
        ("weather_key", "dim_weather", "weather_key"),
    ],
)
def test_dimension_integrity(con, column, table, key):
    assert (
        con.execute(
            f"SELECT count(*) FROM fact_trip t LEFT JOIN {table} d ON t.{column}=d.{key} WHERE d.{key} IS NULL"
        ).fetchone()[0]
        == 0
    )


def test_missing_cbd_not_imputed_as_zero(con):
    total, known = con.execute(
        "SELECT count(*),count(cbd_congestion_fee) FROM fact_trip WHERE pickup_datetime<'2025-01-01'"
    ).fetchone()
    assert total > 0 and known == 0


def test_wait_exclusion_and_money(con):
    assert (
        con.execute(
            "SELECT count(*) FROM fact_trip WHERE wait_minutes<0 OR wait_minutes>120 OR driver_pay<0 OR trip_time<=0"
        ).fetchone()[0]
        == 0
    )
    assert (
        con.execute(
            "SELECT count(*) FROM fact_trip WHERE invalid_wait AND wait_minutes IS NOT NULL"
        ).fetchone()[0]
        == 0
    )


def test_weighted_pay_formula(con):
    df = pd.read_csv(BUILD / "providers.csv")
    expected = con.execute(
        "SELECT sum(driver_pay)*3600/sum(trip_time) FROM fact_trip WHERE provider_key='HV0003'"
    ).fetchone()[0]
    assert df.loc[df.provider_name.eq("Uber"), "pay_per_engaged_hour"].iloc[0] == pytest.approx(expected)


def test_forecast_temporal_split_and_zero_cells():
    m = json.loads((BUILD / "forecast_metrics.json").read_text())
    h = pd.read_csv(BUILD / "forecast_holdout.csv", parse_dates=["ts"])
    f = pd.read_csv(BUILD / "forecast_next_week.csv", parse_dates=["ts"])
    assert h.ts.min() >= pd.Timestamp(m["cutoff"])
    assert f.ts.min() > h.ts.max()
    assert len(h) == 168 * len(m["zones"]) and len(f) == len(h)
    assert (h.y == 0).any() and (f.forecast >= 0).all()


def test_synthetic_separation(con):
    d = pd.read_json(DATA / "synthetic/sessions.jsonl", lines=True)
    assert d.is_synthetic.all() and d._id.is_unique
    assert "driver_id" not in [r[0] for r in con.execute("DESCRIBE fact_trip").fetchall()]


def test_spark_agrees_when_evidence_available(con):
    p = BUILD / "spark_validation.json"
    if not p.exists():
        pytest.skip("Spark validation not yet executed")
    m = json.loads(p.read_text())
    n, pay, wait = con.execute(
        "SELECT count(*),sum(driver_pay),count(wait_minutes) FROM fact_trip"
    ).fetchone()
    assert m["aggregate_trips"] == n and m["valid_wait_rows"] == wait
    assert float(m["driver_pay_sum"]) == pytest.approx(pay, rel=1e-8)


def test_rag_retrieves_dictionary_and_limits_current_claims():
    from src.rag import answer, retrieve

    matches = retrieve("What does driver_pay include and exclude?")
    assert any(x["metadata"]["file"] == "hvfhs_dictionary.pdf" for x in matches)
    result = answer("What are the current minimum driver pay rates?")
    assert result["mode"] == "dated-source limitation"


def test_app_loads_and_filter_changes():
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60).run()
    assert not at.exception
    assert at.metric[0].value == "313,307"
    at.sidebar.selectbox[0].select("Lyft").run()
    assert not at.exception and at.metric[0].value == "101,773"
