"""Start from project root: streamlit run app.py. README documents data and services."""

import json
import os

import altair as alt
import duckdb
import pandas as pd
import streamlit as st

from src.config import BUILD, DATA, DB

st.set_page_config(page_title="NYC Supply & Earnings", layout="wide")
st.title("NYC Supply & Earnings")
st.caption("Public NYC TLC trip records | seeded 1% completed-trip sample | December 2024 - January 2025")
st.caption(
    "Trips are a seeded 1% public-data sample. Driver pay excludes tips and tolls; engaged-hour pay is not net or online-hour earnings. Synthetic sessions are shown separately."
)
if not DB.exists():
    st.error("Run python -m src.pipeline and python -m src.analyze first.")
    st.stop()


@st.cache_data
def query(sql, params=None):
    """Run a read-only DuckDB query against the warehouse (cached per SQL and parameters)."""
    with duckdb.connect(str(DB), read_only=True) as connection:
        return connection.execute(sql, params or []).df()


provider = st.sidebar.selectbox("Provider", ["Uber", "Lyft"])
# The full-data rollup exists only after `python3 bigdata/run.py full` (Spark on HDFS).
full_table = query(
    "SELECT count(*) AS n FROM information_schema.tables WHERE table_name = 'fact_zone_hour_full'"
).n[0]
full_rows = query("SELECT count(*) AS n FROM fact_zone_hour_full").n[0] if full_table else 0
if full_rows:
    scope = st.sidebar.radio(
        "Data scope",
        ["1% sample", "Full two months"],
        help="Full two months: Spark zone-hour rollup of all 41.5M source rows (HDFS). "
        "Trip-level views (wait percentiles, CBD fee, weather) always use the 1% sample.",
    )
else:
    scope = "1% sample"
    st.sidebar.caption("Full-data rollup not loaded. Run python3 bigdata/run.py full on the EC2 host.")
full_scope = scope == "Full two months"
provider_key = {"Uber": "HV0003", "Lyft": "HV0005"}[provider]
bounds = query("SELECT min(calendar_date) first_day,max(calendar_date) last_day FROM dim_date").iloc[0]
date_range = st.sidebar.date_input(
    "Pickup dates",
    value=(bounds.first_day.date(), bounds.last_day.date()),
    min_value=bounds.first_day.date(),
    max_value=bounds.last_day.date(),
)
if len(date_range) != 2:
    st.stop()
begin, end = date_range
params = [provider_key, begin, end]


@st.cache_data(ttl=30)
def operational_query(begin, end, mode):
    """Session counts, geometry and fleet summary from MySQL/MongoDB (or the snapshot)."""
    from src.operational import read_operational

    return read_operational(begin, end)


try:
    operational = operational_query(begin, end, os.environ.get("BACKEND_MODE", "snapshot"))
except Exception:
    operational = None
    st.warning(
        "Operational databases are unavailable. Check the configured services; trip analytics remain available."
    )
# Dashboard filters use pickup calendar attributes shared by both fact tables.
where = "provider_key=? AND d.calendar_date BETWEEN ? AND ?"
trip_star = "fact_trip JOIN dim_date d USING (date_key)"
rollup_table = "fact_zone_hour_full" if full_scope else "fact_zone_hour"
rollup_star = f"{rollup_table} JOIN dim_date d USING (date_key)"
trip_word = "trips" if full_scope else "sampled trips"
metrics = query(
    f"""SELECT coalesce(sum(trips), 0) AS trips,
                   sum(wait_minutes_sum) / nullif(sum(wait_observations), 0) AS wait,
                   sum(driver_pay_sum) * 3600 / nullif(sum(seconds_sum), 0) AS pay,
                   sum(driver_pay_sum) / nullif(sum(trips), 0) AS trip_pay
            FROM {rollup_star}
            WHERE {where}""",
    params,
).iloc[0]
for panel, label, value in zip(
    st.columns(4),
    ["Trips (all)" if full_scope else "Sample trips", "Mean wait (min)", "Pay / engaged hour", "Pay / trip"],
    [
        f"{int(metrics.trips):,}",
        f"{metrics.wait:.2f}",
        f"${metrics.pay:.2f}",
        f"${metrics.trip_pay:.2f}",
    ],
):
    panel.metric(label, value)
tabs = st.tabs(["Operations", "Earnings & fees", "Forecast", "Rules assistant", "Data & systems"])
with tabs[0]:
    daily = query(
        f"SELECT d.calendar_date AS day,sum(trips) trips FROM {rollup_star} WHERE {where} GROUP BY 1 ORDER BY 1",
        params,
    )
    st.subheader("Completed trips over time")
    st.line_chart(daily.set_index("day"), color="#222222")
    if full_scope:
        # Means come from the rollup's sums; a 90th percentile needs trip-level rows.
        zones = query(
            f"""SELECT zone_key, zone_name, borough, sum(trips) AS trips,
                       sum(wait_minutes_sum) / sum(wait_observations) AS mean_wait
                FROM {rollup_star} JOIN dim_zone ON pickup_zone_key = zone_key
                WHERE {where}
                GROUP BY 1, 2, 3
                HAVING sum(wait_observations) >= 100
                ORDER BY mean_wait DESC""",
            params,
        )
    else:
        zones = query(
            f"""SELECT zone_key, zone_name, borough, count(*) AS trips,
                       avg(wait_minutes) AS mean_wait,
                       quantile_cont(wait_minutes, .9) AS p90_wait
                FROM {trip_star} JOIN dim_zone ON pickup_zone_key = zone_key
                WHERE {where}
                GROUP BY 1, 2, 3
                HAVING count(wait_minutes) >= 100
                ORDER BY mean_wait DESC""",
            params,
        )
    with st.container(key="zone_waits"):
        st.subheader("Zones with longer waits")
        st.caption(
            f"At least 100 valid wait observations ({trip_word}) in the selected period."
            + (
                " The 90th percentile needs trip-level rows, so it is shown for the sample only."
                if full_scope
                else ""
            )
        )
        st.dataframe(zones.head(8), hide_index=True)
    if operational:
        import pydeck as pdk

        # Map all pickup counts. The wait table has a separate sample-size threshold.
        geometry = operational["geometry"]
        map_counts = query(
            f"SELECT pickup_zone_key, sum(trips) AS trips FROM {rollup_star} WHERE {where} GROUP BY 1",
            params,
        )
        counts = dict(zip(map_counts.pickup_zone_key, map_counts.trips))
        maximum = max(counts.values(), default=1)
        for feature in geometry["features"]:
            trip_count = int(counts.get(int(feature["properties"]["LocationID"]), 0))
            shade = int(235 - 200 * trip_count / maximum)
            feature["properties"].update({"sample_trips": trip_count, "fill": [shade, shade, shade, 180]})
        st.pydeck_chart(
            pdk.Deck(
                layers=[
                    pdk.Layer(
                        "GeoJsonLayer",
                        geometry,
                        filled=True,
                        get_fill_color="properties.fill",
                        get_line_color=[80, 80, 80],
                        pickable=True,
                    )
                ],
                initial_view_state=pdk.ViewState(latitude=40.73, longitude=-73.94, zoom=9.6),
                map_style=None,
                tooltip={"text": "{zone}: {sample_trips} " + trip_word},
            )
        )
    hourly = query(
        f"""SELECT d.weekday, h.hour_key, h.peak_hour, sum(trips) AS trips
        FROM {rollup_star} JOIN dim_hour h USING (hour_key)
        WHERE {where} GROUP BY 1,2,3""",
        params,
    )
    st.altair_chart(
        alt.Chart(hourly)
        .mark_rect()
        .encode(
            x="hour_key:O",
            y="weekday:O",
            color=alt.Color("trips:Q", scale=alt.Scale(scheme="greys")),
            tooltip=["weekday", "hour_key", "peak_hour", "trips"],
        ),
        width="stretch",
    )
with tabs[1]:
    daily = query(
        f"SELECT d.calendar_date AS day,sum(driver_pay_sum)/sum(trips) driver_pay,sum(base_fare_sum)/sum(trips) base_fare FROM {rollup_star} WHERE {where} GROUP BY 1 ORDER BY 1",
        params,
    )
    st.subheader("Mean driver pay and base passenger fare")
    st.line_chart(daily.set_index("day"), color=["#222222", "#888888"])
    st.caption("Base fare excludes taxes, tips and fees. The difference is not platform profit.")
    st.subheader("Congestion fee observations")
    calendar = query(
        """SELECT calendar_date, holiday_name, is_cbd_launch FROM dim_date
        WHERE calendar_date BETWEEN ? AND ? AND (is_holiday OR is_cbd_launch)
        ORDER BY calendar_date""",
        [begin, end],
    )
    if not calendar.empty:
        st.dataframe(calendar, hide_index=True)
    if full_scope:
        st.caption("Congestion fee and weather views below use the 1% sample's trip-level rows.")
    cbd = query(
        f"SELECT d.calendar_date AS day,avg(cbd_congestion_fee) mean_fee FROM {trip_star} WHERE {where} GROUP BY 1 ORDER BY 1",
        params,
    )
    st.line_chart(cbd.set_index("day"), color="#222222")
    st.caption(
        "MTA CBD fee is separate from the NYS congestion surcharge. December missing values remain unknown. January 5 is the policy start; before/after differences are descriptive."
    )
    weather_summary = query(
        f"SELECT weather_type,count(*) trips,avg(wait_minutes) wait_minutes FROM {trip_star} JOIN dim_weather USING(weather_key) WHERE {where} GROUP BY 1",
        params,
    )
    st.dataframe(weather_summary, hide_index=True)
with tabs[2]:
    st.subheader("Next-week seasonal forecast")
    st.caption(
        "Uber only; top 20 training-period zones. Forecast counts refer to the 1% sample. All zone-hour zero cells are included. Dates and sidebar filters do not change this saved experiment."
    )
    if (BUILD / "forecast_next_week.csv").exists():
        forecast = pd.read_csv(BUILD / "forecast_next_week.csv", parse_dates=["ts"])
        st.line_chart(forecast.groupby("ts").forecast.sum(), color="#222222")
        forecast_metrics = json.loads((BUILD / "forecast_metrics.json").read_text())
        st.json(forecast_metrics)
    else:
        st.warning("Run python -m src.forecast to create forecasts.")
with tabs[3]:
    from src.rag_ui import render_assistant

    render_assistant()
with tabs[4]:
    with st.container(key="operational_panel"):
        st.subheader("Operational database records")
        if operational:
            st.caption(operational["source"])
            st.metric(
                "Synthetic sessions starting in selected dates",
                f"{operational['session_count']:,}",
            )
            st.caption(
                "Zone names come from MySQL and session counts from MongoDB in live mode. This demonstrates database integration; simulated sessions do not measure real driver availability. Provider selection does not apply to these unassigned synthetic sessions."
            )
            st.dataframe(operational["sessions"].head(8), hide_index=True)
            st.subheader("Synthetic fleet by home borough")
            st.caption(
                "MySQL join of drivers, assignments and vehicles (live mode). Sessions per assignment "
                "come from the MongoDB session documents."
            )
            st.dataframe(operational["fleet"], hide_index=True)
            st.subheader("Which zone contains a point?")
            st.caption(
                "Live mode: MongoDB $geoIntersects on the 2dsphere zone index, then MySQL adds the borough."
            )
            left, right = st.columns(2)
            latitude = left.number_input("Latitude", value=40.7580, format="%.4f")
            longitude = right.number_input("Longitude", value=-73.9855, format="%.4f")
            try:
                from src.operational import locate_zone

                found = locate_zone(longitude, latitude)
            except Exception:
                found = None
                st.warning("Zone lookup is unavailable until the database connections recover.")
            if found:
                st.write(
                    f"Zone {found['zone_id']}: {found['zone_name']} ({found['borough']}, {found['service_zone']})"
                )
                st.caption("Source: " + found["source"])
            else:
                st.write("No taxi zone contains this point.")
        else:
            st.write("The operational panel is unavailable until the database connections recover.")
    st.subheader("Data quality and provenance")
    st.json(json.loads((BUILD / "quality.json").read_text()))
    st.json(json.loads((DATA / "sample_manifest.json").read_text()))
    st.download_button(
        "Download selected daily results",
        daily.to_csv(index=False),
        "daily_results.csv",
        "text/csv",
    )
