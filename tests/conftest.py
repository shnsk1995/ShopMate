import os
import uuid

import pytest

os.environ["TRACING"] = "off"  # before any app module is imported: backend.app sets up tracing at import time

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://shopmate:shopmate@127.0.0.1:5433/shopmate")
MUTABLE = "rmas, refunds, tickets, order_items, orders, cart_items, carts"


@pytest.fixture(scope="session")
def pg_database():
    """A throwaway schema in the local Postgres (docker compose up -d). Skips when no database is reachable."""
    import psycopg

    from common.db import PsycopgDb
    from common.migrate import migrate

    schema = f"t_{uuid.uuid4().hex[:8]}"
    try:
        with psycopg.connect(DATABASE_URL, autocommit=True, connect_timeout=2) as c:
            c.execute(f"CREATE SCHEMA {schema}")
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"no Postgres at {DATABASE_URL}: {type(e).__name__}")
    d = PsycopgDb(DATABASE_URL, schema)
    migrate(d)
    yield d
    d.pool.close()
    with psycopg.connect(DATABASE_URL, autocommit=True) as c:
        c.execute(f"DROP SCHEMA {schema} CASCADE")


@pytest.fixture
def pg_clean(pg_database):
    """Seeded catalogue (outdoor theme), fresh stock, no customer data."""
    from common.seed import seed_catalog

    pg_database.execute(f"TRUNCATE {MUTABLE}")
    seed_catalog(pg_database, reset_stock=True)
    return pg_database


@pytest.fixture(autouse=True)
def isolated_store(tmp_path, monkeypatch, request):
    """Every test gets fresh storage; nothing touches AWS. REPO_BACKEND=postgres runs the whole suite on Postgres."""
    monkeypatch.setenv("LOCAL_STORE", str(tmp_path / "store.json"))
    monkeypatch.delenv("STORE_BACKEND", raising=False)
    monkeypatch.setenv("THEME", "outdoor")  # tests assert on the outdoor catalog; the app default is set in assistant.config.yaml
    monkeypatch.setenv("TRACING", "off")  # tests never export traces
    monkeypatch.setenv("AI_RESOURCES", "off")  # unit tests never call AWS
    monkeypatch.setenv("SEMANTIC_SEARCH", "off")  # no embedding calls in tests; semantic ranking has its own test with a fake
    import common.repo as rp
    import common.store as st
    monkeypatch.setattr(st, "_store", None)
    monkeypatch.setattr(rp, "_repo", None)
    if os.environ.get("REPO_BACKEND") == "postgres":
        import common.db as dbm
        monkeypatch.setattr(dbm, "_db", request.getfixturevalue("pg_clean"))
