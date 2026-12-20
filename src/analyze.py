"""Export query results used by the dashboard and report: python -m src.analyze.

Two sets of results are written:
* build/<name>.csv and build/analytics.json - the named queries below, which the
  app, the report figures and the tests read;
* build/analytics_sql/q<N>.csv - every decision query in sql/analytics.sql, so the
  SQL file stays the single place where those queries are written.
"""

import json
import re

import duckdb

from src.config import BUILD, DB, ROOT

QUERIES = {
    "providers": """
        SELECT p.provider_name, count(*) AS trips, avg(driver_pay) AS pay_per_trip,
               sum(driver_pay) / nullif(sum(trip_miles), 0) AS pay_per_mile,
               sum(driver_pay) * 3600 / nullif(sum(trip_time), 0) AS pay_per_engaged_hour,
               avg(base_passenger_fare) AS base_fare, avg(wait_minutes) AS wait_minutes
        FROM fact_trip t JOIN dim_provider p USING (provider_key)
        GROUP BY 1 ORDER BY 1""",
    "zones": """
        SELECT z.zone_name, z.borough, count(*) AS trips, avg(wait_minutes) AS mean_wait,
               quantile_cont(wait_minutes, .9) AS p90_wait
        FROM fact_trip t JOIN dim_zone z ON pickup_zone_key = zone_key
        WHERE provider_key = 'HV0003'
        GROUP BY 1, 2 HAVING count(wait_minutes) >= 100
        ORDER BY mean_wait DESC""",
    "daily": """
        SELECT d.calendar_date, p.provider_name, count(*) AS trips,
               avg(wait_minutes) AS wait_minutes, avg(driver_pay) AS pay_per_trip,
               avg(base_passenger_fare) AS base_fare
        FROM fact_trip t JOIN dim_date d USING (date_key) JOIN dim_provider p USING (provider_key)
        GROUP BY 1, 2 ORDER BY 1, 2""",
    "pre_post": """
        SELECT CASE WHEN d.calendar_date < DATE '2025-01-05' THEN 'Before' ELSE 'After' END AS period,
               count(*) AS trips, avg(base_passenger_fare) AS base_fare,
               avg(driver_pay) AS driver_pay, avg(wait_minutes) AS wait_minutes
        FROM fact_trip JOIN dim_date d USING (date_key)
        WHERE provider_key = 'HV0003'
          AND d.calendar_date BETWEEN DATE '2024-12-15' AND DATE '2025-01-25'
        GROUP BY 1 ORDER BY period DESC""",
    "weather": """
        SELECT w.weather_type, count(*) AS trips, count(DISTINCT date_key) AS weather_days,
               avg(wait_minutes) AS wait_minutes, avg(driver_pay) AS driver_pay
        FROM fact_trip t JOIN dim_weather w USING (weather_key)
        WHERE provider_key = 'HV0003'
        GROUP BY 1 ORDER BY 1""",
    "borough": """
        SELECT z.borough, p.provider_name, count(*) AS trips,
               100.0 * count(*) / sum(count(*)) OVER (PARTITION BY z.borough) AS share_pct
        FROM fact_trip t JOIN dim_zone z ON pickup_zone_key = zone_key
        JOIN dim_provider p USING (provider_key)
        GROUP BY 1, 2 ORDER BY 1, 2""",
    "airports": """
        SELECT z.zone_name, p.provider_name, count(*) AS trips,
               100.0 * count(*) / sum(count(*)) OVER (PARTITION BY z.zone_name) AS share_pct
        FROM fact_trip t JOIN dim_zone z ON pickup_zone_key = zone_key
        JOIN dim_provider p USING (provider_key)
        WHERE pickup_zone_key IN (1, 132, 138)
        GROUP BY 1, 2 ORDER BY 1, 2""",
    "heatmap": """
        SELECT d.weekday, t.hour_key, sum(trips) AS trips
        FROM fact_zone_hour t JOIN dim_date d USING (date_key)
        WHERE provider_key = 'HV0003'
        GROUP BY 1, 2 ORDER BY 1, 2""",
    "cbd": """
        SELECT d.calendar_date AS day, count(*) AS trips,
               count(cbd_congestion_fee) AS observed_fee_rows,
               sum(CASE WHEN cbd_congestion_fee > 0 THEN 1 ELSE 0 END) AS positive_fee_rows,
               avg(cbd_congestion_fee) AS mean_recorded_fee
        FROM fact_trip JOIN dim_date d USING (date_key)
        WHERE provider_key = 'HV0003'
        GROUP BY 1 ORDER BY 1""",
}


def sql_statements(text):
    """Split a SQL file into statements, ignoring semicolons inside '--' comments."""
    statements, lines = [], []
    for line in text.splitlines():
        lines.append(line)
        if not line.lstrip().startswith("--") and line.rstrip().endswith(";"):
            statements.append("\n".join(lines))
            lines = []
    return statements


def analytics_sql():
    """{'q1': sql, 'q2': sql, ...} from the '-- Qn:' labels in sql/analytics.sql."""
    queries = {}
    for statement in sql_statements((ROOT / "sql/analytics.sql").read_text()):
        label = re.search(r"--\s*Q(\d+)", statement)
        if label:
            queries[f"q{label.group(1)}"] = statement
    return queries


def run():
    """Run both query sets against the warehouse and write CSV/JSON results."""
    output = BUILD / "analytics_sql"
    output.mkdir(exist_ok=True)
    result = {}
    with duckdb.connect(str(DB), read_only=True) as con:
        for name, query in QUERIES.items():
            frame = con.execute(query).df()
            frame.to_csv(BUILD / f"{name}.csv", index=False)
            result[name] = json.loads(frame.to_json(orient="records", date_format="iso"))
        row_counts = {}
        for name, query in analytics_sql().items():
            frame = con.execute(query).df()
            frame.to_csv(output / f"{name}.csv", index=False)
            row_counts[name] = len(frame)
    (BUILD / "analytics.json").write_text(json.dumps(result, indent=2))
    (output / "row_counts.json").write_text(json.dumps(row_counts, indent=2))
    print(json.dumps({"named_queries": list(result), "analytics_sql_rows": row_counts}, indent=2))


if __name__ == "__main__":
    run()
