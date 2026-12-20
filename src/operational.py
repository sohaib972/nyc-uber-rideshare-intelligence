"""Read-only application queries across MySQL reference tables and MongoDB.

Set BACKEND_MODE=live and the APP_* connection variables documented in README.
Snapshot mode uses the bundled source files and is always labeled explicitly.
The date filter counts sessions that START in the interval, not online supply.

Live queries used by the app:
* MySQL: zone names, and a fleet summary joining drivers, assignments and vehicles;
* MongoDB: session counts by start zone, zone geometry for the map, and
  locate_zone(), a $geoIntersects point-in-polygon lookup on the 2dsphere index.
Snapshot mode computes the same results from the bundled files, so the live test
can compare the two.
"""

import json
import os
from datetime import date, timedelta

import pandas as pd
import pymysql
from pymongo import MongoClient

from src.config import DATA

FLEET_SQL = """
    SELECT d.home_borough, a.role, count(*) AS assignments,
           sum(v.is_accessible) AS accessible_vehicles, sum(a.sessions) AS sessions
    FROM assignments a
    JOIN drivers d ON d.driver_id = a.driver_id
    JOIN vehicles v ON v.vehicle_id = a.vehicle_id
    GROUP BY d.home_borough, a.role
    ORDER BY d.home_borough, a.role
"""
FLEET_COLUMNS = ["home_borough", "role", "assignments", "accessible_vehicles", "sessions"]


def mysql_reader():
    """Connection as the read-only project_reader account."""
    return pymysql.connect(
        host=os.environ.get("MYSQL_HOST", "127.0.0.1"),
        port=int(os.environ.get("MYSQL_PORT", "3306")),
        user="project_reader",
        password=os.environ["APP_MYSQL_PASSWORD"],
        database=os.environ.get("MYSQL_DATABASE", "uber_ops"),
        connect_timeout=5,
        read_timeout=10,
        cursorclass=pymysql.cursors.DictCursor,
    )


def mongo_reader():
    """Client as the read-only project_reader account."""
    return MongoClient(
        os.environ.get("APP_MONGO_HOST", "127.0.0.1"),
        int(os.environ.get("APP_MONGO_PORT", "27017")),
        username="project_reader",
        password=os.environ["APP_MONGO_PASSWORD"],
        authSource=os.environ.get("MYSQL_DATABASE", "uber_ops"),
        serverSelectionTimeoutMS=5000,
        socketTimeoutMS=10000,
    )


def fleet_snapshot():
    """FLEET_SQL computed from the bundled fixture files."""
    from src.init_backends import assignment_rows, lines

    drivers = {d["driver_id"]: d for d in lines("drivers")}
    vehicles = {v["vehicle_id"]: v for v in lines("vehicles")}
    rows = [
        {
            "home_borough": drivers[driver]["profile"]["home_borough"],
            "role": role,
            "accessible": int(vehicles[vehicle]["accessible"]),
            "sessions": sessions,
        }
        for driver, role, vehicle, _, _, sessions in assignment_rows(
            list(drivers.values()), lines("sessions")
        )
    ]
    frame = (
        pd.DataFrame(rows)
        .groupby(["home_borough", "role"])
        .agg(
            assignments=("role", "size"),
            accessible_vehicles=("accessible", "sum"),
            sessions=("sessions", "sum"),
        )
        .reset_index()
    )
    return normalise_fleet(frame)


def normalise_fleet(frame):
    """Same column order and integer types for live and snapshot results."""
    frame = pd.DataFrame(frame, columns=FLEET_COLUMNS)
    for column in FLEET_COLUMNS[2:]:
        frame[column] = frame[column].astype(int)
    return frame.sort_values(["home_borough", "role"]).reset_index(drop=True)


def _inside_ring(lon, lat, ring):
    """Ray casting: is the point inside one polygon ring ([lon, lat] pairs)?"""
    inside = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
        if (y1 > lat) != (y2 > lat) and lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def _inside_geometry(lon, lat, geometry):
    """Point in a GeoJSON Polygon or MultiPolygon, respecting holes."""
    polygons = geometry["coordinates"] if geometry["type"] == "MultiPolygon" else [geometry["coordinates"]]
    for polygon in polygons:
        if _inside_ring(lon, lat, polygon[0]) and not any(
            _inside_ring(lon, lat, hole) for hole in polygon[1:]
        ):
            return True
    return False


def locate_zone(lon, lat):
    """Which taxi zone contains a point? MongoDB finds the polygon, MySQL adds its borough.

    Returns {"zone_id", "zone_name", "borough", "service_zone", "source"} or None.
    """
    mode = os.environ.get("BACKEND_MODE", "snapshot")
    point = {"type": "Point", "coordinates": [float(lon), float(lat)]}
    if mode == "live":
        client = mongo_reader()
        try:
            database = os.environ.get("MYSQL_DATABASE", "uber_ops")
            match = client[database].zones.find_one(
                {"geometry": {"$geoIntersects": {"$geometry": point}}}, {"_id": 1}
            )
        finally:
            client.close()
        if match is None:
            return None
        sql = mysql_reader()
        try:
            with sql.cursor() as cur:
                cur.execute(
                    "SELECT zone_id, zone_name, borough, service_zone FROM zones WHERE zone_id = %s",
                    [int(match["_id"])],
                )
                row = cur.fetchone()
        finally:
            sql.close()
        return dict(row, source="MongoDB $geoIntersects + MySQL zones")
    features = json.loads((DATA / "reference/zones.geojson").read_text())["features"]
    lookup = pd.read_csv(DATA / "reference/taxi_zone_lookup.csv").set_index("LocationID")
    for feature in features:
        if _inside_geometry(float(lon), float(lat), feature["geometry"]):
            zone_id = int(feature["properties"]["LocationID"])
            row = lookup.loc[zone_id]
            return {
                "zone_id": zone_id,
                "zone_name": row.Zone,
                "borough": row.Borough,
                "service_zone": row.service_zone,
                "source": "Bundled GeoJSON (offline snapshot)",
            }
    return None


def window(begin, end):
    """ISO bounds [begin 00:00, day after end 00:00) for session start times."""
    begin = date.fromisoformat(str(begin))
    end = date.fromisoformat(str(end))
    if begin > end:
        raise ValueError("Start date must precede end date")
    return (
        begin.isoformat() + "T00:00:00",
        (end + timedelta(days=1)).isoformat() + "T00:00:00",
    )


def read_operational(begin, end):
    """Session counts by zone, zone geometry and the fleet summary for a date range."""
    lower, upper = window(begin, end)
    mode = os.environ.get("BACKEND_MODE", "snapshot")
    if mode not in ("snapshot", "live"):
        raise ValueError("BACKEND_MODE must be snapshot or live")
    if mode == "live":
        db_name = os.environ.get("MYSQL_DATABASE", "uber_ops")
        sql = mysql_reader()
        try:
            with sql.cursor() as cur:
                cur.execute("SELECT zone_id,zone_name,borough FROM zones ORDER BY zone_id")
                zones = pd.DataFrame(cur.fetchall(), columns=["zone_id", "zone_name", "borough"])
                cur.execute(FLEET_SQL)
                fleet = normalise_fleet(cur.fetchall())
        finally:
            sql.close()
        client = mongo_reader()
        try:
            db = client[db_name]
            rows = list(
                db.sessions_v2.aggregate(
                    [
                        {
                            "$match": {
                                "is_synthetic": True,
                                "shift.online_at": {"$gte": lower, "$lt": upper},
                            }
                        },
                        {
                            "$group": {
                                "_id": "$location.start_zone_id",
                                "sessions": {"$sum": 1},
                            }
                        },
                        {"$project": {"_id": 0, "zone_id": "$_id", "sessions": 1}},
                    ]
                )
            )
            geometry = {
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "properties": {"LocationID": x["_id"], "zone": x["name"]},
                        "geometry": x["geometry"],
                    }
                    for x in db.zones.find({})
                ],
            }
        finally:
            client.close()
        label = "Live MySQL + MongoDB (read-only accounts)"
    else:
        zones = pd.read_csv(DATA / "reference/taxi_zone_lookup.csv").rename(
            columns={"LocationID": "zone_id", "Zone": "zone_name", "Borough": "borough"}
        )[["zone_id", "zone_name", "borough"]]
        sessions = pd.read_json(DATA / "synthetic/sessions.jsonl", lines=True)
        online_at = sessions["shift"].map(lambda shift: shift["online_at"])
        chosen = sessions.loc[sessions.is_synthetic & online_at.ge(lower) & online_at.lt(upper)].copy()
        chosen["zone_id"] = chosen["location"].map(lambda location: location["start_zone_id"])
        rows = chosen.groupby("zone_id").size().rename("sessions").reset_index().to_dict("records")
        geometry = json.loads((DATA / "reference/zones.geojson").read_text())
        fleet = fleet_snapshot()
        label = "Bundled files (offline snapshot; no live database connection)"
    counts = pd.DataFrame(rows, columns=["zone_id", "sessions"])
    counts = counts.merge(zones, on="zone_id", how="left", validate="many_to_one")
    if counts.zone_name.isna().any():
        raise ValueError("Session zone missing from operational reference")
    counts = counts[["zone_id", "zone_name", "borough", "sessions"]].sort_values(
        ["sessions", "zone_id"], ascending=[False, True]
    )
    return {
        "source": label,
        "mode": mode,
        "sessions": counts,
        "geometry": geometry,
        "session_count": int(counts.sessions.sum()),
        "zone_count": len(zones),
        "fleet": fleet,
    }
