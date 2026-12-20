"""Default offline checks and opt-in tests against actual authenticated services."""

import os
from datetime import date

import pytest

from src.operational import fleet_snapshot, locate_zone, read_operational, window


def test_session_window_boundaries(monkeypatch):
    monkeypatch.setenv("BACKEND_MODE", "snapshot")
    assert window("2025-01-31", "2025-01-31") == (
        "2025-01-31T00:00:00",
        "2025-02-01T00:00:00",
    )
    holiday = read_operational(date(2025, 1, 1), date(2025, 1, 1))["session_count"]
    ordinary = read_operational("2025-01-02", "2025-01-02")["session_count"]
    assert 0 < holiday < ordinary < 100
    assert read_operational("2024-12-01", "2025-01-31")["session_count"] > 3000
    with pytest.raises(ValueError):
        window("2025-02-01", "2025-01-01")


@pytest.mark.parametrize(
    "lon,lat,zone",
    [
        (-73.9855, 40.7580, 230),  # Times Square
        (-73.7781, 40.6413, 132),  # JFK Airport
        (-73.8740, 40.7769, 138),  # LaGuardia Airport
        (-73.5000, 40.3000, None),  # Atlantic Ocean
    ],
)
def test_point_in_zone_snapshot(monkeypatch, lon, lat, zone):
    monkeypatch.setenv("BACKEND_MODE", "snapshot")
    found = locate_zone(lon, lat)
    assert (found["zone_id"] if found else None) == zone


def test_fleet_summary_matches_session_documents():
    fleet = fleet_snapshot()
    assert fleet.assignments.sum() == 200  # one primary and one reserve per driver
    assert fleet.sessions.sum() == 4027  # every MongoDB session belongs to an assignment


@pytest.mark.skipif(
    os.environ.get("TEST_LIVE_BACKENDS") != "1",
    reason="Set TEST_LIVE_BACKENDS=1 with configured isolated services",
)
def test_live_reads_and_access_control(monkeypatch):
    import pymysql
    from pymongo import MongoClient
    from pymongo.errors import OperationFailure

    monkeypatch.setenv("BACKEND_MODE", "snapshot")
    offline = read_operational("2025-01-01", "2025-01-01")
    monkeypatch.setenv("BACKEND_MODE", "live")
    live = read_operational("2025-01-01", "2025-01-01")
    assert live["session_count"] == offline["session_count"] > 0
    assert live["sessions"].to_dict("records") == offline["sessions"].to_dict("records")
    assert len(live["geometry"]["features"]) == 263
    assert live["fleet"].equals(offline["fleet"])
    for lon, lat in [(-73.9855, 40.7580), (-73.7781, 40.6413), (-73.5, 40.3)]:
        monkeypatch.setenv("BACKEND_MODE", "snapshot")
        expected = locate_zone(lon, lat)
        monkeypatch.setenv("BACKEND_MODE", "live")
        found = locate_zone(lon, lat)
        assert (found or {}).get("zone_id") == (expected or {}).get("zone_id")
    sql = pymysql.connect(
        host=os.environ.get("MYSQL_HOST", "127.0.0.1"),
        port=int(os.environ.get("MYSQL_PORT", "3306")),
        user="project_reader",
        password=os.environ["APP_MYSQL_PASSWORD"],
        database="uber_ops",
    )
    try:
        with sql.cursor() as c, pytest.raises(pymysql.err.OperationalError) as error:
            c.execute("DELETE FROM zones WHERE 1=0")
        assert error.value.args[0] == 1142
    finally:
        sql.close()
    client = MongoClient(
        os.environ.get("APP_MONGO_HOST", "127.0.0.1"),
        int(os.environ.get("APP_MONGO_PORT", "27017")),
        username="project_reader",
        password=os.environ["APP_MONGO_PASSWORD"],
        authSource="uber_ops",
    )
    try:
        with pytest.raises(OperationFailure) as error:
            client.uber_ops.sessions_v2.delete_many({"_id": "nonexistent-permission-probe"})
        assert error.value.code == 13
    finally:
        client.close()
