"""Historisation des snapshots de la flotte dans Cassandra.

PostgreSQL garde la photo *actuelle* ; Cassandra garde *l'historique* de
chaque collecte (beaucoup d'écritures, lectures par période), ce pour quoi
elle est faite.
"""
from __future__ import annotations

import os
from datetime import datetime
from typing import Any

import pandas as pd
from cassandra import ConsistencyLevel
from cassandra.cluster import EXEC_PROFILE_DEFAULT, Cluster, ExecutionProfile
from cassandra.concurrent import execute_concurrent_with_args
from cassandra.policies import DCAwareRoundRobinPolicy, TokenAwarePolicy

from data_pipeline.load_postgres import _to_python

# Partition = (jour, heure) : ~12 collectes x ~5000 véhicules par partition.
# Assez petit pour rester performant, assez gros pour lire une heure d'un coup.
# Les données expirent après 30 jours (TTL) pour que la table ne grossisse pas sans fin.
TABLE_CQL = """
CREATE TABLE IF NOT EXISTS {keyspace}.vehicle_snapshots (
    day            date,
    hour           int,
    ingested_at    timestamp,
    vehicle_id     text,
    vehicle_type   text,
    lat            double,
    lon            double,
    battery_pct    float,
    range_km       float,
    battery_level  text,
    is_available   boolean,
    is_critical    boolean,
    PRIMARY KEY ((day, hour), ingested_at, vehicle_id)
) WITH CLUSTERING ORDER BY (ingested_at DESC, vehicle_id ASC)
  AND default_time_to_live = 2592000
"""

KEYSPACE_CQL = """
CREATE KEYSPACE IF NOT EXISTS {keyspace}
WITH replication = {{'class': 'NetworkTopologyStrategy', '{datacenter}': {rf}}}
"""

INSERT_CQL = """
INSERT INTO {keyspace}.vehicle_snapshots (
    day, hour, ingested_at, vehicle_id, vehicle_type, lat, lon,
    battery_pct, range_km, battery_level, is_available, is_critical
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

SNAPSHOT_COLUMNS = [
    "vehicle_id", "vehicle_type", "lat", "lon", "battery_pct", "range_km",
    "battery_level", "is_available", "is_critical",
]


def cassandra_settings() -> dict[str, Any]:
    """Configuration lue dans l'environnement (valeurs par défaut = dev local, 1 nœud).

    En production (3 nœuds) : CASSANDRA_RF=3, CASSANDRA_HOSTS=cassandra-0.cassandra,...
    """
    return {
        "hosts": [h.strip() for h in os.getenv("CASSANDRA_HOSTS", "127.0.0.1").split(",") if h.strip()],
        "port": int(os.getenv("CASSANDRA_PORT", "9042")),
        "keyspace": os.getenv("CASSANDRA_KEYSPACE", "mobility"),
        "datacenter": os.getenv("CASSANDRA_DC", "datacenter1"),
        "rf": int(os.getenv("CASSANDRA_RF", "1")),
        "consistency": os.getenv("CASSANDRA_WRITE_CONSISTENCY", "QUORUM").upper(),
    }


def snapshot_rows(df: pd.DataFrame, ingested_at: datetime) -> list[tuple]:
    """Prépare les lignes Cassandra : clé de partition (jour, heure) + données."""
    day, hour = ingested_at.date(), ingested_at.hour
    return [
        (day, hour, ingested_at) + tuple(_to_python(v) for v in record)
        for record in df[SNAPSHOT_COLUMNS].itertuples(index=False, name=None)
    ]


def ensure_schema(session: Any, keyspace: str, datacenter: str, rf: int) -> None:
    """Crée le keyspace et la table s'ils n'existent pas (idempotent)."""
    session.execute(KEYSPACE_CQL.format(keyspace=keyspace, datacenter=datacenter, rf=rf))
    session.execute(TABLE_CQL.format(keyspace=keyspace))


def save_history(
    session: Any, keyspace: str, df: pd.DataFrame, ingested_at: datetime,
    consistency: str = "QUORUM",
) -> int:
    """Écrit un snapshot complet. Les écritures partent en parallèle (et non en BATCH :
    un gros batch surcharge le coordinateur Cassandra)."""
    rows = snapshot_rows(df, ingested_at)
    if not rows:
        return 0
    statement = session.prepare(INSERT_CQL.format(keyspace=keyspace))
    statement.consistency_level = getattr(ConsistencyLevel, consistency)
    execute_concurrent_with_args(session, statement, rows, concurrency=50, raise_on_first_error=True)
    return len(rows)


def write_history(df: pd.DataFrame, ingested_at: datetime) -> int:
    """Connexion, création du schéma si besoin, écriture, fermeture."""
    s = cassandra_settings()
    # TokenAware : chaque écriture est envoyée directement à un nœud qui possède la donnée.
    profile = ExecutionProfile(
        load_balancing_policy=TokenAwarePolicy(DCAwareRoundRobinPolicy(local_dc=s["datacenter"]))
    )
    cluster = Cluster(
        s["hosts"], port=s["port"], protocol_version=5, connect_timeout=10,
        execution_profiles={EXEC_PROFILE_DEFAULT: profile},
    )
    try:
        session = cluster.connect()
        ensure_schema(session, s["keyspace"], s["datacenter"], s["rf"])
        return save_history(session, s["keyspace"], df, ingested_at, s["consistency"])
    finally:
        cluster.shutdown()