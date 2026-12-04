"""Tests des routes de l'API, sans base : le module repository est remplacé."""
from datetime import datetime, timezone

import psycopg
import pytest
from fastapi.testclient import TestClient

from backend import db, repository
from backend.main import app

NOW = datetime(2026, 12, 4, 10, 0, tzinfo=timezone.utc)

VEHICLE = {
    "vehicle_id": "abc", "vehicle_type": "dott_scooter", "lat": 48.85, "lon": 2.35,
    "battery_pct": 15.0, "range_km": 8.5, "battery_level": "critique",
    "is_disabled": False, "is_reserved": False, "is_available": True,
    "is_critical": True, "last_reported": NOW,
}
KPIS = {"total": 10, "available": 8, "critical": 2, "disabled": 1, "reserved": 1,
        "avg_battery": 55.5, "avg_range_km": 30.2, "last_ingestion": NOW}


@pytest.fixture
def client():
    app.dependency_overrides[db.get_connection] = lambda: "fake-conn"
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def captured(monkeypatch):
    """Remplace list_vehicles et garde les filtres reçus."""
    calls = []

    def fake(conn, filters):
        calls.append(filters)
        return [VEHICLE]

    monkeypatch.setattr(repository, "list_vehicles", fake)
    return calls


# --- véhicules ---------------------------------------------------------------

def test_list_vehicles_without_filters(client, captured):
    r = client.get("/api/vehicles")
    assert r.status_code == 200
    assert r.json()["count"] == 1
    assert r.json()["vehicles"][0]["vehicle_id"] == "abc"
    assert captured[0] == repository.VehicleFilters()


def test_list_vehicles_passes_filters(client, captured):
    r = client.get("/api/vehicles", params={
        "min_battery": 10, "max_battery": 40, "min_range_km": 5, "available": "true",
        "vehicle_type": "dott_scooter", "battery_level": "faible", "limit": 50})
    assert r.status_code == 200
    assert captured[0] == repository.VehicleFilters(10, 40, 5, True, "dott_scooter", "faible", 50)


@pytest.mark.parametrize("params", [
    {"min_battery": -1}, {"max_battery": 101}, {"min_range_km": -3},
    {"battery_level": "bof"}, {"limit": 0}, {"min_battery": 60, "max_battery": 20},
])
def test_invalid_filters_are_rejected(client, captured, params):
    assert client.get("/api/vehicles", params=params).status_code == 422
    assert captured == []


def test_critical_shortcut_uses_critical_level(client, captured):
    r = client.get("/api/vehicles/critical")
    assert r.status_code == 200
    assert captured[0].battery_level == "critique"


def test_vehicle_types(client, monkeypatch):
    monkeypatch.setattr(repository, "vehicle_types", lambda conn: ["dott_bicycle", "dott_scooter"])
    assert client.get("/api/vehicles/types").json() == ["dott_bicycle", "dott_scooter"]


def test_get_vehicle_found(client, monkeypatch):
    monkeypatch.setattr(repository, "get_vehicle", lambda conn, vid: VEHICLE)
    r = client.get("/api/vehicles/abc")
    assert r.status_code == 200 and r.json()["battery_level"] == "critique"


def test_get_vehicle_not_found(client, monkeypatch):
    monkeypatch.setattr(repository, "get_vehicle", lambda conn, vid: None)
    assert client.get("/api/vehicles/zzz").status_code == 404


# --- statistiques ------------------------------------------------------------

def test_kpis(client, monkeypatch):
    monkeypatch.setattr(repository, "kpis", lambda conn: KPIS)
    body = client.get("/api/stats/kpis").json()
    assert body["total"] == 10 and body["critical"] == 2 and body["avg_battery"] == 55.5


def test_battery_distribution_fills_empty_buckets(client, monkeypatch):
    monkeypatch.setattr(repository, "battery_histogram", lambda conn: {0: 3, 90: 7})
    body = client.get("/api/stats/battery-distribution").json()
    assert len(body) == 10
    assert body[0] == {"label": "0-10 %", "count": 3}
    assert body[1] == {"label": "10-20 %", "count": 0}
    assert body[-1] == {"label": "90+ %", "count": 7}


def test_range_distribution_has_open_last_bucket(client, monkeypatch):
    monkeypatch.setattr(repository, "range_histogram", lambda conn: {100: 4})
    body = client.get("/api/stats/range-distribution").json()
    assert len(body) == 11
    assert body[-1] == {"label": "100+ km", "count": 4}


def test_status_breakdown(client, monkeypatch):
    monkeypatch.setattr(repository, "battery_levels", lambda conn: {"critique": 2, "correct": 8})
    monkeypatch.setattr(repository, "kpis", lambda conn: KPIS)
    body = client.get("/api/stats/status").json()
    assert body["by_battery_level"] == {"critique": 2, "faible": 0, "correct": 8, "inconnu": 0}
    assert body["by_status"] == {"disponible": 8, "désactivé": 1, "réservé": 1}


def test_history(client, monkeypatch):
    received = {}

    def fake(conn, hours):
        received["hours"] = hours
        return [{"ingested_at": NOW, "total_vehicles": 10, "available": 8, "critical": 2,
                 "avg_battery": 50.0, "avg_range_km": 20.0, "temperature_c": 5.0,
                 "precipitation_mm": 0.0, "wind_kmh": 3.0}]

    monkeypatch.setattr(repository, "history", fake)
    r = client.get("/api/stats/history", params={"hours": 6})
    assert r.status_code == 200 and len(r.json()) == 1 and received["hours"] == 6


def test_history_rejects_too_long_period(client):
    assert client.get("/api/stats/history", params={"hours": 10000}).status_code == 422


# --- santé et erreurs --------------------------------------------------------

class OkConnection:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, query):
        return None


def test_liveness_never_touches_database(client, monkeypatch):
    def boom():
        raise AssertionError("la liveness ne doit pas ouvrir de connexion")
    monkeypatch.setattr(db, "open_connection", boom)
    assert client.get("/api/health/live").status_code == 200


def test_readiness_ok(client, monkeypatch):
    monkeypatch.setattr(db, "open_connection", OkConnection)
    assert client.get("/api/health").json() == {"status": "ok", "database": "ok"}


def test_readiness_when_database_is_down(client, monkeypatch):
    def down():
        raise psycopg.OperationalError("connexion refusée")
    monkeypatch.setattr(db, "open_connection", down)
    r = client.get("/api/health")
    assert r.status_code == 503 and r.json()["database"] == "unreachable"


def test_database_error_becomes_503(client, monkeypatch):
    def down(conn):
        raise psycopg.OperationalError("connexion perdue")
    monkeypatch.setattr(repository, "kpis", down)
    r = client.get("/api/stats/kpis")
    assert r.status_code == 503
    assert r.json() == {"detail": "Base de données indisponible"}


def test_get_connection_opens_and_closes(monkeypatch):
    events = []

    class Conn(OkConnection):
        def __exit__(self, *exc):
            events.append("closed")
            return False

    monkeypatch.setattr(db, "open_connection", Conn)
    gen = db.get_connection()
    assert isinstance(next(gen), Conn)
    with pytest.raises(StopIteration):
        next(gen)
    assert events == ["closed"]


def test_openapi_documentation_is_available(client):
    paths = client.get("/openapi.json").json()["paths"]
    assert {"/api/vehicles", "/api/stats/kpis", "/api/health"} <= set(paths)
