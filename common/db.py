"""Thin SQL layer with two drivers behind one interface, so the repository code is identical everywhere.

  PsycopgDb  - a normal Postgres connection (local Docker, CI).        Selected by DATABASE_URL.
  DataApiDb  - the RDS Data API (Aurora, from Lambda, no VPC needed).  Selected by DB_CLUSTER_ARN + DB_SECRET_ARN.

SQL uses named parameters written `:name`. Write `CAST(:x AS numeric)` / `CAST(col AS float8)` explicitly rather than
relying on implicit conversions: the Data API only exchanges strings, longs, doubles and booleans.
Statements are single statements (the Data API does not accept scripts).
"""
from __future__ import annotations

import os
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Protocol

from common.config import cfg
from common.log import log
from common.tracing import span

_PARAM = re.compile(r"(?<!:):([A-Za-z_]\w*)")


def _label(sql: str) -> str:
    """Statement text for traces: first words only, never parameter values."""
    return " ".join(sql.split())[:70]


@dataclass
class Result:
    rows: list[dict] = field(default_factory=list)
    rowcount: int = 0


class Tx(Protocol):
    def execute(self, sql: str, **params: Any) -> Result: ...
    def execute_many(self, sql: str, rows: list[dict]) -> None: ...   # one statement, many parameter sets (bulk load)


class Db(Protocol):
    def execute(self, sql: str, **params: Any) -> Result: ...
    def tx(self) -> Any: ...  # context manager yielding a Tx; commits on success, rolls back on any exception


# ------------------------------------------------------------------ local / CI
class PsycopgDb:
    def __init__(self, url: str, schema: str | None = None) -> None:
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool

        opts = f"-c search_path={schema},public" if schema else None
        self.pool = ConnectionPool(url, min_size=1, max_size=10, kwargs={"row_factory": dict_row, "options": opts},
                                   open=True)

    @staticmethod
    def _run(conn, sql: str, params: dict) -> Result:
        with span("db.query", **{"db.system": "postgresql", "db.statement": _label(sql)}), conn.cursor() as cur:
            cur.execute(_PARAM.sub(r"%(\1)s", sql), params)
            return Result(cur.fetchall() if cur.description else [], max(cur.rowcount, 0))

    def execute(self, sql: str, **params: Any) -> Result:
        with self.pool.connection() as conn:
            return self._run(conn, sql, params)

    @contextmanager
    def tx(self) -> Iterator[Tx]:
        with self.pool.connection() as conn, conn.transaction():
            yield _PsycopgTx(conn)

    def execute_many(self, sql: str, rows: list[dict]) -> None:
        with self.tx() as t:
            t.execute_many(sql, rows)


class _PsycopgTx:
    def __init__(self, conn) -> None:
        self.conn = conn

    def execute(self, sql: str, **params: Any) -> Result:
        return PsycopgDb._run(self.conn, sql, params)

    def execute_many(self, sql: str, rows: list[dict]) -> None:
        with self.conn.cursor() as cur:
            cur.executemany(_PARAM.sub(r"%(\1)s", sql), rows)


# ------------------------------------------------------------------ Aurora Data API
def _to_field(v: Any) -> dict:
    if v is None:
        return {"isNull": True}
    if isinstance(v, bool):
        return {"booleanValue": v}
    if isinstance(v, int):
        return {"longValue": v}
    if isinstance(v, float):
        return {"doubleValue": v}
    return {"stringValue": str(v)}


def _from_field(f: dict) -> Any:
    if f.get("isNull"):
        return None
    return next(iter(f.values()))


class DataApiDb:
    # Aurora Serverless v2 can auto-pause; the first call after a pause fails until it resumes (~15 s).
    RESUME_ERRORS = ("DatabaseResumingException", "resuming")

    def __init__(self, cluster_arn: str, secret_arn: str, database: str, client=None) -> None:
        import boto3

        self.cluster, self.secret, self.database = cluster_arn, secret_arn, database
        self.client = client or boto3.client("rds-data", region_name=cfg()["region"])

    def _call(self, sql: str, params: dict, tx_id: str | None = None) -> Result:
        kw: dict = {"resourceArn": self.cluster, "secretArn": self.secret, "database": self.database,
                    "sql": sql, "includeResultMetadata": True,
                    "parameters": [{"name": k, "value": _to_field(v)} for k, v in params.items()]}
        if tx_id:
            kw["transactionId"] = tx_id
        for attempt in range(8):
            try:
                with span("db.query", **{"db.system": "aurora-data-api", "db.statement": _label(sql)}):
                    r = self.client.execute_statement(**kw)
                break
            except Exception as e:
                if tx_id is None and attempt < 7 and any(s in str(e) for s in self.RESUME_ERRORS):
                    log("db_resuming", None, attempt=attempt)
                    time.sleep(3)
                    continue
                raise
        cols = [c["name"] for c in r.get("columnMetadata", [])]
        rows = [dict(zip(cols, (_from_field(f) for f in rec), strict=True)) for rec in r.get("records", [])]
        return Result(rows, r.get("numberOfRecordsUpdated", 0))

    def execute(self, sql: str, **params: Any) -> Result:
        return self._call(sql, params)

    BATCH = 200  # parameter sets per BatchExecuteStatement call (API maximum is 1000)

    def _batch(self, sql: str, rows: list[dict], tx_id: str) -> None:
        for i in range(0, len(rows), self.BATCH):
            sets = [[{"name": k, "value": _to_field(v)} for k, v in row.items()] for row in rows[i:i + self.BATCH]]
            with span("db.batch", **{"db.system": "aurora-data-api", "db.statement": _label(sql)}):
                self.client.batch_execute_statement(resourceArn=self.cluster, secretArn=self.secret, database=self.database,
                                                    sql=sql, parameterSets=sets, transactionId=tx_id)

    @contextmanager
    def tx(self) -> Iterator[Tx]:
        tid = self._begin()
        try:
            yield _DataApiTx(self, tid)
        except BaseException:
            self.client.rollback_transaction(resourceArn=self.cluster, secretArn=self.secret, transactionId=tid)
            raise
        self.client.commit_transaction(resourceArn=self.cluster, secretArn=self.secret, transactionId=tid)

    def _begin(self) -> str:
        for attempt in range(8):
            try:
                return self.client.begin_transaction(resourceArn=self.cluster, secretArn=self.secret,
                                                     database=self.database)["transactionId"]
            except Exception as e:
                if attempt < 7 and any(s in str(e) for s in self.RESUME_ERRORS):
                    time.sleep(3)
                    continue
                raise
        raise RuntimeError("unreachable")


class _DataApiTx:
    def __init__(self, db: DataApiDb, tid: str) -> None:
        self.db, self.tid = db, tid

    def execute(self, sql: str, **params: Any) -> Result:
        return self.db._call(sql, params, self.tid)

    def execute_many(self, sql: str, rows: list[dict]) -> None:
        self.db._batch(sql, rows, self.tid)


# ------------------------------------------------------------------ selection
_db: Db | None = None


def db() -> Db:
    global _db
    if _db is None:
        if os.environ.get("DB_CLUSTER_ARN"):
            _db = DataApiDb(os.environ["DB_CLUSTER_ARN"], os.environ["DB_SECRET_ARN"], os.environ.get("DB_NAME", "commerce"))
        else:
            url = os.environ.get("DATABASE_URL", "postgresql://shopmate:shopmate@127.0.0.1:5433/shopmate")
            _db = PsycopgDb(url, os.environ.get("DB_SCHEMA"))
    return _db
