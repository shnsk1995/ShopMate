"""DataApiDb against a fake rds-data client (the real Aurora path is exercised only after deployment)."""
import pytest

from common.db import DataApiDb, _to_field
from common.migrate import split_statements


class FakeClient:
    def __init__(self, fail_first=0):
        self.calls, self.fail_first, self.log = 0, fail_first, []

    def execute_statement(self, **kw):
        self.calls += 1
        self.log.append(("exec", kw))
        if self.calls <= self.fail_first:
            raise Exception("DatabaseResumingException: cluster is resuming")
        return {"columnMetadata": [{"name": "n"}, {"name": "s"}], "records": [[{"longValue": 3}, {"stringValue": "x"}], [{"isNull": True}, {"stringValue": "y"}]],
                "numberOfRecordsUpdated": 2}

    def begin_transaction(self, **kw):
        self.log.append(("begin", kw))
        return {"transactionId": "tx1"}

    def commit_transaction(self, **kw):
        self.log.append(("commit", kw))

    def rollback_transaction(self, **kw):
        self.log.append(("rollback", kw))


def make(client):
    return DataApiDb("arn:cluster", "arn:secret", "commerce", client=client)


def test_params_and_rows_roundtrip():
    c = FakeClient()
    r = make(c).execute("SELECT :a, :b", a=5, b="t")
    assert r.rows == [{"n": 3, "s": "x"}, {"n": None, "s": "y"}] and r.rowcount == 2
    kw = c.log[0][1]
    assert {p["name"]: p["value"] for p in kw["parameters"]} == {"a": {"longValue": 5}, "b": {"stringValue": "t"}}
    assert kw["resourceArn"] == "arn:cluster" and kw["database"] == "commerce" and kw["includeResultMetadata"]


def test_field_types():
    assert _to_field(True) == {"booleanValue": True} and _to_field(1.5) == {"doubleValue": 1.5} and _to_field(None) == {"isNull": True}


def test_resuming_cluster_is_retried(monkeypatch):
    monkeypatch.setattr("common.db.time.sleep", lambda s: None)
    c = FakeClient(fail_first=2)
    assert make(c).execute("SELECT 1").rowcount == 2 and c.calls == 3


def test_other_errors_are_not_retried():
    class Boom(FakeClient):
        def execute_statement(self, **kw):
            raise Exception("syntax error")

    with pytest.raises(Exception, match="syntax"):
        make(Boom()).execute("SELEC 1")


def test_transaction_commits_and_rolls_back():
    c = FakeClient()
    with make(c).tx() as t:
        t.execute("UPDATE x SET a = :a", a=1)
    assert [k for k, _ in c.log] == ["begin", "exec", "commit"] and c.log[1][1]["transactionId"] == "tx1"
    c2 = FakeClient()
    with pytest.raises(RuntimeError), make(c2).tx() as t:
        t.execute("UPDATE x SET a = 1")
        raise RuntimeError("boom")
    assert [k for k, _ in c2.log] == ["begin", "exec", "rollback"]


def test_split_statements_ignores_comments_and_quoted_semicolons():
    sql = "-- c\nCREATE TABLE a (x text DEFAULT 'a;b');\n\nINSERT INTO a VALUES ('1'); -- end\n"
    assert split_statements(sql) == ["CREATE TABLE a (x text DEFAULT 'a;b')", "INSERT INTO a VALUES ('1')"]
