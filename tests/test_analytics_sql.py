"""Every decision query in sql/analytics.sql runs on the warehouse and returns sensible rows."""

import duckdb
import pytest

from src.analyze import analytics_sql
from src.config import DB

QUERIES = analytics_sql()


def run(name):
    with duckdb.connect(str(DB), read_only=True) as con:
        return con.execute(QUERIES[name]).df()


def test_all_twelve_queries_are_labelled():
    assert sorted(QUERIES, key=lambda q: int(q[1:])) == [f"q{n}" for n in range(1, 13)]


@pytest.mark.parametrize("name", [f"q{n}" for n in range(1, 12)])
def test_query_returns_rows(name):
    assert len(run(name)) > 0


def test_full_data_comparison_is_empty_until_loaded():
    with duckdb.connect(str(DB), read_only=True) as con:
        loaded = con.execute("SELECT count(*) FROM fact_zone_hour_full").fetchone()[0]
    assert (len(run("q12")) > 0) == bool(loaded)


def test_borough_ranking_keeps_top_three():
    frame = run("q6")
    assert frame.groupby("borough").rank_in_borough.max().le(3).all()


def test_rollup_has_city_total_equal_to_detail():
    frame = run("q9")
    total = frame[frame.subtotal_level == 3].trips.iloc[0]
    assert total == frame[frame.subtotal_level == 0].trips.sum()


def test_holiday_exclusion_removes_three_days():
    frame = run("q10").set_index(["version", "period"])
    assert frame.loc[("All days", "Before"), "days"] - frame.loc[("Holidays excluded", "Before"), "days"] == 2
    assert frame.loc[("All days", "After"), "days"] - frame.loc[("Holidays excluded", "After"), "days"] == 1
