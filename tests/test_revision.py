"""Verify the constrained star, documented calendar and session relationships."""

import json

import duckdb
import pytest

from src.config import DATA, DB, ROOT
from src.rag import answer


def test_warehouse_rejects_duplicate_and_orphan_keys():
    with duckdb.connect() as warehouse:
        warehouse.execute((ROOT / "sql/warehouse.sql").read_text())
        warehouse.execute("INSERT INTO dim_provider VALUES ('HV0003', 'Uber')")
        with pytest.raises(duckdb.ConstraintException):
            warehouse.execute("INSERT INTO dim_provider VALUES ('HV0003', 'Duplicate')")
        with pytest.raises(duckdb.ConstraintException):
            warehouse.execute("INSERT INTO dim_hour VALUES (1, NULL, 'Overnight')")
        with pytest.raises(duckdb.ConstraintException):
            warehouse.execute(
                """
                INSERT INTO fact_zone_hour VALUES
                (20250101, 8, 132, 'HV0003', 1, 1, 2, 10, 12, 3, 600, 0)
                """
            )


def test_holidays_and_launch_are_distinct():
    with duckdb.connect(str(DB), read_only=True) as warehouse:
        rows = warehouse.execute(
            """
            SELECT date_key, is_holiday, is_cbd_launch
            FROM dim_date WHERE date_key IN (20241225, 20250101, 20250105, 20250120)
            ORDER BY date_key
            """
        ).fetchall()
    assert rows == [
        (20241225, True, False),
        (20250101, True, False),
        (20250105, False, True),
        (20250120, True, False),
    ]


def test_driver_pay_definition_comes_from_retrieval():
    """No hard-coded answer: the definition is quoted from the retrieved dictionary chunk."""
    import inspect

    from src import rag

    assert "Total driver pay (not including" not in inspect.getsource(rag)
    result = answer("Does driver_pay exclude fees?", "extractive")
    assert result["mode"] == "extractive"
    assert result["sources"][0]["metadata"]["file"] == "hvfhs_dictionary.pdf"
    assert result["answer"].startswith("driver_pay: Total driver pay (not including tolls or tips")
    assert "fees" not in result["answer"]


@pytest.mark.parametrize(
    "generated,accepted",
    [
        (
            "driver_pay is total driver pay, not including tolls or tips and net of commission, surcharges, or taxes. [1]",
            True,
        ),
        ("driver_pay excludes tolls and tips; it is net of commission, surcharges, and taxes. [1]", True),
        ("driver_pay excludes all fees. [1]", False),
        ("Yes, driver_pay includes fees. [1]", False),
        ("driver_pay includes tips. [1]", False),
    ],
)
def test_driver_pay_generation_is_checked(monkeypatch, generated, accepted):
    """The earlier 'excludes fees' error is rejected; faithful paraphrases are kept."""
    import requests

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"choices": [{"message": {"content": generated}}]}

    monkeypatch.setattr(requests, "post", lambda *args, **kwargs: Response())
    result = answer("Does driver_pay exclude fees?", "local")
    assert result["mode"] == ("local" if accepted else "extractive fallback")
    assert result["sources"][0]["metadata"]["file"] == "hvfhs_dictionary.pdf"
    if not accepted:
        assert result["answer"].startswith("driver_pay: Total driver pay")


def test_nested_sessions_use_valid_assignments():
    def records(name):
        return [json.loads(line) for line in (DATA / "synthetic" / f"{name}.jsonl").read_text().splitlines()]

    drivers = {record["driver_id"]: record for record in records("drivers")}
    vehicles = {record["vehicle_id"] for record in records("vehicles")}
    sessions = records("sessions")
    assert 100 < len(vehicles) < len(sessions)
    assert any(session["shift"]["assignment"] == "reserve" for session in sessions)
    for session in sessions:
        fleet = drivers[session["driver_id"]]["fleet"]
        assert session["vehicle_id"] in vehicles
        assert session["vehicle_id"] in fleet.values()
        assert session["shift"]["online_at"] < session["shift"]["offline_at"]
        assert [event["type"] for event in session["events"]] == ["online", "offline"]
