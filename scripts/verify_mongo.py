"""Verify the nested operational collections against a configured test MongoDB."""

import json
import os
import sys
from pathlib import Path

from pymongo import MongoClient
from pymongo.errors import WriteError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.init_backends import load_mongo


def main():
    """Load MongoDB twice, check the second load changes nothing, and check the stored sessions."""
    database = os.environ.get("MYSQL_DATABASE", "uber_ops")
    first_counts = load_mongo(database)
    second_counts = load_mongo(database)
    if first_counts != second_counts:
        raise AssertionError("The second load changed collection counts")
    with MongoClient(os.environ.get("MONGO_URI", "mongodb://127.0.0.1:27017")) as client:
        sessions = client[database].sessions_v2
        daily = list(
            sessions.aggregate(
                [
                    {"$group": {"_id": {"$substrBytes": ["$shift.online_at", 0, 10]}, "count": {"$sum": 1}}},
                    {"$sort": {"_id": 1}},
                ]
            )
        )
        mismatched_drivers = list(
            sessions.aggregate(
                [
                    {
                        "$lookup": {
                            "from": "drivers",
                            "localField": "driver_id",
                            "foreignField": "_id",
                            "as": "driver",
                        }
                    },
                    {"$match": {"driver": {"$size": 0}}},
                    {"$limit": 1},
                ]
            )
        )
        mismatched_vehicles = list(
            sessions.aggregate(
                [
                    {
                        "$lookup": {
                            "from": "vehicles",
                            "localField": "vehicle_id",
                            "foreignField": "_id",
                            "as": "vehicle",
                        }
                    },
                    {"$match": {"vehicle": {"$size": 0}}},
                    {"$limit": 1},
                ]
            )
        )
        if mismatched_drivers or mismatched_vehicles:
            raise AssertionError("A session references a missing driver or vehicle")
        try:
            sessions.insert_one({"_id": "course-schema-probe", "is_synthetic": False})
        except WriteError as error:
            if error.code != 121:
                raise
        else:
            sessions.delete_one({"_id": "course-schema-probe"})
            raise AssertionError("The collection validator accepted a malformed document")
        result = {
            "mongodb_version": client.server_info()["version"],
            **first_counts,
            "calendar_days": len(daily),
            "daily_min": min(row["count"] for row in daily),
            "daily_max": max(row["count"] for row in daily),
            "reserve_sessions": sessions.count_documents({"shift.assignment": "reserve"}),
            "nested_schema_validation": "rejected malformed document",
            "referential_checks": "passed",
            "repeat_load": "counts unchanged",
        }
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
