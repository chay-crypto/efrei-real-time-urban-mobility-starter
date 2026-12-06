"""Tests de l'exposition Prometheus (/metrics), sans base de données."""
from contextlib import contextmanager
from datetime import datetime, timezone

import psycopg
import pytest
from fastapi.testclient import TestClient

from backend import db, metrics, repository
from backend.main import app

KPIS = {"total": 10, "available": 8, "critical": 2, "disabled": 1, "reserved": 1,
        "avg_battery": 55.5, "avg_range_km": 30.2,
        "last_ingestion": datetime(2026, 12, 4, 10, 0, tzinfo=timezone.utc)}


@contextmanager
def fake_connection():
    yield "fake-conn"


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def database_ok(monkeypatch):
    monkeypatch.setattr(db, "open_connection", fake_connection)
    monkeypatch.setattr(repository, "kpis", lambda conn: KPIS)


@pytest.fixture
def database_down(monkeypatch):
    def refuse():
        raise psycopg.OperationalError("connexion refusée")
    monkeypatch.setattr(db, "open_connection", refuse)


def test_metrics_expose_fleet_indicators(client, database_ok):
    body = client.get("/metrics").text
    assert "mobility_database_up 1.0" in body
    assert 'mobility_vehicles{state="critical"} 2.0' in body
    assert 'mobility_vehicles{state="total"} 10.0' in body
    assert "mobility_battery_avg_pct 55.5" in body
    assert "mobility_last_ingestion_timestamp_seconds 1.7963784e+09" in body  # 04/12/2026 10:00 UTC


def test_metrics_still_answer_when_database_is_down(client, database_down):
    r = client.get("/metrics")
    assert r.status_code == 200
    assert "mobility_database_up 0.0" in r.text
    assert "mobility_vehicles{" not in r.text


def test_requests_are_counted_by_route_template(client, database_down):
    client.get("/api/health/live")
    body = client.get("/metrics").text
    assert 'api_requests_total{method="GET",route="/api/health/live",status="200"}' in body
    assert 'api_request_duration_seconds_count{route="/api/health/live"}' in body


def test_no_ingestion_date_means_no_freshness_metric(client, monkeypatch):
    monkeypatch.setattr(db, "open_connection", fake_connection)
    monkeypatch.setattr(repository, "kpis", lambda conn: {**KPIS, "last_ingestion": None})
    assert "mobility_last_ingestion_timestamp_seconds" not in client.get("/metrics").text


def test_metrics_route_is_hidden_from_api_docs():
    assert "/metrics" not in app.openapi()["paths"]
    assert metrics.FleetCollector().describe() == []
