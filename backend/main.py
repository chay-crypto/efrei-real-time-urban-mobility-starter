"""API REST de la plateforme Urban Mobility.

Lancement en local : uvicorn backend.main:app --reload
Documentation : http://localhost:8000/docs
"""
import os

import psycopg
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from backend import metrics
from backend.routers import health, stats, vehicles

app = FastAPI(
    title="Urban Mobility API",
    description="Flotte Dott à Paris : véhicules, indicateurs et historique.",
    version=os.getenv("APP_VERSION", "dev"),
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("CORS_ORIGINS", "http://localhost:5173").split(","),
    allow_methods=["GET"],
    allow_headers=["*"],
)


app.middleware("http")(metrics.track_requests)


@app.exception_handler(psycopg.OperationalError)
def database_unavailable(request: Request, exc: psycopg.OperationalError):
    return JSONResponse(status_code=503, content={"detail": "Base de données indisponible"})


app.include_router(health.router)
app.include_router(vehicles.router)
app.include_router(stats.router)
app.include_router(metrics.router)
