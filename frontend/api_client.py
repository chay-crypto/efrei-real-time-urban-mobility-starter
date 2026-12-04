"""Client HTTP du dashboard : toutes les données viennent de l'API FastAPI."""
from __future__ import annotations

import os
from typing import Any

import requests

DEFAULT_API_URL = "http://localhost:8000"


class ApiError(RuntimeError):
    """L'API est injoignable ou a répondu en erreur."""


class MobilityApi:
    def __init__(self, base_url: str | None = None, timeout: float = 10, session=None):
        self.base_url = (base_url or os.getenv("API_URL", DEFAULT_API_URL)).rstrip("/")
        self.timeout = timeout
        self.session = session or requests.Session()

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        try:
            response = self.session.get(f"{self.base_url}{path}", params=params, timeout=self.timeout)
            response.raise_for_status()
            return response.json()
        except requests.RequestException as exc:
            raise ApiError(f"Erreur en appelant {path} : {exc}") from exc

    def kpis(self) -> dict:
        return self._get("/api/stats/kpis")

    def vehicles(self, **filters: Any) -> list[dict]:
        params = {}
        for key, value in filters.items():
            if value is None:
                continue
            params[key] = str(value).lower() if isinstance(value, bool) else value
        return self._get("/api/vehicles", params)["vehicles"]

    def vehicle_types(self) -> list[str]:
        return self._get("/api/vehicles/types")

    def battery_distribution(self) -> list[dict]:
        return self._get("/api/stats/battery-distribution")

    def range_distribution(self) -> list[dict]:
        return self._get("/api/stats/range-distribution")

    def status(self) -> dict:
        return self._get("/api/stats/status")

    def history(self, hours: int) -> list[dict]:
        return self._get("/api/stats/history", {"hours": hours})
