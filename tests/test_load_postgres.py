"""Tests du chargement PostgreSQL et du script ETL.

Les tests unitaires n'ont pas besoin de base. Le test d'intégration
(dernier test) est ignoré automatiquement si PostgreSQL n'est pas joignable.
"""
from datetime import datetime, timezone

import pandas as pd
import psycopg
import pytest

from data_pipeline import load_postgres, run_etl
from data_pipeline.load_postgres import build_run_summary, save_snapshot, vehicle_rows
from data_pipeline.transform import transform
from starter.api.dott_api import GBFSError
from starter.api.weather_api import WeatherAPIError

NOW = datetime(2026, 12, 4, 10, 0, tzinfo=timezone.utc)
WEATHER = {"current": {"temperature_2m": 5.7, "relative_humidity_2m": 94,
                       "precipitation": 0.0, "wind_speed_10m": 4.3}}


def raw_vehicle(vehicle_id, battery, disabled=False, reserved=False, range_m=10000):
    return {"bike_id": vehicle_id, "vehicle_type_id": "dott_scooter",
            "lat": 48.85, "lon": 2.35, "current_fuel_percent": battery,
            "current_range_meters": range_m, "is_disabled": disabled,
            "is_reserved": reserved, "last_reported": 1796374800}


@pytest.fixture
def fleet():
    return transform([
        raw_vehicle("a", 0.10),                       # critique, disponible
        raw_vehicle("b", 0.50, disabled=True),        # désactivé
        raw_vehicle("c", 0.90, reserved=True),        # réservé
        raw_vehicle("d", None, range_m=None),         # batterie inconnue
    ])


# --- build_run_summary -------------------------------------------------------

def test_summary_counts(fleet):
    s = build_run_summary(fleet, WEATHER, NOW)
    assert (s["total_vehicles"], s["available"], s["critical"],
            s["disabled"], s["reserved"]) == (4, 2, 1, 1, 1)


def test_summary_averages_ignore_missing_values(fleet):
    s = build_run_summary(fleet, WEATHER, NOW)
    assert s["avg_battery"] == 50.0          # (10 + 50 + 90) / 3
    assert s["avg_range_km"] == 10.0


def test_summary_weather_fields(fleet):
    s = build_run_summary(fleet, WEATHER, NOW)
    assert (s["temperature_c"], s["humidity_pct"], s["wind_kmh"]) == (5.7, 94, 4.3)


def test_summary_without_weather(fleet):
    s = build_run_summary(fleet, None, NOW)
    assert s["temperature_c"] is None and s["total_vehicles"] == 4


def test_summary_of_empty_fleet():
    s = build_run_summary(transform([]), WEATHER, NOW)
    assert s["total_vehicles"] == 0
    assert s["avg_battery"] is None


# --- vehicle_rows ------------------------------------------------------------

def test_rows_use_plain_python_types(fleet):
    rows = vehicle_rows(fleet, NOW)
    first = rows[0]
    assert first[0] == "a"
    assert type(first[7]) is bool               # is_disabled : bool Python, pas numpy
    assert first[-1] == NOW                       # ingested_at ajouté en fin de ligne
    unknown = rows[3]
    assert unknown[4] is None and unknown[5] is None   # NaN -> NULL


# --- save_snapshot avec une fausse connexion ---------------------------------

class FakeCursor:
    def __init__(self, log):
        self.log = log

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.log.append(("execute", sql.split()[0], params))

    def executemany(self, sql, rows):
        self.log.append(("executemany", sql.split()[0], len(rows)))


class FakeConnection:
    def __init__(self):
        self.log = []

    def transaction(self):
        self.log.append(("begin",))
        return FakeCursor(self.log)

    def cursor(self):
        return FakeCursor(self.log)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_save_snapshot_order_of_operations(fleet):
    conn = FakeConnection()
    saved = save_snapshot(conn, fleet, build_run_summary(fleet, WEATHER, NOW))
    assert saved == 4
    steps = [entry[:2] for entry in conn.log]
    assert steps == [("begin",), ("execute", "DELETE"),
                     ("executemany", "INSERT"), ("execute", "INSERT")]


def test_save_snapshot_with_empty_fleet_skips_vehicle_insert():
    conn = FakeConnection()
    empty = transform([])
    assert save_snapshot(conn, empty, build_run_summary(empty, None, NOW)) == 0
    assert not any(entry[0] == "executemany" for entry in conn.log)


# --- run_etl -----------------------------------------------------------------

@pytest.fixture
def fake_sources(monkeypatch):
    monkeypatch.setattr(run_etl, "get_vehicles", lambda: [raw_vehicle("a", 0.1)])
    monkeypatch.setattr(run_etl, "get_current_weather", lambda: WEATHER)


def test_run_success(fake_sources):
    conn = FakeConnection()
    assert run_etl.run(connect=lambda url, autocommit: conn) == 0
    assert ("executemany", "INSERT", 1) in conn.log


def test_run_continues_without_weather(fake_sources, monkeypatch):
    def broken_weather():
        raise WeatherAPIError("panne")
    monkeypatch.setattr(run_etl, "get_current_weather", broken_weather)
    conn = FakeConnection()
    assert run_etl.run(connect=lambda url, autocommit: conn) == 0


def test_run_fails_when_dott_is_down(monkeypatch):
    def broken_dott():
        raise GBFSError("panne")
    monkeypatch.setattr(run_etl, "get_vehicles", broken_dott)
    assert run_etl.run(connect=lambda url, autocommit: FakeConnection()) == 1


def test_run_fails_when_database_is_down(fake_sources):
    def broken_connect(url, autocommit):
        raise psycopg.OperationalError("base injoignable")
    assert run_etl.run(connect=broken_connect) == 1


def test_main_configures_logging_and_runs(monkeypatch):
    monkeypatch.setattr(run_etl, "run", lambda: 0)
    assert run_etl.main() == 0


def test_database_url_comes_from_environment(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@db:5432/x")
    assert load_postgres.database_url() == "postgresql://u:p@db:5432/x"


# --- intégration : vraie base PostgreSQL (docker-compose.dev.yml) ------------

def _real_connection():
    try:
        return psycopg.connect(load_postgres.database_url(), autocommit=True, connect_timeout=2)
    except psycopg.OperationalError:
        pytest.skip("PostgreSQL non disponible : test d'intégration ignoré")


def test_integration_save_snapshot_twice_replaces_current_fleet(fleet):
    with _real_connection() as conn:
        first = datetime(2000, 1, 1, tzinfo=timezone.utc)
        second = datetime(2000, 1, 1, 0, 5, tzinfo=timezone.utc)
        try:
            save_snapshot(conn, fleet, build_run_summary(fleet, WEATHER, first))
            save_snapshot(conn, fleet.head(2), build_run_summary(fleet.head(2), WEATHER, second))
            count = conn.execute("SELECT count(*) FROM vehicles_current").fetchone()[0]
            runs = conn.execute(
                "SELECT total_vehicles FROM ingestion_runs WHERE ingested_at IN (%s, %s) "
                "ORDER BY ingested_at", (first, second)).fetchall()
            assert count == 2
            assert [r[0] for r in runs] == [4, 2]
        finally:
            conn.execute("DELETE FROM ingestion_runs WHERE ingested_at IN (%s, %s)", (first, second))
            conn.execute("DELETE FROM vehicles_current WHERE ingested_at = %s", (second,))