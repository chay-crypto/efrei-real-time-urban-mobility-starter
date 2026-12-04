"""Tests des requêtes SQL sur une vraie base PostgreSQL.

Tout se passe dans une transaction annulée à la fin : les vraies données
de la base ne sont jamais modifiées. Ignoré si PostgreSQL n'est pas joignable.
"""
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from backend import db, repository
from backend.repository import VehicleFilters

NOW = datetime.now(timezone.utc)

FLEET = [
    # id, type, batterie, autonomie, niveau, désactivé, réservé
    ("v1", "dott_scooter", 10.0, 5.0, "critique", False, False),
    ("v2", "dott_scooter", 35.0, 15.0, "faible", False, True),
    ("v3", "dott_bicycle", 80.0, 120.0, "correct", False, False),
    ("v4", "dott_bicycle", None, None, "inconnu", True, False),
]


@pytest.fixture
def conn():
    try:
        connection = psycopg.connect(db.database_url(), row_factory=psycopg.rows.dict_row,
                                     connect_timeout=2)
    except psycopg.OperationalError:
        pytest.skip("PostgreSQL non disponible : tests SQL ignorés")
    with connection:
        connection.execute("DELETE FROM vehicles_current")
        connection.execute("DELETE FROM ingestion_runs")
        for vid, vtype, battery, range_km, level, disabled, reserved in FLEET:
            connection.execute(
                "INSERT INTO vehicles_current VALUES (%s,%s,48.85,2.35,%s,%s,%s,%s,%s,%s,%s,NULL,%s)",
                (vid, vtype, battery, range_km, level, disabled, reserved,
                 not disabled and not reserved, level == "critique", NOW))
        for hours_ago, critical in [(30, 9), (2, 5), (1, 4)]:
            connection.execute(
                "INSERT INTO ingestion_runs (ingested_at, total_vehicles, available, critical, "
                "disabled, reserved, avg_battery) VALUES (%s, 4, 2, %s, 1, 1, 41.7)",
                (NOW - timedelta(hours=hours_ago), critical))
        yield connection
        connection.rollback()


def ids(rows):
    return [r["vehicle_id"] for r in rows]


def test_list_all_sorted_by_battery_unknown_last(conn):
    assert ids(repository.list_vehicles(conn, VehicleFilters())) == ["v1", "v2", "v3", "v4"]


@pytest.mark.parametrize("filters, expected", [
    (VehicleFilters(max_battery=19.9), ["v1"]),
    (VehicleFilters(min_battery=30, max_battery=90), ["v2", "v3"]),
    (VehicleFilters(min_range_km=100), ["v3"]),
    (VehicleFilters(available=True), ["v1", "v3"]),
    (VehicleFilters(available=False), ["v2", "v4"]),
    (VehicleFilters(vehicle_type="dott_bicycle"), ["v3", "v4"]),
    (VehicleFilters(battery_level="critique"), ["v1"]),
    (VehicleFilters(limit=2), ["v1", "v2"]),
])
def test_filters(conn, filters, expected):
    assert ids(repository.list_vehicles(conn, filters)) == expected


def test_filter_value_cannot_inject_sql(conn):
    evil = VehicleFilters(vehicle_type="x' OR '1'='1")
    assert repository.list_vehicles(conn, evil) == []


def test_get_vehicle(conn):
    assert repository.get_vehicle(conn, "v3")["battery_level"] == "correct"
    assert repository.get_vehicle(conn, "absent") is None


def test_vehicle_types(conn):
    assert repository.vehicle_types(conn) == ["dott_bicycle", "dott_scooter"]


def test_kpis(conn):
    k = repository.kpis(conn)
    assert (k["total"], k["available"], k["critical"], k["disabled"], k["reserved"]) == (4, 2, 1, 1, 1)
    assert k["avg_battery"] == 41.7          # (10 + 35 + 80) / 3, NULL ignoré
    assert k["avg_range_km"] == 46.67
    assert k["last_ingestion"] is not None


def test_battery_histogram(conn):
    assert repository.battery_histogram(conn) == {10: 1, 30: 1, 80: 1}


def test_range_histogram_caps_last_bucket(conn):
    assert repository.range_histogram(conn) == {0: 1, 10: 1, 100: 1}


def test_battery_levels(conn):
    assert repository.battery_levels(conn) == {"critique": 1, "faible": 1, "correct": 1, "inconnu": 1}


def test_history_only_returns_requested_period_in_order(conn):
    rows = repository.history(conn, hours=24)
    assert [r["critical"] for r in rows] == [5, 4]
