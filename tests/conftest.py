"""Configuration commune des tests.

Par défaut, aucun test ne doit écrire dans un vrai Cassandra : on remplace
l'écriture d'historique de l'ETL par une fausse fonction. Les tests qui
veulent un autre comportement la remplacent à nouveau.
"""
import pytest

from data_pipeline import run_etl


@pytest.fixture(autouse=True)
def fake_cassandra_history(monkeypatch):
    monkeypatch.setattr(run_etl, "write_history", lambda df, ingested_at: len(df))