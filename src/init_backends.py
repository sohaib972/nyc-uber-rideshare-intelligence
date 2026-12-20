"""Load the MySQL operational tables and the MongoDB documents.

Run after the pipeline: python -m src.init_backends [--mysql-only]
Connection values come from MYSQL_HOST/PORT/USER/PASSWORD/DATABASE and MONGO_URI
(see .env.example). APP_MYSQL_PASSWORD / APP_MONGO_PASSWORD create the read-only
'project_reader' accounts that the app uses.

MySQL: reference and fleet tables are dropped and rebuilt from the bundled files on
every run, so repeated loads give identical tables; etl_runs gains one row per load.
MongoDB: documents are upserted by _id, so repeated loads are also idempotent.
"""

import argparse
import json
import os
from datetime import datetime, timezone

import duckdb
import pandas as pd
import pymysql
from pymongo import MongoClient, ReplaceOne

from src.config import BUILD, DATA, DB, ROOT

# Rebuilt on every load, children before parents so foreign keys never dangle.
FLEET_TABLES = ["assignments", "vehicles", "drivers", "bases", "providers", "zones", "boroughs"]
PROVIDERS = [("HV0003", "Uber"), ("HV0005", "Lyft")]


def lines(name):
    """Records from data/synthetic/<name>.jsonl."""
    return [json.loads(x) for x in (DATA / "synthetic" / f"{name}.jsonl").read_text().splitlines()]


def schema_statements():
    """CREATE statements from sql/mysql_schema.sql, without comment lines."""
    sql = "\n".join(
        line
        for line in (ROOT / "sql/mysql_schema.sql").read_text().splitlines()
        if not line.lstrip().startswith("--")
    )
    return [statement for statement in sql.split(";") if statement.strip()]


def assignment_rows(drivers, sessions):
    """Primary and reserve assignments, with usage dates taken from the session documents."""
    usage = {}
    for session in sessions:
        key = (session["driver_id"], session["vehicle_id"])
        day = session["shift"]["online_at"][:10]
        first, last, count = usage.get(key, (day, day, 0))
        usage[key] = (min(first, day), max(last, day), count + 1)
    rows = []
    for driver in drivers:
        for role in ("primary", "reserve"):
            vehicle = driver["fleet"][f"{role}_vehicle_id"]
            first, last, count = usage.get((driver["driver_id"], vehicle), (None, None, 0))
            rows.append((driver["driver_id"], role, vehicle, first, last, count))
    return rows


def migrate_etl_runs(cursor, database):
    """Add columns introduced after the first version of etl_runs (keeps old rows)."""
    cursor.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_schema=%s AND table_name='etl_runs'",
        [database],
    )
    existing = {row[0].lower() for row in cursor.fetchall()}
    additions = {
        "scope": "VARCHAR(20)",
        "zone_hour_source": "VARCHAR(10)",
        "full_rollup_trips": "BIGINT NULL",
        "warehouse_seconds": "DECIMAL(10, 2)",
    }
    for column, kind in additions.items():
        if existing and column not in existing:
            cursor.execute(f"ALTER TABLE etl_runs ADD COLUMN {column} {kind}")


def mysql_load(database):
    """Create the schema, rebuild the fleet tables and record this warehouse load."""
    password = os.environ.get("MYSQL_PASSWORD")
    if password is None:
        raise RuntimeError("Set MYSQL_PASSWORD; do not put passwords in code.")
    conn = pymysql.connect(
        host=os.environ.get("MYSQL_HOST", "127.0.0.1"),
        port=int(os.environ.get("MYSQL_PORT", "3306")),
        user=os.environ.get("MYSQL_USER", "root"),
        password=password,
        autocommit=False,
    )
    drivers, vehicles, sessions = lines("drivers"), lines("vehicles"), lines("sessions")
    zones = pd.read_csv(DATA / "reference/taxi_zone_lookup.csv").fillna("Unknown")
    with duckdb.connect(str(DB), read_only=True) as warehouse:
        bases = warehouse.execute(
            """SELECT dispatching_base_num, hvfhs_license_num, count(*)
               FROM read_parquet(?, union_by_name=true)
               WHERE dispatching_base_num IS NOT NULL AND hvfhs_license_num IN ('HV0003', 'HV0005')
               GROUP BY 1, 2 ORDER BY 1""",
            [str(DATA / "sample/*.parquet")],
        ).fetchall()
    quality = json.loads((BUILD / "quality.json").read_text())
    with conn.cursor() as c:
        c.execute(f"CREATE DATABASE IF NOT EXISTS `{database}`")
        c.execute(f"USE `{database}`")
        c.execute("SET FOREIGN_KEY_CHECKS = 0")
        for table in FLEET_TABLES:
            c.execute(f"DROP TABLE IF EXISTS `{table}`")
        c.execute("SET FOREIGN_KEY_CHECKS = 1")
        for statement in schema_statements():
            c.execute(statement)
        migrate_etl_runs(c, database)

        boroughs = sorted(set(zones.Borough) | {d["profile"]["home_borough"] for d in drivers})
        c.executemany("INSERT INTO boroughs VALUES (%s)", [(b,) for b in boroughs])
        c.executemany(
            "INSERT INTO zones VALUES (%s, %s, %s, %s)",
            [
                tuple(x)
                for x in zones[["LocationID", "Borough", "Zone", "service_zone"]].itertuples(index=False)
            ],
        )
        c.executemany("INSERT INTO providers VALUES (%s, %s)", PROVIDERS)
        c.executemany(
            "INSERT INTO bases VALUES (%s, %s, %s, %s)",
            [(base, provider, trips, "TLC public trip sample") for base, provider, trips in bases],
        )
        c.executemany(
            "INSERT INTO drivers VALUES (%s, %s, %s, %s, %s, %s)",
            [
                (
                    d["driver_id"],
                    d["license_status"],
                    d["profile"]["home_borough"],
                    d["profile"]["schedule"],
                    d["profile"]["attendance_probability"],
                    1,
                )
                for d in drivers
            ],
        )
        c.executemany(
            "INSERT INTO vehicles VALUES (%s, %s, %s, %s, %s, %s)",
            [
                (
                    v["vehicle_id"],
                    v["accessible"],
                    v["specification"]["model_year"],
                    v["specification"]["powertrain"],
                    v["specification"]["body_style"],
                    1,
                )
                for v in vehicles
            ],
        )
        c.executemany(
            "INSERT INTO assignments VALUES (%s, %s, %s, %s, %s, %s)",
            assignment_rows(drivers, sessions),
        )
        run_id = (
            datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            + "-"
            + str(quality.get("scope", "sample"))
        )
        c.execute(
            """INSERT INTO etl_runs (run_id, scope, input_rows, accepted_rows, zone_hour_source,
                                     full_rollup_trips, warehouse_seconds)
               VALUES (%s, %s, %s, %s, %s, %s, %s)""",
            (
                run_id,
                quality.get("scope"),
                quality["input_rows"],
                quality["accepted_rows"],
                quality.get("zone_hour_source"),
                quality.get("full_rollup", {}).get("accepted_trips"),
                quality.get("seconds"),
            ),
        )
        if os.environ.get("APP_MYSQL_PASSWORD"):
            c.execute(
                "CREATE USER IF NOT EXISTS 'project_reader'@'%%' IDENTIFIED BY %s",
                [os.environ["APP_MYSQL_PASSWORD"]],
            )
            c.execute("ALTER USER 'project_reader'@'%%' IDENTIFIED BY %s", [os.environ["APP_MYSQL_PASSWORD"]])
            c.execute(f"GRANT SELECT ON `{database}`.* TO 'project_reader'@'%'")
        c.execute("SELECT count(*) FROM etl_runs")
        runs = c.fetchone()[0]
    conn.commit()
    conn.close()
    return {"mysql": "loaded", "mysql_assignments": len(drivers) * 2, "mysql_etl_runs": runs}


def load_mongo(database):
    """Load and count the operational MongoDB collections."""
    client = MongoClient(
        os.environ.get("MONGO_URI", "mongodb://127.0.0.1:27017"), serverSelectionTimeoutMS=10000
    )
    db = client[database]
    # Versioned collection keeps legacy flat records isolated on existing installations.
    collection_name = "sessions_v2"
    if collection_name not in db.list_collection_names():
        db.create_collection(
            collection_name,
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "driver_id",
                        "vehicle_id",
                        "location",
                        "shift",
                        "events",
                        "is_synthetic",
                    ],
                    "properties": {
                        "location": {"bsonType": "object", "required": ["start_zone_id", "borough"]},
                        "shift": {
                            "bsonType": "object",
                            "required": ["online_at", "offline_at", "assignment"],
                        },
                        "events": {"bsonType": "array", "minItems": 2},
                        "is_synthetic": {"enum": [True]},
                    },
                }
            },
        )
    sessions = db[collection_name]
    for name, key in [("drivers", "driver_id"), ("vehicles", "vehicle_id"), ("sessions", "_id")]:
        collection = sessions if name == "sessions" else db[name]
        records = [dict(row, _id=row[key]) for row in lines(name)]
        collection.bulk_write([ReplaceOne({"_id": row["_id"]}, row, upsert=True) for row in records])
    sessions.create_index([("shift.online_at", 1), ("location.start_zone_id", 1)])
    sessions.create_index([("driver_id", 1), ("shift.online_at", 1)])
    sessions.create_index([("vehicle_id", 1), ("shift.online_at", 1)])
    geo_path = DATA / "reference/zones.geojson"
    if geo_path.exists():
        features = json.loads(geo_path.read_text())["features"]
        docs = [
            {
                "_id": int(f["properties"]["LocationID"]),
                "name": f["properties"]["zone"],
                "borough": f["properties"].get("borough"),
                "geometry": f["geometry"],
            }
            for f in features
        ]
        db.zones.bulk_write([ReplaceOne({"_id": x["_id"]}, x, upsert=True) for x in docs])
        # Used by src.operational.locate_zone ($geoIntersects point-in-zone lookups).
        db.zones.create_index([("geometry", "2dsphere")])
    if os.environ.get("APP_MONGO_PASSWORD"):
        roles = [{"role": "read", "db": database}]
        if db.command("usersInfo", "project_reader")["users"]:
            db.command("updateUser", "project_reader", pwd=os.environ["APP_MONGO_PASSWORD"], roles=roles)
        else:
            db.command("createUser", "project_reader", pwd=os.environ["APP_MONGO_PASSWORD"], roles=roles)
    summary = {
        "mongodb_drivers": db.drivers.count_documents({}),
        "mongodb_vehicles": db.vehicles.count_documents({}),
        "mongodb_sessions": sessions.count_documents({}),
        "mongodb_zones": db.zones.count_documents({}),
    }
    client.close()
    return summary


def run(mysql_only=False):
    """Load MySQL, then MongoDB, and save a summary to build/backend_validation.json."""
    database = os.environ.get("MYSQL_DATABASE", "uber_ops")
    if not database.replace("_", "").isalnum():
        raise ValueError("Invalid database name")
    summary = mysql_load(database)
    if not mysql_only:
        summary.update(load_mongo(database))
    (BUILD / "backend_validation.json").write_text(json.dumps(summary, indent=2))
    print(summary)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--mysql-only", action="store_true", help="Skip MongoDB (for testing the MySQL load)."
    )
    run(parser.parse_args().mysql_only)
