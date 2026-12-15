"""The proof columns' migration on PostgreSQL (the SQLite side is in test_profile_publish_reshape.py).

In a file of its own: that module imports a fixture that refuses every PostgreSQL connection, which this test needs."""
from __future__ import annotations

from tests.test_profile_publish_reshape import NEW, _cols


def test_the_migration_is_idempotent_on_postgres(pg_registry, monkeypatch):
    from resource_explorer.registry import ProjectRegistry as PR

    assert "resource_explorer_test" in pg_registry.database_url             # the throwaway schema only
    before = _cols(pg_registry)
    assert set(NEW) <= before
    monkeypatch.setattr(PR, "_pg_schema_ready", set())
    assert _cols(PR(database_url=pg_registry.database_url)) == before
