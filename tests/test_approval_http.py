"""C2: `POST /approvals/<id>` — решение согласования по HTTP, а не только из CLI.

Живой дефект: кнопка «Подтвердить» в MAX не могла сработать, потому что строка
`conn.approvals` оставалась `pending`, а HTTP-пути решения не было. Здесь
поднимается настоящий `conn_api` на свободном порту и настоящий временный
Postgres в `tmp_path`: тест доказывает коды, идемпотентность и то, что
`_run_op` по-прежнему не исполняет операцию без `status='approved'`.

Пропуск, а не падение, если нет `psycopg2` или бинарей Postgres: CI гоняет
`pytest` без склада, а этот тест — про HTTP поверх склада.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import pytest

psycopg2 = pytest.importorskip("psycopg2")

import connctl  # noqa: E402  (conftest добавляет server/ в sys.path)

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "server" / "conn_api.py"
SCHEMA = ROOT / "server" / "schema" / "conn.sql"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _wait_pg(dsn: str, process: subprocess.Popen) -> None:
    for _ in range(150):
        if process.poll() is not None:
            stderr = process.stderr.read() if process.stderr else ""
            raise AssertionError(f"postgres завершился до готовности:\n{stderr}")
        try:
            connection = psycopg2.connect(dsn, connect_timeout=1)
        except psycopg2.Error:
            time.sleep(0.1)
            continue
        connection.close()
        return
    raise AssertionError("временный postgres не поднялся за 15 с")


@pytest.fixture(scope="module")
def pg(tmp_path_factory):
    """Временный кластер Postgres в /tmp: живая БД сервера не трогается."""
    initdb = shutil.which("initdb")
    postgres = shutil.which("postgres")
    if not initdb or not postgres:
        pytest.skip("нет initdb/postgres — тест HTTP-пути согласований требует склад")
    base = tmp_path_factory.mktemp("conn-pg")
    data = base / "data"
    subprocess.run(
        [initdb, "-D", str(data), "-U", "postgres", "--auth=trust", "-E", "UTF8", "--no-locale"],
        check=True, capture_output=True, text=True, timeout=60,
    )
    port = _free_port()
    process = subprocess.Popen(
        # Только TCP: путь unix-сокета в tmp_path pytest длиннее 103 байт.
        [postgres, "-D", str(data), "-p", str(port), "-c", "listen_addresses=127.0.0.1",
         "-c", "unix_socket_directories="],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
    )
    dsn = f"postgresql://postgres@127.0.0.1:{port}/postgres"
    try:
        _wait_pg(dsn, process)
        connection = psycopg2.connect(dsn)
        connection.autocommit = True
        with connection.cursor() as cur:
            for statement in connctl.split_sql(SCHEMA.read_text(encoding="utf-8")):
                # Дамп заканчивается блоком только из `--`-комментариев; PostgreSQL
                # отвечает на такое EmptyQueryResponse, psycopg2 — ошибкой.
                if re.sub(r"--[^\n]*", "", statement).strip():
                    cur.execute(statement)
            cur.execute("insert into conn.users (id, title, kind) values ('owner', 'owner', 'owner')")
            cur.execute(
                "insert into conn.providers (code, title, category, transport, check_kind, secret_fields) "
                "values ('fake', 'Fake', 'api', 'direct', 'none', '{}')")
            cur.execute(
                "insert into conn.operations (provider_code, op_id, title, side, params, service_limit) "
                "values ('fake', 'echo', 'Echo', 'irreversible', '{}'::jsonb, '{}'::jsonb)")
            cur.execute(
                "insert into conn.connections (provider, label, scope_kind, owner_user) "
                "values ('fake', 'main', 'common', 'owner') returning id::text")
            connection_id = cur.fetchone()[0]
        yield {"dsn": dsn, "connection": connection, "connection_id": connection_id}
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()


@pytest.fixture(scope="module")
def api(pg, tmp_path_factory):
    """Настоящий `conn_api` на свободном порту со своим CONN_HOME и токеном."""
    home = tmp_path_factory.mktemp("conn-api")
    conn_home = home / ".dsh" / "conn"
    port = _free_port()
    env = {key: value for key, value in os.environ.items() if not key.startswith("CONN_")}
    # Подпроцессу нужен тот же psycopg2, что нашёл тест (он может лежать в /tmp).
    site = str(Path(psycopg2.__file__).resolve().parent.parent)
    env.update({
        "HOME": str(home),
        "CONN_HOME": str(conn_home),
        "CONN_DSN": pg["dsn"],
        "CONN_API_PORT": str(port),
        "PYTHONPATH": site + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""),
    })
    process = subprocess.Popen(
        [sys.executable, str(SERVER)], cwd=ROOT, env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
    )
    try:
        for _ in range(150):
            if process.poll() is not None:
                stderr = process.stderr.read() if process.stderr else ""
                raise AssertionError(f"conn-api завершился до готовности:\n{stderr}")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                    break
            except OSError:
                time.sleep(0.1)
        else:
            raise AssertionError("conn-api не поднялся за 15 с")
        token = (conn_home / "api-token").read_text(encoding="utf-8").strip()
        yield {"port": port, "token": token}
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()


def _post(api, path: str, payload: dict, token: str | None = None) -> tuple[int, dict]:
    headers = {"Content-Type": "application/json"}
    if token is not None:
        headers["x-conn-token"] = token
    request = urllib.request.Request(
        f"http://127.0.0.1:{api['port']}{path}",
        data=json.dumps(payload).encode(), headers=headers, method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def _request_approval(pg, origin: str = "max", params: dict | None = None) -> str:
    """Заявка через настоящий `_run_op`: pending-строка и запись в conn.calls."""
    with pg["connection"].cursor() as cur:
        out = connctl.invoke_op(cur, pg["connection_id"], "echo", params or {}, origin, None)
    assert out["status"] == "approval_required", out
    return out["approval"]


def _row(pg, approval: str) -> dict:
    with pg["connection"].cursor() as cur:
        cur.execute(
            "select status, decided_at, decided_via, result, expires_at "
            "from conn.approvals where id = %s", (approval,))
        status, decided_at, decided_via, result, expires_at = cur.fetchone()
    return {"status": status, "decided_at": decided_at, "decided_via": decided_via,
            "result": result, "expires_at": expires_at}


# --- (а) pending -> approve ---------------------------------------------------

def test_approve_marks_decided_and_audits(pg, api):
    approval = _request_approval(pg)
    status, body = _post(api, f"/approvals/{approval}",
                         {"decision": "approve", "via": "max"}, api["token"])
    assert status == 200
    assert body == {"ok": True, "id": approval, "status": "approved", "decided_via": "max"}
    row = _row(pg, approval)
    assert row["status"] == "approved"
    assert row["decided_at"] is not None
    assert row["decided_via"] == "max"
    with pg["connection"].cursor() as cur:
        cur.execute(
            "select detail from conn.audit where action = 'approval.approved' "
            "and detail->>'approval' = %s", (approval,))
        detail = cur.fetchone()
    assert detail is not None
    assert detail[0]["via"] == "max"


def test_via_defaults_to_api(pg, api):
    approval = _request_approval(pg)
    status, body = _post(api, f"/approvals/{approval}", {"decision": "deny"}, api["token"])
    assert status == 200
    assert body["decided_via"] == "api"
    assert _row(pg, approval)["decided_via"] == "api"


# --- (б) deny, затем invoke с этим approval не исполняет ----------------------

def test_deny_then_invoke_is_refused(pg, api):
    approval = _request_approval(pg)
    status, body = _post(api, f"/approvals/{approval}",
                         {"decision": "deny", "via": "max"}, api["token"])
    assert status == 200 and body["status"] == "denied"
    assert _row(pg, approval)["status"] == "denied"

    status, out = _post(api, "/invoke", {
        "connection": pg["connection_id"], "op": "echo", "params": {},
        "origin": "max", "approval": approval,
    }, api["token"])
    assert status == 200
    assert out["ok"] is False
    assert "не подтверждено" in out["error"]
    with pg["connection"].cursor() as cur:
        cur.execute("select count(*) from conn.calls where approval_id = %s and status = 'ok'",
                    (approval,))
        assert cur.fetchone()[0] == 0
        # Заявка закрыта отказом, а не висит «approval_required».
        cur.execute("select distinct status from conn.calls where approval_id = %s", (approval,))
        assert [r[0] for r in cur.fetchall()] == ["denied"]


# --- (в) повтор и противоположное решение не перезаписывают -------------------

def test_approve_twice_is_idempotent(pg, api):
    approval = _request_approval(pg)
    first_status, first = _post(api, f"/approvals/{approval}",
                                {"decision": "approve", "via": "max"}, api["token"])
    assert first_status == 200 and first["ok"] is True
    decided_at = _row(pg, approval)["decided_at"]
    time.sleep(0.01)

    second_status, second = _post(api, f"/approvals/{approval}",
                                  {"decision": "approve", "via": "cli"}, api["token"])
    assert second_status == 200
    assert second == {"ok": False, "id": approval, "status": "approved", "note": "уже решено"}
    row = _row(pg, approval)
    assert row["decided_at"] == decided_at
    assert row["decided_via"] == "max"

    third_status, third = _post(api, f"/approvals/{approval}",
                                {"decision": "deny", "via": "max"}, api["token"])
    assert third_status == 200
    assert third["ok"] is False and third["status"] == "approved"
    row = _row(pg, approval)
    assert row["decided_at"] == decided_at
    assert row["status"] == "approved"


# --- (г) неизвестный id -------------------------------------------------------

def test_unknown_approval_is_404(pg, api):
    status, body = _post(api, f"/approvals/{uuid.uuid4()}",
                         {"decision": "approve"}, api["token"])
    assert status == 404
    assert body == {"ok": False, "error": "согласование не найдено"}


def test_malformed_id_is_404(pg, api):
    status, body = _post(api, "/approvals/not-a-uuid", {"decision": "approve"}, api["token"])
    assert status == 404
    assert body == {"ok": False, "error": "согласование не найдено"}


# --- (д) без токена -----------------------------------------------------------

def test_missing_token_is_403(pg, api):
    approval = _request_approval(pg)
    status, body = _post(api, f"/approvals/{approval}", {"decision": "approve"})
    assert status == 403
    assert body == {"ok": False, "error": "нужен x-conn-token"}
    assert _row(pg, approval)["status"] == "pending"


def test_invalid_decision_is_400(pg, api):
    approval = _request_approval(pg)
    status, body = _post(api, f"/approvals/{approval}",
                         {"decision": "maybe", "via": "max"}, api["token"])
    assert status == 400
    assert body == {"ok": False, "error": "decision: approve|deny"}
    assert _row(pg, approval)["status"] == "pending"


# --- (е) истёкшее согласование ------------------------------------------------

def test_expired_approval_is_410(pg, api):
    approval = _request_approval(pg)
    with pg["connection"].cursor() as cur:
        cur.execute("update conn.approvals set expires_at = now() - interval '1 minute' "
                    "where id = %s", (approval,))
    status, body = _post(api, f"/approvals/{approval}",
                         {"decision": "approve", "via": "max"}, api["token"])
    assert status == 410
    assert body == {"ok": False, "error": "согласование истекло", "status": "expired"}
    assert _row(pg, approval)["status"] == "expired"
    # Повтор — тот же 410, а не «уже решено».
    again, again_body = _post(api, f"/approvals/{approval}",
                              {"decision": "approve", "via": "max"}, api["token"])
    assert again == 410 and again_body["status"] == "expired"


def test_invoke_after_approve_passes_gate_over_http(pg, api):
    """Живой сценарий: approve по HTTP, затем повторный `/invoke` с approval."""
    approval = _request_approval(pg)
    status, body = _post(api, f"/approvals/{approval}",
                         {"decision": "approve", "via": "max"}, api["token"])
    assert status == 200 and body["status"] == "approved"

    status, out = _post(api, "/invoke", {
        "connection": pg["connection_id"], "op": "echo", "params": {},
        "origin": "max", "approval": approval,
    }, api["token"])
    assert status == 200
    # Гейт согласования пройден: отказ теперь про исполнителя, а не про статус.
    assert out["ok"] is False
    assert "исполнитель" in out["error"]
    assert "не подтверждено" not in out["error"]


# --- (ж) после approve invoke выполняет операцию ------------------------------

def test_invoke_after_approve_executes(pg, api, monkeypatch):
    # Заявка привязана к параметрам: подтверждаем и повторяем один и тот же вызов.
    approval = _request_approval(pg, params={"x": "1"})
    status, body = _post(api, f"/approvals/{approval}",
                         {"decision": "approve", "via": "max"}, api["token"])
    assert status == 200 and body["status"] == "approved"
    decision = _row(pg, approval)

    seen: list[dict] = []

    def fake_executor(secrets, params):
        seen.append(params)
        return True, "echo ok", {"ran": True}

    monkeypatch.setitem(connctl.EXECUTORS, ("fake", "echo"), fake_executor)
    with pg["connection"].cursor() as cur:
        out = connctl.invoke_op(cur, pg["connection_id"], "echo", {"x": "1"}, "max", approval)

    assert out["ok"] is True, out
    assert out["text"] == "echo ok"
    assert seen == [{"x": "1"}]
    row = _row(pg, approval)
    assert row["result"]["ok"] is True
    # Решение не перезаписано исполнением: голос и время — те, что записал HTTP.
    assert row["decided_at"] == decision["decided_at"]
    assert row["decided_via"] == "max"
    with pg["connection"].cursor() as cur:
        cur.execute("select status from conn.calls where approval_id = %s order by id", (approval,))
        # Заявка (approval_required) закрывается исполнением, плюс строка самого вызова.
        assert [r[0] for r in cur.fetchall()] == ["ok", "ok"]
