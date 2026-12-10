"""R9T5: MCP-эндпоинт живым процессом на временном складе.

Доказывает: без `x-conn-token` — 401, с токеном — 200; `tools/list` отдаёт
канон без дублей; `tools/call` валидирует параметры до исполнителя; alias
`connections.list` работает; скрытый инструмент — `-32601`; необратимая
операция проходит цикл `approval_required` → approve → исполнение → отказ на
повторе; `origin` из заголовка доходит до журнала.
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

psycopg2 = pytest.importorskip("psycopg2")

import connctl  # noqa: E402
import conn_api  # noqa: E402
import mcp_server  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "server" / "mcp_server.py"


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture(scope="module")
def seeded(pg_cluster):
    conn = psycopg2.connect(pg_cluster["dsn"])
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("insert into conn.users (id, title, kind) values ('owner','owner','owner')")
        cur.execute(
            "insert into conn.providers (code, title, category, transport, check_kind, secret_fields) "
            "values ('max-bots','MAX-боты','messenger','direct','none','{}')")
        ops = [
            ("send_message", "write", {"type": "object", "required": ["text"],
                                       "properties": {"text": {"type": "string"}}}),
            ("edit_message", "write", {"type": "object", "required": ["message_id", "text"],
                                       "properties": {"message_id": {"type": "string"},
                                                      "text": {"type": "string"}}}),
            ("delete_message", "irreversible", {"type": "object", "required": ["message_id"],
                                                "properties": {"message_id": {"type": "string"}}}),
            ("get_me", "read", {"type": "object", "properties": {}}),
            # Объявлена, но исполнителя нет: не публикуется как инструмент.
            ("get_message", "read", {"type": "object", "required": ["message_id"],
                                     "properties": {"message_id": {"type": "string"}}}),
        ]
        for op_id, side, schema in ops:
            cur.execute(
                "insert into conn.operations (provider_code, op_id, title, side, params, service_limit) "
                "values ('max-bots',%s,%s,%s,%s,'{}'::jsonb)",
                (op_id, op_id, side, json.dumps(schema)))
        cur.execute("insert into conn.connections (provider, label, scope_kind, owner_user) "
                    "values ('max-bots','test','common','owner')")
    yield pg_cluster["dsn"]
    conn.close()


@pytest.fixture(scope="module")
def mcp(seeded, tmp_path_factory):
    home = tmp_path_factory.mktemp("conn-mcp") / "conn"
    home.mkdir(parents=True)
    token = "test-token-r9t5"
    (home / "api-token").write_text(token, encoding="utf-8")
    os.chmod(home / "api-token", 0o600)
    port = free_port()
    env = {key: value for key, value in os.environ.items() if not key.startswith("CONN_")}
    env.update({"HOME": str(home.parent), "CONN_HOME": str(home),
                "CONN_DSN": seeded, "CONN_MCP_PORT": str(port)})
    process = subprocess.Popen([sys.executable, str(SERVER)], cwd=ROOT, env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    try:
        for _ in range(150):
            if process.poll() is not None:
                raise AssertionError(f"mcp_server завершился: {process.stderr.read() if process.stderr else ''}")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                    break
            except OSError:
                time.sleep(0.1)
        else:
            raise AssertionError("mcp_server не поднялся за 15 с")
        yield {"port": port, "token": token, "dsn": seeded}
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()


@pytest.fixture(scope="module")
def mcp_open(seeded, tmp_path_factory):
    """Тот же склад, но HIDE пуст: `send_message` виден для проверки схемы.

    `CONN_MCP_LEGACY=list` выставлен намеренно: старые имена не должны попасть
    в `tools/list` даже при этом флаге.
    """
    home = tmp_path_factory.mktemp("conn-mcp-open") / "conn"
    home.mkdir(parents=True)
    token = "test-token-r9t5-open"
    (home / "api-token").write_text(token, encoding="utf-8")
    os.chmod(home / "api-token", 0o600)
    port = free_port()
    env = {key: value for key, value in os.environ.items() if not key.startswith("CONN_")}
    env.update({"HOME": str(home.parent), "CONN_HOME": str(home),
                "CONN_DSN": seeded, "CONN_MCP_PORT": str(port),
                "CONN_MCP_HIDE": "", "CONN_MCP_EXPOSE": "all", "CONN_MCP_LEGACY": "list"})
    process = subprocess.Popen([sys.executable, str(SERVER)], cwd=ROOT, env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    try:
        for _ in range(150):
            if process.poll() is not None:
                raise AssertionError(f"mcp_open завершился: {process.stderr.read() if process.stderr else ''}")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                    break
            except OSError:
                time.sleep(0.1)
        else:
            raise AssertionError("mcp_open не поднялся за 15 с")
        yield {"port": port, "token": token, "dsn": seeded}
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()


def rpc(server, method: str, params: dict | None = None,
        token: str | None = None, origin: str | None = None) -> tuple[int, dict]:
    headers = {"Content-Type": "application/json"}
    if token is not None:
        headers["x-conn-token"] = token
    if origin is not None:
        headers["x-conn-origin"] = origin
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    request = urllib.request.Request(f"http://127.0.0.1:{server['port']}/mcp",
                                     data=json.dumps(body).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def tools(server) -> list[dict]:
    status, body = rpc(server, "tools/list", token=server["token"])
    assert status == 200, body
    return body["result"]["tools"]


def call(server, name: str, arguments: dict | None = None, origin: str = "tool") -> dict:
    status, body = rpc(server, "tools/call", {"name": name, "arguments": arguments or {}},
                       token=server["token"], origin=origin)
    assert status == 200, body
    return body.get("result") or body


def test_mcp_requires_token(mcp):
    status, body = rpc(mcp, "tools/list")
    assert status == 401
    assert body["error"] == "нужен x-conn-token"
    status, _ = rpc(mcp, "tools/list", token="wrong")
    assert status == 401
    status, body = rpc(mcp, "tools/list", token=mcp["token"])
    assert status == 200, body


def test_tools_list_is_canonical_and_without_duplicates(mcp):
    listed = tools(mcp)
    names = [tool["name"] for tool in listed]
    assert len(names) == 8, names
    assert len(names) == len(set(names))
    assert all(name == name.lower() and "." not in name for name in names)
    assert "connections_list" in names
    assert "conn_max_bots_edit_message" in names
    assert "conn_max_bots_delete_message" in names
    assert "conn_max_bots_send_message" not in names, "скрыт CONN_MCP_HIDE"
    assert "max.edit_message" not in names
    assert all(tool["inputSchema"]["type"] == "object" for tool in listed)


def test_tools_list_has_no_hashed_or_dotted_names(mcp, mcp_open):
    """Даже `CONN_MCP_LEGACY=list` не добавляет старые имена в список."""
    for server in (mcp, mcp_open):
        names = [tool["name"] for tool in tools(server)]
        assert not any(re.search(r"_[0-9a-f]{12}$", name) for name in names), names
        assert not any("." in name for name in names), names
        assert not any(name.startswith("max_") for name in names), names


def test_edit_message_accepts_attachments_string_and_array(mcp):
    # Живой дефект: плагин шлёт attachments="[]" (снять инлайн-клавиатуру),
    # сгенерированная схема обязана пропустить и строку, и массив.
    for attachments in ("[]", [], [{"type": "inline_keyboard", "payload": {"buttons": []}}]):
        result = call(mcp, "conn_max_bots_edit_message",
                      {"message_id": "mid.1", "text": "x", "attachments": attachments})
        envelope = result["structuredContent"]
        assert envelope["provider"] == "max-bots"
        assert envelope["op"] == "edit_message"
        assert envelope.get("status") != "invalid_params", envelope


def test_send_message_plugin_params_reach_executor(mcp_open):
    for attachments in ("[]", []):
        result = call(mcp_open, "conn_max_bots_send_message", {
            "chat_id": "1", "text": "x", "reply_to": "mid.1",
            "notify": True, "attachments": attachments})
        envelope = result["structuredContent"]
        assert envelope["provider"] == "max-bots"
        assert envelope["op"] == "send_message"
        assert envelope.get("status") != "invalid_params", envelope


def test_connections_list_call_works_through_mcp(mcp):
    result = call(mcp, "connections_list")
    assert result.get("isError") in (None, False)
    rows = json.loads(result["content"][0]["text"])
    assert isinstance(rows, list) and rows and rows[0]["provider"] == "max-bots"


def test_legacy_management_alias_still_callable(mcp):
    result = call(mcp, "connections.list")
    assert result.get("isError") in (None, False)
    assert json.loads(result["content"][0]["text"])[0]["provider"] == "max-bots"


def test_legacy_operation_alias_reaches_the_same_operation(mcp):
    # `max.edit_message` нет в tools/list, но tools/call его принимает.
    result = call(mcp, "max.edit_message", {"message_id": "mid.1", "text": "x"})
    assert result["structuredContent"]["provider"] == "max-bots"
    assert result["structuredContent"]["op"] == "edit_message"
    assert result["structuredContent"]["side"] == "write"


def test_extra_parameter_is_invalid_params_before_executor(mcp):
    result = call(mcp, "conn_max_bots_edit_message", {"bogus": 1})
    assert result["isError"] is True
    assert result["structuredContent"]["status"] == "invalid_params"
    assert result["structuredContent"]["error"] == 'unknown parameter "bogus"'
    allowed = result["structuredContent"]["allowed"]
    assert "text" in allowed and "attachments" in allowed and "format" in allowed


def test_missing_required_is_invalid_params_not_keyerror(mcp):
    result = call(mcp, "conn_max_bots_edit_message", {"message_id": "mid.1"})
    assert result["isError"] is True
    assert result["structuredContent"]["status"] == "invalid_params"
    assert result["structuredContent"]["error"] == 'missing required parameter "text"'
    assert "KeyError" not in result["content"][0]["text"]


def test_hidden_tool_is_minus_32601(mcp):
    status, body = rpc(mcp, "tools/call", {"name": "conn_max_bots_send_message", "arguments": {"text": "x"}},
                       token=mcp["token"])
    assert status == 200
    assert body["error"]["code"] == -32601


def test_unknown_tool_is_minus_32602(mcp):
    status, body = rpc(mcp, "tools/call", {"name": "conn_nope_nope", "arguments": {}},
                       token=mcp["token"])
    assert status == 200
    assert body["error"]["code"] == -32602


def test_approval_cycle_and_origin(mcp):
    result = call(mcp, "conn_max_bots_delete_message", {"message_id": "mid.000"}, origin="tool")
    assert result["isError"] is True
    envelope = result["structuredContent"]
    assert envelope["status"] == "approval_required"
    approval = envelope["approval"]

    conn = psycopg2.connect(mcp["dsn"])
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute("select status, origin from conn.calls where approval_id = %s", (approval,))
            assert cur.fetchall() == [("approval_required", "tool")]
            outcome = connctl.decide_approval(cur, approval, "approve", "cli")
        assert outcome["status"] == "approved"

        # Исполнитель MAX без BOT_TOKEN падает; это ошибка операции, но заявка
        # уже израсходована — повтор обязан быть отклонён.
        again = call(mcp, "conn_max_bots_delete_message",
                     {"message_id": "mid.000", "approval": approval}, origin="tool")
        assert again["isError"] is True
        assert again["structuredContent"]["status"] == "error"
        assert again["structuredContent"]["code"] in ("service", "exception")

        repeat = call(mcp, "conn_max_bots_delete_message",
                      {"message_id": "mid.000", "approval": approval}, origin="tool")
        assert repeat["structuredContent"]["status"] == "approval_invalid"
        assert "уже использовано" in repeat["structuredContent"]["error"]

        with conn.cursor() as cur:
            cur.execute("select origin from conn.calls where approval_id = %s", (approval,))
            assert {row[0] for row in cur.fetchall()} == {"tool"}
    finally:
        conn.close()


def test_catalog_counts_on_temp_registry(seeded, monkeypatch):
    monkeypatch.setenv("CONN_DSN", seeded)
    specs, diagnostics = mcp_server.load_catalog()
    assert diagnostics == ""
    hidden = mcp_server.default_hide()
    default = mcp_server.Catalog(specs=specs, expose=["default"], hidden=hidden)
    safe = mcp_server.Catalog(specs=specs, expose=["safe"], hidden=hidden)
    everything = mcp_server.Catalog(specs=specs, expose=["all"], hidden=hidden)
    assert len(default.tools) == 8
    assert len(safe.tools) == 7
    assert len(everything.tools) == 8
    assert "conn_max_bots_delete_message" not in [t["name"] for t in safe.tools]
    # Объявленная операция без исполнителя не попала в каталог.
    assert "conn_max_bots_get_message" not in [t["name"] for t in everything.tools]


def test_operations_endpoint_marks_implemented(seeded):
    conn = psycopg2.connect(seeded)
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            rows = {row["id"]: row for row in conn_api.operations(cur, "max-bots")}
    finally:
        conn.close()
    assert rows["edit_message"]["implemented"] is True
    assert rows["edit_message"]["tool"] == "conn_max_bots_edit_message"
    assert rows["get_message"]["implemented"] is False
    assert rows["get_message"]["tool"] == ""
