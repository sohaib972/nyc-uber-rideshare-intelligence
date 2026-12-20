"""Leakage-safe calendar forecast for the top 20 training-period Uber zones.
Final seven days form a held-out comparison. No future weather or observed lags.
Demand means completed sampled trips, not unserved requests or true driver need.
Run: python -m src.forecast
"""

import json

import duckdb
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error

from src.config import BUILD, DB


def run():
    """Fit the seasonal baseline and gradient model, score the holdout week and save the forecast."""
    con = duckdb.connect(str(DB), read_only=True)
    dates = con.execute("SELECT min(calendar_date),max(calendar_date) FROM dim_date").fetchone()
    end = pd.Timestamp(dates[1])
    cutoff = end - pd.Timedelta(days=6)
    zones = (
        con.execute(
            "SELECT pickup_zone_key FROM fact_zone_hour JOIN dim_date USING (date_key) WHERE provider_key='HV0003' AND calendar_date<? AND pickup_zone_key BETWEEN 1 AND 263 GROUP BY 1 ORDER BY sum(trips) DESC, pickup_zone_key LIMIT 20",
            [cutoff],
        )
        .df()
        .iloc[:, 0]
        .tolist()
    )
    obs = con.execute(
        "SELECT calendar_date + hour_key * INTERVAL '1 hour' AS ts, pickup_zone_key AS zone, sum(trips)::BIGINT AS y FROM fact_zone_hour JOIN dim_date USING (date_key) JOIN dim_hour USING (hour_key) WHERE provider_key='HV0003' GROUP BY 1,2"
    ).df()
    con.close()
    idx = pd.MultiIndex.from_product(
        [pd.date_range(dates[0], end + pd.Timedelta(hours=23), freq="h"), zones],
        names=["ts", "zone"],
    )
    panel = obs.set_index(["ts", "zone"]).reindex(idx, fill_value=0).reset_index()
    panel["hour"] = panel.ts.dt.hour
    panel["dow"] = panel.ts.dt.dayofweek
    train = panel.loc[panel.ts < cutoff].copy()
    test = panel.loc[panel.ts >= cutoff].copy()
    features = ["zone", "hour", "dow"]
    model = HistGradientBoostingRegressor(
        loss="poisson",
        max_iter=120,
        max_leaf_nodes=15,
        l2_regularization=1,
        random_state=42,
    )
    model.fit(train[features], train.y)
    test["model_prediction"] = model.predict(test[features])
    baseline = train.groupby(features).y.mean().rename("baseline")
    test = test.join(baseline, on=features)
    test["baseline"] = test.baseline.fillna(train.y.mean())
    metrics = {
        "cutoff": str(cutoff.date()),
        "test_end": str(end.date()),
        "train_rows": len(train),
        "test_rows": len(test),
        "zones": zones,
        "unit": "sampled completed Uber trips per zone-hour",
        "zero_cells_included": True,
    }
    for key in ["baseline", "model_prediction"]:
        metrics[key] = {
            "MAE": float(mean_absolute_error(test.y, test[key])),
            "RMSE": float(np.sqrt(mean_squared_error(test.y, test[key]))),
        }
    # Baseline is preselected for deployment; model comparison is exploratory.
    metrics["deployed_model"] = "weekday-hour seasonal mean; selected before test"
    full_baseline = panel.groupby(features).y.mean().rename("forecast")
    future = pd.MultiIndex.from_product(
        [pd.date_range(end + pd.Timedelta(days=1), periods=168, freq="h"), zones],
        names=["ts", "zone"],
    ).to_frame(index=False)
    future["hour"] = future.ts.dt.hour
    future["dow"] = future.ts.dt.dayofweek
    future = future.join(full_baseline, on=features)
    future["forecast"] = future.forecast.fillna(panel.y.mean())
    test.to_csv(BUILD / "forecast_holdout.csv", index=False)
    future.to_csv(BUILD / "forecast_next_week.csv", index=False)
    (BUILD / "forecast_metrics.json").write_text(json.dumps(metrics, indent=2))
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    run()
