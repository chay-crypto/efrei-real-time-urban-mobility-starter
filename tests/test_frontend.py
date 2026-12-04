"""Tests du dashboard : client API, préparation des données et rendu Streamlit."""
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest
import requests
from streamlit.testing.v1 import AppTest

from frontend import api_client, view_model as vm
from frontend.api_client import ApiError, MobilityApi

NOW = "2026-12-04T10:00:00Z"
VEHICLES = [
    {"vehicle_id": "a1", "vehicle_type": "dott_scooter", "lat": 48.85, "lon": 2.35,
     "battery_pct": 12.0, "range_km": 4.0, "battery_level": "critique", "is_disabled": False,
     "is_reserved": False, "is_available": True, "is_critical": True, "last_reported": NOW},
    {"vehicle_id": "b2", "vehicle_type": "dott_bicycle", "lat": 48.86, "lon": 2.34,
     "battery_pct": None, "range_km": None, "battery_level": "inconnu", "is_disabled": True,
     "is_reserved": False, "is_available": False, "is_critical": False, "last_reported": None},
]


# --- client API --------------------------------------------------------------

class FakeResponse:
    def __init__(self, payload, status=200):
        self.payload, self.status = payload, status

    def raise_for_status(self):
        if self.status >= 400:
            raise requests.HTTPError(f"{self.status}")

    def json(self):
        return self.payload


class FakeSession:
    def __init__(self, payload=None, status=200, error=None):
        self.payload, self.status, self.error = payload, status, error
        self.calls = []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, params))
        if self.error:
            raise self.error
        return FakeResponse(self.payload, self.status)


def test_base_url_from_environment(monkeypatch):
    monkeypatch.setenv("API_URL", "http://api:8000/")
    assert MobilityApi(session=FakeSession()).base_url == "http://api:8000"


def test_vehicles_sends_only_set_filters_and_lowercase_booleans():
    session = FakeSession({"count": 0, "vehicles": []})
    MobilityApi("http://x", session=session).vehicles(min_battery=10, available=True, vehicle_type=None)
    assert session.calls == [("http://x/api/vehicles", {"min_battery": 10, "available": "true"})]


@pytest.mark.parametrize("method, args, path", [
    ("kpis", (), "/api/stats/kpis"),
    ("vehicle_types", (), "/api/vehicles/types"),
    ("battery_distribution", (), "/api/stats/battery-distribution"),
    ("range_distribution", (), "/api/stats/range-distribution"),
    ("status", (), "/api/stats/status"),
    ("history", (6,), "/api/stats/history"),
])
def test_each_method_calls_its_endpoint(method, args, path):
    session = FakeSession({"ok": True})
    getattr(MobilityApi("http://x", session=session), method)(*args)
    assert session.calls[0][0] == "http://x" + path


@pytest.mark.parametrize("session", [
    FakeSession(status=503),
    FakeSession(error=requests.ConnectionError("refusé")),
])
def test_errors_become_api_error(session):
    with pytest.raises(ApiError):
        MobilityApi("http://x", session=session).kpis()


# --- préparation des données -------------------------------------------------

def test_vehicles_frame_adds_display_columns():
    df = vm.vehicles_frame(VEHICLES)
    assert df.loc[0, "color"] == vm.LEVEL_COLORS["critique"]
    assert df.loc[0, "battery_label"] == "12 %" and df.loc[0, "range_label"] == "4.0 km"
    assert df.loc[1, "battery_label"] == "inconnue" and df.loc[1, "status"] == "désactivé"


def test_vehicles_frame_empty():
    df = vm.vehicles_frame([])
    assert df.empty and "color" in df.columns


@pytest.mark.parametrize("disabled, reserved, expected", [
    (False, False, "disponible"), (False, True, "réservé"), (True, True, "désactivé"),
])
def test_vehicle_status(disabled, reserved, expected):
    assert vm.vehicle_status(disabled, reserved) == expected


def test_count_by_type():
    counts = vm.count_by_type(vm.vehicles_frame(VEHICLES + [VEHICLES[0]]))
    assert counts.to_dict("records") == [{"type": "dott_scooter", "véhicules": 2},
                                         {"type": "dott_bicycle", "véhicules": 1}]


def test_history_frame_converts_to_paris_time():
    df = vm.history_frame([{"ingested_at": NOW, "critical": 3}])
    assert str(df.loc[0, "ingested_at"].tz) == "Europe/Paris"
    assert vm.history_frame([]).empty


@pytest.mark.parametrize("minutes_ago, expected", [
    (0, "à l'instant"), (4, "il y a 4 min"), (125, "il y a 2 h 05"),
])
def test_freshness(minutes_ago, expected):
    now = datetime(2026, 12, 4, 10, 0, tzinfo=timezone.utc) + timedelta(minutes=minutes_ago)
    assert vm.freshness(NOW, now) == expected


def test_freshness_without_ingestion():
    assert vm.freshness(None) == "aucune collecte"


def test_formatting_helpers():
    assert vm.format_datetime(NOW) == "04/12/2026 11:00:00"
    assert vm.format_datetime(None) == "—"
    assert vm.fmt(54.25, "%") == "54.2 %" and vm.fmt(None, "km") == "—"


# --- rendu complet du dashboard avec une fausse API ---------------------------

class FakeApi:
    fail = False
    last_filters = None

    def __init__(self, *args, **kwargs):
        pass

    def _check(self):
        if FakeApi.fail:
            raise ApiError("API arrêtée")

    def kpis(self):
        self._check()
        return {"total": 2, "available": 1, "critical": 1, "disabled": 1, "reserved": 0,
                "avg_battery": 12.0, "avg_range_km": 4.0, "last_ingestion": NOW}

    def vehicles(self, **filters):
        self._check()
        FakeApi.last_filters = filters
        return VEHICLES

    def vehicle_types(self):
        self._check()
        return ["dott_bicycle", "dott_scooter"]

    def battery_distribution(self):
        return [{"label": "10-20 %", "count": 1}]

    def range_distribution(self):
        return [{"label": "0-10 km", "count": 1}]

    def status(self):
        return {"by_battery_level": {"critique": 1, "faible": 0, "correct": 0, "inconnu": 1},
                "by_status": {"disponible": 1, "désactivé": 1, "réservé": 0}}

    def history(self, hours):
        return [{"ingested_at": NOW, "total_vehicles": 2, "available": 1, "critical": 1,
                 "avg_battery": 12.0, "avg_range_km": 4.0, "temperature_c": 5.0,
                 "precipitation_mm": 0.2, "wind_kmh": 3.0}]


@pytest.fixture
def app(monkeypatch):
    FakeApi.fail = False
    monkeypatch.setattr(api_client, "MobilityApi", FakeApi)
    return AppTest.from_file("../frontend/app.py", default_timeout=30)


def test_dashboard_renders_kpis_and_title(app):
    app.run()
    assert not app.exception
    assert app.title[0].value == "Flotte Dott – Paris"
    labels = [m.label for m in app.metric]
    assert len(labels) == 8 and "Critiques (< 20 %)" in labels


def test_critical_toggle_filters_on_critical_level(app):
    app.run()
    app.toggle[0].set_value(True).run()
    assert FakeApi.last_filters["battery_level"] == "critique"


def test_battery_slider_sends_bounds(app):
    app.run()
    app.slider[0].set_value((20, 60)).run()
    assert FakeApi.last_filters["min_battery"] == 20 and FakeApi.last_filters["max_battery"] == 60


def test_dashboard_shows_error_when_api_is_down(app):
    FakeApi.fail = True
    app.run()
    assert "Impossible de joindre l'API" in app.error[0].value


def test_map_records_have_no_missing_values():
    import json
    records = vm.map_records(vm.vehicles_frame(VEHICLES))
    json.dumps(records, allow_nan=False)  # lève une erreur s'il reste un NaN
    assert records[1]["battery_label"] == "inconnue"
