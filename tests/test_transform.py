"""Tests des transformations ETL (data_pipeline/transform.py)."""
import pandas as pd
import pytest

from data_pipeline.transform import battery_level, transform


def make_vehicle(**overrides):
    """Un véhicule GBFS valide, modifiable champ par champ."""
    vehicle = {
        "bike_id": "abc-123",
        "vehicle_type_id": "dott_bicycle",
        "lat": 48.8566,
        "lon": 2.3522,
        "current_fuel_percent": 0.88,
        "current_range_meters": 67562,
        "is_disabled": False,
        "is_reserved": False,
        "last_reported": 1796374800,
    }
    vehicle.update(overrides)
    return vehicle


def test_battery_fraction_is_converted_to_percent():
    df = transform([make_vehicle(current_fuel_percent=0.88)])
    assert df.loc[0, "battery_pct"] == 88.0


def test_range_is_converted_to_km():
    df = transform([make_vehicle(current_range_meters=67562)])
    assert df.loc[0, "range_km"] == 67.56
    assert "range_m" not in df.columns


def test_invalid_battery_becomes_missing():
    df = transform([make_vehicle(current_fuel_percent=1.7)])
    assert pd.isna(df.loc[0, "battery_pct"])
    assert df.loc[0, "battery_level"] == "inconnu"


def test_negative_range_becomes_missing():
    df = transform([make_vehicle(current_range_meters=-5)])
    assert pd.isna(df.loc[0, "range_km"])


def test_duplicates_are_removed_keeping_last():
    df = transform([
        make_vehicle(bike_id="dup", current_fuel_percent=0.10),
        make_vehicle(bike_id="dup", current_fuel_percent=0.90),
    ])
    assert len(df) == 1
    assert df.loc[0, "battery_pct"] == 90.0


@pytest.mark.parametrize("overrides", [
    {"lat": None},
    {"lon": "pas-un-nombre"},
    {"bike_id": None},
    {"bike_id": "   "},
    {"lat": 0, "lon": 0},          # coordonnées aberrantes
    {"lat": 43.29, "lon": 5.37},   # Marseille : hors zone
])
def test_invalid_rows_are_dropped(overrides):
    df = transform([make_vehicle(**overrides)])
    assert df.empty


def test_missing_field_in_api_response_is_tolerated():
    vehicle = make_vehicle()
    del vehicle["current_range_meters"]
    df = transform([vehicle])
    assert len(df) == 1
    assert pd.isna(df.loc[0, "range_km"])


@pytest.mark.parametrize("raw, expected", [
    (True, True), (False, False), ("true", True), ("false", False),
    (1, True), (0, False), (None, False),
])
def test_boolean_flags_are_parsed(raw, expected):
    df = transform([make_vehicle(is_disabled=raw)])
    assert bool(df.loc[0, "is_disabled"]) is expected


@pytest.mark.parametrize("pct, expected", [
    (0, "critique"), (19.9, "critique"), (20, "faible"),
    (39.9, "faible"), (40, "correct"), (100, "correct"), (None, "inconnu"),
])
def test_battery_level_thresholds(pct, expected):
    assert battery_level(pct) == expected


def test_critical_flag():
    df = transform([
        make_vehicle(bike_id="low", current_fuel_percent=0.15),
        make_vehicle(bike_id="ok", current_fuel_percent=0.50),
    ])
    critical = dict(zip(df["vehicle_id"], df["is_critical"]))
    assert critical == {"low": True, "ok": False}


@pytest.mark.parametrize("disabled, reserved, expected", [
    (False, False, True), (True, False, False),
    (False, True, False), (True, True, False),
])
def test_availability_rule(disabled, reserved, expected):
    df = transform([make_vehicle(is_disabled=disabled, is_reserved=reserved)])
    assert bool(df.loc[0, "is_available"]) is expected


def test_last_reported_is_converted_to_utc_datetime():
    df = transform([make_vehicle(last_reported=1796374800)])
    value = df.loc[0, "last_reported"]
    assert value == pd.Timestamp("2026-12-04T09:00:00", tz="UTC")


def test_empty_input_returns_empty_dataframe():
    df = transform([])
    assert df.empty
    assert {"vehicle_id", "battery_pct", "range_km", "is_available"} <= set(df.columns)