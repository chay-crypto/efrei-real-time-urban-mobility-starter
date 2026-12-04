"""Format des réponses de l'API (sert aussi à la documentation Swagger)."""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class Vehicle(BaseModel):
    vehicle_id: str
    vehicle_type: str | None
    lat: float
    lon: float
    battery_pct: float | None
    range_km: float | None
    battery_level: str
    is_disabled: bool
    is_reserved: bool
    is_available: bool
    is_critical: bool
    last_reported: datetime | None


class VehicleList(BaseModel):
    count: int
    vehicles: list[Vehicle]


class Kpis(BaseModel):
    total: int
    available: int
    critical: int
    disabled: int
    reserved: int
    avg_battery: float | None
    avg_range_km: float | None
    last_ingestion: datetime | None


class Bucket(BaseModel):
    label: str
    count: int


class StatusBreakdown(BaseModel):
    by_battery_level: dict[str, int]
    by_status: dict[str, int]


class HistoryPoint(BaseModel):
    ingested_at: datetime
    total_vehicles: int
    available: int
    critical: int
    avg_battery: float | None
    avg_range_km: float | None
    temperature_c: float | None
    precipitation_mm: float | None
    wind_kmh: float | None


class Health(BaseModel):
    status: str
    database: str
