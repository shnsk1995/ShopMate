"""Tiny key-value store. DynamoDB in AWS (STORE_BACKEND=dynamodb), JSON file locally.

Items live under (kind, id), e.g. ("order", "O-4001"). One table, pk = "<kind>#<id>".
"""
from __future__ import annotations

import json
import os
import threading
from decimal import Decimal
from pathlib import Path
from typing import Any

from common.config import ROOT, cfg, rname

_lock = threading.Lock()


def _jsonable(o: Any) -> Any:
    if isinstance(o, Decimal):
        return int(o) if o == o.to_integral_value() else float(o)
    if isinstance(o, dict):
        return {k: _jsonable(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_jsonable(v) for v in o]
    return o


class LocalStore:
    def __init__(self) -> None:
        self.path = Path(os.environ.get("LOCAL_STORE", ROOT / ".local" / "store.json"))
        self.path.parent.mkdir(exist_ok=True)

    def _load(self) -> dict:
        return json.loads(self.path.read_text()) if self.path.exists() else {}

    def get(self, kind: str, id_: str) -> dict | None:
        return self._load().get(f"{kind}#{id_}")

    def put(self, kind: str, id_: str, item: dict) -> None:
        with _lock:
            d = self._load()
            d[f"{kind}#{id_}"] = item
            self.path.write_text(json.dumps(d, indent=1))

    def list(self, kind: str) -> list[dict]:
        return [v for k, v in self._load().items() if k.startswith(f"{kind}#")]


class DynamoStore:
    def __init__(self) -> None:
        import boto3

        self.table = boto3.resource("dynamodb", region_name=cfg()["region"]).Table(rname("data"))

    def get(self, kind: str, id_: str) -> dict | None:
        r = self.table.get_item(Key={"pk": f"{kind}#{id_}"}).get("Item")
        return _jsonable(r["item"]) if r else None

    def put(self, kind: str, id_: str, item: dict) -> None:
        self.table.put_item(Item={"pk": f"{kind}#{id_}", "kind": kind, "item": json.loads(json.dumps(item), parse_float=Decimal)})

    def list(self, kind: str) -> list[dict]:
        from boto3.dynamodb.conditions import Attr

        out, kw = [], {"FilterExpression": Attr("kind").eq(kind)}
        while True:
            r = self.table.scan(**kw)
            out += [_jsonable(i["item"]) for i in r["Items"]]
            if "LastEvaluatedKey" not in r:
                return out
            kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]


_store = None


def store():
    global _store
    if _store is None:
        _store = DynamoStore() if os.environ.get("STORE_BACKEND") == "dynamodb" else LocalStore()
    return _store
