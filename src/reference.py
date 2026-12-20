"""Normalize NOAA daily LCDv2 measurements and produce labeled test sessions.
Central Park daily weather is a citywide proxy, not airport-specific conditions.
"""

import json
import random

import numpy as np
import pandas as pd

from src.config import DATA


def weather():
    """Daily Central Park weather from NOAA, classified as Dry, Rain/trace or Snow."""
    frames = []
    for p in sorted((DATA / "reference").glob("weather_*.csv")):
        d = pd.read_csv(p, low_memory=False)
        d = d.loc[d.REPORT_TYPE.eq("SOD")].copy()
        d["weather_date"] = pd.to_datetime(d.DATE).dt.date
        # Numeric quality flags are retained as missing rather than silently stripped.
        d["temp_c"] = pd.to_numeric(d.DailyAverageDryBulbTemperature, errors="coerce")
        d["precip_mm"] = pd.to_numeric(d.DailyPrecipitation.replace("T", 0.0), errors="coerce")
        d["trace_precip"] = d.DailyPrecipitation.eq("T")
        d["snow_mm"] = pd.to_numeric(d.DailySnowfall.replace("T", 0.0), errors="coerce")
        d["weather_type"] = np.select(
            [d.snow_mm.gt(0), d.precip_mm.gt(0) | d.trace_precip, d.precip_mm.eq(0)],
            ["Snow", "Rain/trace", "Dry"],
            default="Unknown",
        )
        frames.append(d[["weather_date", "temp_c", "precip_mm", "snow_mm", "weather_type"]])
    if not frames:
        raise FileNotFoundError("NOAA reference files are missing")
    d = pd.concat(frames).sort_values("weather_date").drop_duplicates("weather_date", keep="last")
    d["weather_key"] = pd.to_datetime(d.weather_date).dt.strftime("%Y%m%d").astype(int)
    d["station"] = "USW00094728"
    d["is_citywide_proxy"] = True
    return d


def synthetic_sessions():
    """Simulate shifts for operational queries using a reproducible fleet roster."""
    rng = random.Random(42)
    zones = pd.read_csv(DATA / "reference/taxi_zone_lookup.csv")
    zones = zones.loc[zones.LocationID.le(263)].groupby("Borough").LocationID.apply(list).to_dict()
    boroughs = sorted(zones)
    vehicles = [
        {
            "vehicle_id": f"SYN-V{index:04d}",
            "accessible": index % 12 == 0,
            "specification": {
                "model_year": rng.randint(2018, 2025),
                "powertrain": rng.choice(["hybrid", "electric", "gasoline"]),
                "body_style": rng.choice(["sedan", "SUV", "minivan"]),
            },
            "is_synthetic": True,
        }
        for index in range(120)
    ]
    drivers = [
        {
            "driver_id": f"SYN-D{index:04d}",
            "license_status": "SYNTHETIC_ACTIVE",
            "profile": {
                "home_borough": rng.choice(boroughs),
                "schedule": rng.choice(["morning", "evening"]),
                "attendance_probability": round(rng.uniform(0.40, 0.90), 2),
            },
            "fleet": {
                "primary_vehicle_id": vehicles[index]["vehicle_id"],
                "reserve_vehicle_id": vehicles[100 + index % 20]["vehicle_id"],
            },
            "is_synthetic": True,
        }
        for index in range(100)
    ]
    sessions = []
    for day in pd.date_range("2024-12-01", "2025-01-31"):
        # A shared reserve can only be assigned once per simulated day.
        reserve_in_use = set()
        for driver in drivers:
            profile = driver["profile"]
            turnout = 0.75 if (day.month, day.day) in {(12, 25), (1, 1)} else 1
            if rng.random() > profile["attendance_probability"] * turnout:
                continue
            primary = driver["fleet"]["primary_vehicle_id"]
            reserve = driver["fleet"]["reserve_vehicle_id"]
            vehicle_id = primary
            if rng.random() < 0.12 and reserve not in reserve_in_use:
                vehicle_id = reserve
                reserve_in_use.add(reserve)
            start_hour = rng.randint(4, 11) if profile["schedule"] == "morning" else rng.randint(14, 21)
            start = day + pd.Timedelta(hours=start_hour, minutes=rng.randrange(60))
            stop = min(
                start + pd.Timedelta(minutes=rng.randint(120, 540)),
                day + pd.Timedelta(hours=23, minutes=59),
            )
            zone = rng.choice(zones[profile["home_borough"]])
            sessions.append(
                {
                    "_id": f"v2-{day:%Y%m%d}-{driver['driver_id']}",
                    "is_synthetic": True,
                    "driver_id": driver["driver_id"],
                    "vehicle_id": vehicle_id,
                    "location": {
                        "start_zone_id": zone,
                        "borough": profile["home_borough"],
                    },
                    "shift": {
                        "online_at": start.isoformat(),
                        "offline_at": stop.isoformat(),
                        "assignment": "primary" if vehicle_id == primary else "reserve",
                    },
                    "events": [
                        {"type": "online", "at": start.isoformat()},
                        {"type": "offline", "at": stop.isoformat()},
                    ],
                }
            )
    for name, rows in [
        ("drivers", drivers),
        ("vehicles", vehicles),
        ("sessions", sessions),
    ]:
        path = DATA / "synthetic" / f"{name}.jsonl"
        path.write_text("".join(json.dumps(row) + chr(10) for row in rows), encoding="utf-8")
    return len(sessions)
