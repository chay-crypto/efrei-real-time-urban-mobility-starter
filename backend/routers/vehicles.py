from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from backend import repository
from backend.db import get_connection
from backend.schemas import Vehicle, VehicleList

router = APIRouter(prefix="/api/vehicles", tags=["véhicules"])

BatteryLevel = Literal["critique", "faible", "correct", "inconnu"]


@router.get("", response_model=VehicleList)
def list_vehicles(
    min_battery: float | None = Query(None, ge=0, le=100, description="Batterie minimale (%)"),
    max_battery: float | None = Query(None, ge=0, le=100, description="Batterie maximale (%)"),
    min_range_km: float | None = Query(None, ge=0, description="Autonomie minimale (km)"),
    available: bool | None = Query(None, description="Uniquement disponibles (true) ou non (false)"),
    vehicle_type: str | None = Query(None, max_length=50),
    battery_level: BatteryLevel | None = None,
    limit: int = Query(5000, ge=1, le=10000),
    conn=Depends(get_connection),
):
    if min_battery is not None and max_battery is not None and min_battery > max_battery:
        raise HTTPException(status_code=422, detail="min_battery doit être <= max_battery")
    filters = repository.VehicleFilters(
        min_battery, max_battery, min_range_km, available, vehicle_type, battery_level, limit
    )
    rows = repository.list_vehicles(conn, filters)
    return VehicleList(count=len(rows), vehicles=rows)


@router.get("/critical", response_model=VehicleList)
def critical_vehicles(conn=Depends(get_connection)):
    """Raccourci du cas d'usage principal : tous les véhicules sous 20 % de batterie."""
    rows = repository.list_vehicles(conn, repository.VehicleFilters(battery_level="critique"))
    return VehicleList(count=len(rows), vehicles=rows)


@router.get("/types", response_model=list[str])
def vehicle_types(conn=Depends(get_connection)):
    return repository.vehicle_types(conn)


@router.get("/{vehicle_id}", response_model=Vehicle, responses={404: {"description": "Véhicule inconnu"}})
def get_vehicle(vehicle_id: str, conn=Depends(get_connection)):
    row = repository.get_vehicle(conn, vehicle_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Véhicule introuvable")
    return row
