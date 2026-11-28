"""Apply db/migrations/*.sql in order, once each. Works on both drivers (statements are run one at a time)."""
from __future__ import annotations

import re
from pathlib import Path

from common.db import Db
from common.log import log

MIGRATIONS = Path(__file__).resolve().parent.parent / "db" / "migrations"


def split_statements(sql: str) -> list[str]:
    """Split on `;` outside quotes. Migrations must not use $$ bodies (keeps this splitter trivial and Data-API safe)."""
    sql = re.sub(r"--[^\n]*", "", sql)
    out, buf, quote = [], [], False
    for ch in sql:
        if ch == "'":
            quote = not quote
        if ch == ";" and not quote:
            stmt = "".join(buf).strip()
            if stmt:
                out.append(stmt)
            buf = []
        else:
            buf.append(ch)
    if "".join(buf).strip():
        out.append("".join(buf).strip())
    return out


def migrate(db: Db) -> list[str]:
    db.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())")
    done = {r["version"] for r in db.execute("SELECT version FROM schema_migrations").rows}
    applied = []
    for f in sorted(MIGRATIONS.glob("*.sql")):
        if f.stem in done:
            continue
        with db.tx() as t:
            for stmt in split_statements(f.read_text()):
                if not stmt.upper().startswith("CREATE TABLE SCHEMA_MIGRATIONS"):
                    t.execute(stmt)
            t.execute("INSERT INTO schema_migrations (version) VALUES (:v)", v=f.stem)
        log("migration_applied", None, version=f.stem)
        applied.append(f.stem)
    return applied
