"""Connexion PostgreSQL pour l'API (lecture seule)."""
from __future__ import annotations

import os
from collections.abc import Iterator

import psycopg
from psycopg.rows import dict_row

DEFAULT_DATABASE_URL = "postgresql://mobility:mobility_dev@localhost:5432/mobility"


def database_url() -> str:
    return os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL)


def open_connection() -> psycopg.Connection:
    return psycopg.connect(database_url(), row_factory=dict_row, connect_timeout=5)


def get_connection() -> Iterator[psycopg.Connection]:
    """Dépendance FastAPI : une connexion par requête, fermée à la fin."""
    with open_connection() as conn:
        yield conn
