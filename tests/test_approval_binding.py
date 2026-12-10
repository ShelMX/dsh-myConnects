"""R9T5: гейт согласований привязан к операции/параметрам, имеет срок и одноразовость.

На временном Postgres. Каждый тест доказывает отдельное свойство, которое в
`v0.11.1` отсутствовало: снимок параметров не содержит JSON Schema (G3), заявка
не разрешает другую операцию/параметры, просроченная не исполняется, повтор
отклоняется, а два параллельных вызова не проходят оба.
"""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

psycopg2 = pytest.importorskip("psycopg2")

import connctl  # noqa: E402


@pytest.fixture(scope="module")
def store(pg_cluster):
    conn = psycopg2.connect(pg_cluster["dsn"])
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("insert into conn.users (id, title, kind) values ('owner','owner','owner')")
        cur.execute(
            "insert into conn.providers (code, title, category, transport, check_kind, secret_fields) "
            "values ('fake', 'Fake', 'api', 'direct', 'none', '{}')")
        schema = {"type": "object", "properties": {"x": {"type": "string"}}}
        cur.execute(
            "insert into conn.operations (provider_code, op_id, title, side, params, service_limit) "
            "values ('fake','echo','Echo','irreversible',%s,'{}'::jsonb)", (json.dumps(schema),))
        cur.execute(
            "insert into conn.operations (provider_code, op_id, title, side, params, service_limit) "
            "values ('fake','delete','Delete','irreversible','{\"type\":\"object\",\"properties\":{}}'::jsonb,'{}'::jsonb)")
        cur.execute(
            "insert into conn.connections (provider, label, scope_kind, owner_user) "
            "values ('fake','main','common','owner') returning id::text")
        connection_id = cur.fetchone()[0]
    yield {"dsn": pg_cluster["dsn"], "connection": connection_id}
    conn.close()


def invoke(store, params: dict | None = None, approval: str | None = None,
           origin: str = "mcp") -> dict:
    conn = psycopg2.connect(store["dsn"])
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            return connctl.invoke_op(cur, store["connection"], "echo", params or {}, origin, approval)
    finally:
        conn.close()


def approve(store, approval: str) -> None:
    conn = psycopg2.connect(store["dsn"])
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            outcome = connctl.decide_approval(cur, approval, "approve", "cli")
        assert outcome["found"] and outcome["status"] == "approved", outcome
    finally:
        conn.close()


def row(store, approval: str) -> dict:
    conn = psycopg2.connect(store["dsn"])
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute("select status, consumed_at, params, origin, connection_id::text, op_id "
                        "from conn.approvals where id = %s", (approval,))
            status, consumed, params, origin, connection, op_id = cur.fetchone()
        return {"status": status, "consumed": consumed, "params": params,
                "origin": origin, "connection": connection, "op_id": op_id}
    finally:
        conn.close()


# ------------------------------------------------------------------ снимок

def test_approval_snapshot_has_no_json_schema(store):
    out = invoke(store)
    assert out["status"] == "approval_required"
    stored = row(store, out["approval"])
    assert stored["params"] == {}, "в снимок не должны попасть type/properties/required"
    assert stored["connection"] == store["connection"] and stored["op_id"] == "echo"


def test_origin_mcp_and_tool_pass_check(store):
    for origin in ("mcp", "tool"):
        out = invoke(store, origin=origin)
        assert out["status"] == "approval_required", (origin, out)
        assert row(store, out["approval"])["origin"] == origin


def test_approval_required_writes_call_row(store):
    out = invoke(store, origin="tool")
    conn = psycopg2.connect(store["dsn"])
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute("select status, origin from conn.calls where approval_id = %s", (out["approval"],))
            assert cur.fetchall() == [("approval_required", "tool")]
    finally:
        conn.close()


# ------------------------------------------------------------- привязка

def test_mismatched_params_rejected_and_not_consumed(store, monkeypatch):
    approval = invoke(store, params={"x": "a"})["approval"]
    approve(store, approval)

    out = invoke(store, params={"x": "b"}, approval=approval)
    assert out["ok"] is False and out["status"] == "approval_invalid"
    assert "другой операции или параметров" in out["error"]
    assert row(store, approval)["consumed"] is None

    monkeypatch.setitem(connctl.EXECUTORS, ("fake", "echo"), lambda secrets, params: (True, "ok", None))
    good = invoke(store, params={"x": "a"}, approval=approval)
    assert good["ok"] is True, good
    assert row(store, approval)["consumed"] is not None


def test_approval_of_other_operation_rejected(store, monkeypatch):
    approval = invoke(store)["approval"]
    approve(store, approval)
    monkeypatch.setitem(connctl.EXECUTORS, ("fake", "delete"), lambda secrets, params: (True, "ok", None))
    conn = psycopg2.connect(store["dsn"])
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            out = connctl.invoke_op(cur, store["connection"], "delete", {}, "mcp", approval)
    finally:
        conn.close()
    assert out["ok"] is False and out["status"] == "approval_invalid"
    assert out["error"].endswith("другой операции или параметров") or "другой" in out["error"]
    assert row(store, approval)["consumed"] is None


def test_expired_approval_rejected(store, monkeypatch):
    approval = invoke(store)["approval"]
    approve(store, approval)
    conn = psycopg2.connect(store["dsn"])
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute("update conn.approvals set expires_at = now() - interval '1 minute' "
                        "where id = %s", (approval,))
    finally:
        conn.close()
    monkeypatch.setitem(connctl.EXECUTORS, ("fake", "echo"), lambda secrets, params: (True, "ok", None))
    out = invoke(store, approval=approval)
    assert out["ok"] is False and out["status"] == "approval_invalid"
    assert "истекло" in out["error"]
    assert row(store, approval)["consumed"] is None


def test_single_use_second_call_rejected(store, monkeypatch):
    approval = invoke(store)["approval"]
    approve(store, approval)
    monkeypatch.setitem(connctl.EXECUTORS, ("fake", "echo"), lambda secrets, params: (True, "ok", None))
    first = invoke(store, approval=approval)
    assert first["ok"] is True, first
    second = invoke(store, approval=approval)
    assert second["ok"] is False and second["status"] == "approval_invalid"
    assert "уже использовано" in second["error"]


def test_denied_approval_rejected(store):
    approval = invoke(store)["approval"]
    conn = psycopg2.connect(store["dsn"])
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            connctl.decide_approval(cur, approval, "deny", "cli")
    finally:
        conn.close()
    out = invoke(store, approval=approval)
    assert out["ok"] is False and out["status"] == "approval_invalid"
    assert "отклонено" in out["error"]


def test_parallel_reuse_only_one_wins(store, monkeypatch):
    approval = invoke(store)["approval"]
    approve(store, approval)

    def slow(secrets, params):
        import time
        time.sleep(0.2)
        return True, "ok", None

    monkeypatch.setitem(connctl.EXECUTORS, ("fake", "echo"), slow)
    barrier = threading.Barrier(2)

    def compete(i):
        barrier.wait(timeout=5)
        return invoke(store, approval=approval)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(compete, range(2)))
    ok = [item for item in results if item.get("ok") is True]
    rejected = [item for item in results if item.get("status") == "approval_invalid"]
    assert len(ok) == 1, results
    assert len(rejected) == 1, results
    assert row(store, approval)["consumed"] is not None


def test_unknown_and_malformed_approval_rejected(store):
    for bad in ("00000000-0000-0000-0000-000000000000", "not-a-uuid"):
        out = invoke(store, approval=bad)
        assert out["ok"] is False and out["status"] == "approval_invalid"
        assert "не найдено" in out["error"] or "не подтверждено" in out["error"]


def test_server_sql_migration_is_idempotent(pg_cluster):
    """`server/sql/012_...` можно применять к уже обновлённой БД повторно."""
    from pathlib import Path
    migration = Path(__file__).resolve().parents[1] / "server" / "sql" / "012_r9t5_mcp_approvals.sql"
    conn = psycopg2.connect(pg_cluster["dsn"])
    conn.autocommit = True
    try:
        for _ in range(2):
            with conn.cursor() as cur:
                for statement in connctl.split_sql(migration.read_text(encoding="utf-8")):
                    if statement.strip():
                        cur.execute(statement)
    finally:
        conn.close()
