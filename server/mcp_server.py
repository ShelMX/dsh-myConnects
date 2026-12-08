#!/usr/bin/env python3
"""MCP-слой коннектора: «тупые» методы поверх операций connctl.

Никакой логики продукта здесь нет: один инструмент = одна операция коннектора.
Транспорт — JSON-RPC 2.0 по HTTP (POST /mcp), как его понимает DSH.
"""
from __future__ import annotations

import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import connctl  # noqa: E402

PORT = int(os.environ.get("CONN_MCP_PORT", "8090"))
PROTOCOL = "2025-06-18"

HIDE = {x.strip() for x in __import__("os").environ.get("CONN_MCP_HIDE", "max.send_message,max.send_media,max.get_updates").split(",") if x.strip()}
VISIBLE_TOOLS = []
TOOLS = [
    {
        "name": "connections.list",
        "description": "Список подключений: id, провайдер, метка, доступ, транспорт, состояние проверки.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "connections.get",
        "description": "Одно подключение целиком: поля, имена ключей, правила проверки, последняя проверка.",
        "inputSchema": {
            "type": "object",
            "properties": {"connection": {"type": "string"}},
            "required": ["connection"],
        },
    },
    {
        "name": "connections.save",
        "description": "Создать или обновить подключение и сохранить значения полей.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "connection": {"type": "string"},
                "provider": {"type": "string"},
                "label": {"type": "string"},
                "access": {"type": "string"},
                "transport": {"type": "string"},
                "values": {"type": "object"},
            },
            "required": ["connection"],
        },
    },
    {
        "name": "connections.check",
        "description": "Проверить подключение живым запросом провайдера.",
        "inputSchema": {
            "type": "object",
            "properties": {"connection": {"type": "string"}},
            "required": ["connection"],
        },
    },
    {
        "name": "connections.delete",
        "description": "Удалить подключение и его значения.",
        "inputSchema": {
            "type": "object",
            "properties": {"connection": {"type": "string"}},
            "required": ["connection"],
        },
    },
    {
        "name": "max.send_message",
        "description": "Отправить сообщение в чат MAX.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "connection": {"type": "string"},
                "chat_id": {"type": "string"},
                "text": {"type": "string"},
                "format": {"type": "string"},
                "attachments": {"type": "string"},
                "reply_to": {"type": "string"},
            },
            "required": ["connection", "chat_id", "text"],
        },
    },
    {
        "name": "max.edit_message",
        "description": "Переписать текст своего сообщения в MAX.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "connection": {"type": "string"},
                "message_id": {"type": "string"},
                "text": {"type": "string"},
                "format": {"type": "string"},
                "attachments": {"type": "string"},
            },
            "required": ["connection", "message_id", "text"],
        },
    },
    {
        "name": "max.send_media",
        "description": "Отправить файлы или картинки одним сообщением (paths — JSON-список, type=auto).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "connection": {"type": "string"},
                "chat_id": {"type": "string"},
                "paths": {"type": "string"},
                "type": {"type": "string"},
                "caption": {"type": "string"},
            },
            "required": ["connection", "chat_id", "paths"],
        },
    },
    {
        "name": "max.delete_message",
        "description": "Удалить сообщение в MAX (своё или человека, если боту разрешено).",
        "inputSchema": {
            "type": "object",
            "properties": {"connection": {"type": "string"}, "chat_id": {"type": "string"}, "message_id": {"type": "string"}},
            "required": ["connection", "message_id"],
        },
    },
    {
        "name": "max.get_updates",
        "description": "Забрать новые события MAX: сообщения, нажатия кнопок.",
        "inputSchema": {
            "type": "object",
            "properties": {"connection": {"type": "string"}, "marker": {"type": "string"}, "timeout": {"type": "string"}},
            "required": ["connection"],
        },
    },
]

EXECUTOR = {
    "max.send_message": "send_message",
    "max.edit_message": "edit_message",
    "max.send_media": "send_media",
    "max.get_updates": "get_updates",
    "max.delete_message": "delete_message",
}


def call_tool(name: str, args: dict) -> dict:
    connection = str(args.get("connection") or "")
    db = connctl.db()
    try:
        with db.cursor() as cur:
            if name == "connections.list":
                cur.execute("""select id::text, provider, label, scope_kind, transport, status,
                                      last_check_note, last_used_at
                                 from conn.connections order by created_at""")
                rows = [
                    {"id": r[0], "provider": r[1], "label": r[2], "scope": r[3], "transport": r[4],
                     "status": r[5], "note": r[6], "last_used_at": r[7]}
                    for r in cur.fetchall()
                ]
                return {"content": [{"type": "text", "text": json.dumps(rows, ensure_ascii=False, indent=2, default=str)}]}
            if name == "connections.check":
                current = connctl.resolve(cur, connection)
                ok, note, _ = connctl.run_check(cur, current)
                cur.execute("update conn.connections set status=%s, last_check_at=now(), last_check_note=%s where id=%s",
                            ("ok" if ok else "fail", note, current["id"]))
                cur.execute("insert into conn.checks (connection, ok, note) values (%s,%s,%s)", (current["id"], ok, note))
                db.commit()
                return {"content": [{"type": "text", "text": f"{'связь есть' if ok else 'нет связи'}: {note}"}],
                        "isError": not ok}
            op = EXECUTOR.get(name) or (name.split(".", 1)[1] if "." in name else name)
            params = {k: v for k, v in args.items() if k != "connection"}
            result = connctl.invoke_op(cur, connection, op, params, "mcp", None)
            db.commit()
            return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False, default=str)}],
                    "isError": not result.get("ok", False)}
    finally:
        db.close()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args):
        pass

    def _send(self, code: int, payload: dict):
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if urlsplit(self.path).path.rstrip("/") not in ("/mcp", ""):
            return self._send(404, {"error": "not found"})
        length = int(self.headers.get("Content-Length") or 0)
        try:
            request = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            return self._send(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}})
        rid = request.get("id")
        method = request.get("method")
        params = request.get("params") or {}
        if method == "initialize":
            return self._send(200, {"jsonrpc": "2.0", "id": rid, "result": {
                "protocolVersion": PROTOCOL,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "dsh-connectors", "version": "0.1.0"},
            }})
        if method in ("notifications/initialized", "initialized"):
            return self._send(202, {})
        if method == "tools/list":
            return self._send(200, {"jsonrpc": "2.0", "id": rid, "result": {"tools": [t for t in TOOLS if t["name"] not in HIDE]}})
        if method == "tools/call":
            name = str(params.get("name"))
            args = params.get("arguments") or {}
            if name in HIDE:
                return self._send(200, {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"операция {name} скрыта для MCP (CONN_MCP_HIDE)"}})
            if name not in {tool["name"] for tool in TOOLS}:
                return self._send(200, {"jsonrpc": "2.0", "id": rid,
                                        "error": {"code": -32602, "message": f"unknown tool {name}"}})
            try:
                result = call_tool(name, args)
            except BaseException as error:  # noqa: BLE001 — ошибку отдаём клиенту текстом
                result = {"content": [{"type": "text", "text": f"ошибка: {error}"}], "isError": True}
            return self._send(200, {"jsonrpc": "2.0", "id": rid, "result": result})
        return self._send(200, {"jsonrpc": "2.0", "id": rid,
                                "error": {"code": -32601, "message": f"unknown method {method}"}})

    def do_GET(self):
        if urlsplit(self.path).path.rstrip("/") == "/health":
            return self._send(200, {"ok": True, "tools": len(TOOLS)})
        return self._send(404, {"error": "not found"})


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
