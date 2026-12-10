#!/usr/bin/env python3
"""HTTP-API реестра подключений для панели DSH.

Слушает только 127.0.0.1:8010. Каждый запрос обязан нести заголовок
`x-conn-token` со значением из `~/.dsh/conn/api-token` (0600): порт локальный,
но соседний процесс без токена доступа не получит.

Шифрование и доступ к базе — из `connctl.py`, чтобы CLI и панель не разъезжались.

Методы панели (все под /api от плагина, который проксирует сюда):
  GET  /health, /providers, /connections, /operations
  POST /connections                      создать подключение
  POST /connections/<id>/secrets         сохранить набор секретов ОДНИМ запросом
  POST /connections/<id>/check           проверить одно
  POST /check-all                        проверить все
  POST /connections/<id>/scope|transport|edit
  POST /connections/<id>/touch           отметка использования потребителем
  DELETE /connections/<id>
  POST /providers                        создать свою интеграцию
  DELETE /providers/<code>               удалить свою интеграцию
  POST /approvals/<id>                    решить согласование: {"decision", "via"}
"""

from __future__ import annotations

import json
import os
import re
import uuid
from urllib.parse import parse_qs, urlsplit
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config  # noqa: E402
import connctl  # noqa: E402

HOST = "127.0.0.1"
MAX_BODY = 65536
CODE_RE = re.compile(r"^[a-z][a-z0-9-]{1,30}$")
FIELD_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,40}$")


def token() -> str:
    # Один источник с `init`: токен создаёт connctl, иначе панель и CLI расходятся.
    return connctl.write_api_token().read_text(encoding="utf-8").strip()


def providers(cur) -> list[dict]:
    cur.execute(
        "select code, title, category, transport, secret_fields, check_kind, notes, "
        "docs_url, support_url, support_note, "
        "is_custom, coalesce(check_url,''), coalesce(check_header,''), coalesce(ops_note,''), available, coalesce(capabilities, '{}'::jsonb) "
        "from conn.providers order by is_custom, category, code"
    )
    return [
        {"code": code, "title": title, "category": category, "transport": transport,
         "fields": fields or [], "check": check_kind, "notes": notes,
         "docsUrl": docs_url or "", "supportUrl": support_url or "", "supportNote": support_note or "",
         "custom": custom, "checkUrl": check_url, "checkHeader": check_header,
         "opsNote": ops_note, "available": available, "capabilities": caps}
        for code, title, category, transport, fields, check_kind, notes, docs_url, support_url, support_note, custom, check_url, check_header, ops_note, available, caps
        in cur.fetchall()
    ]


def operations(cur, provider: str = "") -> list[dict]:
    """Объявленные операции: сторона, параметры и лимит сервиса из документации.

    `implemented` и `tool` считаются здесь, а не в README/панели: иначе клиент
    повторяет правило «есть исполнитель» и расходится с сервером.
    """
    sql = ("select o.provider_code, o.op_id, o.title, o.side, o.params, o.service_limit, "
           "coalesce(o.docs_anchor,''), coalesce(to_char(o.checked_on,'YYYY-MM-DD'),''), "
           "coalesce(p.capabilities, '{}'::jsonb) "
           "from conn.operations o join conn.providers p on p.code = o.provider_code")
    args = ()
    if provider:
        sql += " where o.provider_code = %s"
        args = (provider,)
    sql += (" order by o.provider_code, case o.side when 'irreversible' then 0 "
            "when 'write' then 1 else 2 end, o.op_id")
    cur.execute(sql, args)
    return [
        {"provider": p, "id": op, "title": title, "side": side, "params": params or {},
         "limit": limit or {}, "docs": docs, "checked": checked,
         "implemented": (p, op) in connctl.EXECUTORS,
         "tool": connctl.tool_name(p, op, capabilities) if (p, op) in connctl.EXECUTORS else ""}
        for p, op, title, side, params, limit, docs, checked, capabilities in cur.fetchall()
    ]


def connections(cur) -> list[dict]:
    cur.execute(
        "select c.id::text, c.provider, p.title, c.label, c.scope_kind, c.transport, c.status, "
        "coalesce(c.last_check_note,''), coalesce(to_char(c.last_check_at,'YYYY-MM-DD HH24:MI'),''), "
        "coalesce(c.description,''), "
        "coalesce(to_char(c.last_used_at,'YYYY-MM-DD HH24:MI'),''), "
        "coalesce(array_agg(s.name) filter (where s.name is not null), '{}'), "
        "coalesce(json_object_agg(s.name, s.hint) filter (where s.name is not null), '{}'::json) "
        "from conn.connections c join conn.providers p on p.code = c.provider "
        "left join conn.secrets s on s.connection = c.id group by c.id, p.title order by c.provider, c.label"
    )
    return [
        {"id": row[0], "provider": row[1], "title": row[2], "label": row[3], "scope": row[4],
         "transport": row[5], "status": row[6], "note": row[7], "checked": row[8],
         "description": row[9], "used": row[10], "secrets": list(row[11]), "hints": dict(row[12] or {})}
        for row in cur.fetchall()
    ]


class Handler(BaseHTTPRequestHandler):
    server_version = "conn-api/1.2"

    def log_message(self, fmt, *args):  # тишина в журнале: пишем только ошибки
        pass

    # ------------------------------------------------------------------ helpers

    def send(self, code: int, payload):
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def body(self) -> dict:
        size = int(self.headers.get("content-length") or 0)
        if size > MAX_BODY:
            raise ValueError("body too large")
        if size == 0:
            return {}
        return json.loads(self.rfile.read(size) or b"{}")

    def allowed(self) -> bool:
        return self.headers.get("x-conn-token", "") == token()

    def route(self):
        path = self.path.split("?")[0].rstrip("/") or "/"
        return path.split("/")

    def check_one(self, cur, cid: str) -> tuple[bool, str]:
        current = connctl.resolve(cur, cid)
        ok, note, _ = connctl.run_check(cur, current)
        cur.execute(
            "update conn.connections set status=%s, last_check_at=now(), last_check_note=%s where id=%s",
            ("ok" if ok else "fail", note, cid),
        )
        cur.execute("insert into conn.checks (connection, ok, note) values (%s,%s,%s)", (cid, ok, note))
        return ok, note

    # -------------------------------------------------------------------- verbs

    def store_health(self) -> tuple[bool, str]:
        """Проверка склада для `/health`: `select 1` на настоящем соединении.

        Без неё `/health` врал бы: процесс жив, а база мертва. Возвращает
        причину для лога, но в тело ответа она не идёт (там может быть DSN).
        """
        try:
            conn = connctl.db()
        except (SystemExit, Exception) as exc:  # noqa: BLE001 — причина только для лога
            return False, str(exc)
        try:
            with conn.cursor() as cur:
                cur.execute("select 1")
                cur.fetchone()
        except Exception as exc:  # noqa: BLE001 — сеть/база, а не баг кода
            return False, str(exc)
        finally:
            conn.close()
        return True, ""

    def do_GET(self):
        if not self.allowed():
            return self.send(403, {"error": "нет токена"})
        parts = self.route()
        qs = parse_qs(urlsplit(self.path).query)
        if parts[:2] == ["", "health"]:
            ok, reason = self.store_health()
            if not ok:
                print(f"conn-api: health store down: {reason}", file=sys.stderr, flush=True)
                return self.send(503, {"ok": False, "store": "down"})
            return self.send(200, {"ok": True, "store": "ok"})
        conn = connctl.db()
        try:
            with conn.cursor() as cur:
                if parts[:2] == ["", "operations"]:
                    return self.send(200, {"operations": operations(cur, qs.get("provider", [""])[0])})
                if parts[:2] == ["", "providers"]:
                    return self.send(200, {"providers": providers(cur)})
                if parts[:2] == ["", "connections"]:
                    return self.send(200, {"connections": connections(cur)})
                return self.send(404, {"error": "нет такого метода"})
        finally:
            conn.close()

    def decide(self, cur, raw_id: str, data) -> None:
        """`POST /approvals/<id>` — решение по согласованию из доверенного клиента.

        Раньше согласование можно было решить только через `connctl.py approve`
        (прямой доступ к БД), поэтому кнопка «Подтвердить» в мессенджере не могла
        сработать: повторный `/invoke` с `approval` упирался в `pending`.
        """
        body = data if isinstance(data, dict) else {}
        decision = str(body.get("decision", "")).strip().lower()
        if decision not in connctl.APPROVAL_DECISIONS:
            return self.send(400, {"ok": False, "error": "decision: approve|deny"})
        via = str(body.get("via") or "api").strip() or "api"
        try:
            approval = str(uuid.UUID(raw_id))
        except ValueError:
            return self.send(404, {"ok": False, "error": "согласование не найдено"})
        outcome = connctl.decide_approval(cur, approval, decision, via)
        if not outcome["found"]:
            return self.send(404, {"ok": False, "error": "согласование не найдено"})
        if outcome["status"] == "expired":
            return self.send(410, {"ok": False, "error": "согласование истекло",
                                   "status": "expired"})
        if not outcome["changed"]:
            return self.send(200, {"ok": False, "id": approval, "status": outcome["status"],
                                   "note": "уже решено"})
        return self.send(200, {"ok": True, "id": approval, "status": outcome["status"],
                               "decided_via": via})

    def do_POST(self):
        parts = self.route()
        if not self.allowed():
            # У нового маршрута свой контракт тела (ok:false); остальные ответы
            # прежние — их уже разбирают панель и verify.sh.
            if parts[:2] == ["", "approvals"]:
                return self.send(403, {"ok": False, "error": "нужен x-conn-token"})
            return self.send(403, {"error": "нет токена"})
        conn = connctl.db()
        try:
            with conn.cursor() as cur:
                data = self.body()

                if len(parts) == 3 and parts[:2] == ["", "approvals"]:
                    return self.decide(cur, parts[2], data)

                if parts[:2] == ["", "invoke"]:
                    body = data if isinstance(data, dict) else {}
                    connection = str(body.get("connection", "")).strip()
                    op = str(body.get("op", "")).strip()
                    if not (connection and op):
                        return self.send(400, {"error": "нужны connection и op"})
                    params = body.get("params") or {}
                    if not isinstance(params, dict):
                        return self.send(400, {"error": "params должен быть объектом"})
                    result = connctl.invoke_op(cur, connection, op, params,
                                              str(body.get("origin") or "max"), body.get("approval"))
                    return self.send(200, result)

                if parts[:2] == ["", "check-all"]:
                    cur.execute("select id::text from conn.connections order by created_at")
                    results = []
                    for (cid,) in cur.fetchall():
                        ok, note = self.check_one(cur, cid)
                        results.append({"id": cid, "ok": ok, "note": note})
                    conn.commit()
                    return self.send(200, {"results": results, "ok": sum(1 for r in results if r["ok"])})

                if parts[:3] == ["", "providers"] or parts[:2] == ["", "providers"]:
                    code = str(data.get("code", "")).strip().lower()
                    title = str(data.get("title", "")).strip()
                    fields = [str(f).strip().upper() for f in data.get("fields") or [] if str(f).strip()]
                    if not CODE_RE.match(code):
                        return self.send(400, {"error": "код: латиница, цифры и дефис, 2–31 символ"})
                    if not title:
                        return self.send(400, {"error": "нужно название"})
                    if not fields or any(not FIELD_RE.match(f) for f in fields):
                        return self.send(400, {"error": "поля: A-Z, цифры и подчёркивание"})
                    check_url = str(data.get("checkUrl", "")).strip()
                    if check_url and not check_url.startswith("https://"):
                        return self.send(400, {"error": "адрес проверки должен начинаться с https://"})
                    cur.execute("select 1 from conn.providers where code = %s", (code,))
                    if cur.fetchone():
                        return self.send(409, {"error": "такой код уже есть"})
                    cur.execute(
                        "insert into conn.providers (code, title, category, transport, secret_fields, "
                        "check_kind, check_url, check_header, is_custom, notes) "
                        "values (%s,%s,'custom',%s,%s,%s,%s,%s,true,%s)",
                        (code, title, data.get("transport") or "direct", fields,
                         "http" if check_url else "none", check_url or None,
                         data.get("checkHeader") or None, str(data.get("notes") or "")),
                    )
                    connctl.audit(cur, "provider.add", None, {"code": code, "via": "panel"})
                    return self.send(200, {"ok": True, "code": code})

                if parts[:2] == ["", "connections"] and len(parts) == 2:
                    provider = str(data.get("provider", ""))
                    label = str(data.get("label", "")).strip()
                    if not label:
                        return self.send(400, {"error": "нужна метка подключения"})
                    cur.execute("select transport from conn.providers where code = %s", (provider,))
                    row = cur.fetchone()
                    if not row:
                        return self.send(400, {"error": f"неизвестный провайдер: {provider}"})
                    transport = data.get("transport") or row[0]
                    scope = "personal" if data.get("scope") == "personal" else "common"
                    cur.execute(
                        "insert into conn.connections (provider, label, description, scope_kind, transport) "
                        "values (%s,%s,%s,%s,%s) returning id::text",
                        (provider, label, str(data.get("description") or ""), scope, transport),
                    )
                    new_id = cur.fetchone()[0]
                    connctl.audit(cur, "connection.add", new_id, {"provider": provider, "label": label, "via": "panel"})
                    return self.send(200, {"id": new_id})

                if len(parts) == 4 and parts[:2] == ["", "connections"]:
                    cid, action = parts[2], parts[3]

                    if action == "secrets":
                        values = data.get("values") or {}
                        if not isinstance(values, dict) or not values:
                            return self.send(400, {"error": "нужен набор значений"})
                        saved = []
                        for name, value in values.items():
                            name = str(name).strip().upper()
                            value = str(value)
                            if not FIELD_RE.match(name) or not value:
                                continue
                            cur.execute(
                                "insert into conn.secrets (connection, name, cipher, hint) values (%s,%s,%s,%s) "
                                "on conflict (connection, name) do update set cipher = excluded.cipher, "
                                "hint = excluded.hint, rotated_at = now()",
                                (cid, name, connctl.encrypt(value), connctl.hint_of(value)),
                            )
                            saved.append(name)
                        if not saved:
                            return self.send(400, {"error": "ни одного поля не сохранено"})
                        connctl.audit(cur, "secrets.set", cid, {"names": saved, "via": "panel"})
                        return self.send(200, {"ok": True, "saved": saved})

                    if action == "secret":  # совместимость с первой версией панели
                        name = str(data.get("name", "")).upper()
                        value = str(data.get("value", ""))
                        if not name or not value:
                            return self.send(400, {"error": "нужны имя и значение секрета"})
                        cur.execute(
                            "insert into conn.secrets (connection, name, cipher, hint) values (%s,%s,%s,%s) "
                            "on conflict (connection, name) do update set cipher = excluded.cipher, "
                            "hint = excluded.hint, rotated_at = now()",
                            (cid, name, connctl.encrypt(value), connctl.hint_of(value)),
                        )
                        connctl.audit(cur, "secret.set", cid, {"name": name, "via": "panel"})
                        return self.send(200, {"ok": True, "hint": connctl.hint_of(value)})

                    if action == "check":
                        ok, note = self.check_one(cur, cid)
                        connctl.audit(cur, "check", cid, {"ok": ok, "note": note, "via": "panel"})
                        return self.send(200, {"ok": ok, "note": note})

                    if action == "scope":
                        kind = "personal" if data.get("kind") == "personal" else "common"
                        cur.execute("update conn.connections set scope_kind=%s, updated_at=now() where id=%s", (kind, cid))
                        connctl.audit(cur, "connection.scope", cid, {"kind": kind, "via": "panel"})
                        return self.send(200, {"ok": True})

                    if action == "transport":
                        kind = "vps" if data.get("kind") == "vps" else "direct"
                        cur.execute("update conn.connections set transport=%s, updated_at=now() where id=%s", (kind, cid))
                        connctl.audit(cur, "connection.transport", cid, {"transport": kind, "via": "panel"})
                        return self.send(200, {"ok": True})

                    if action == "edit":
                        label = str(data.get("label", "")).strip()
                        if not label:
                            return self.send(400, {"error": "нужна метка"})
                        cur.execute(
                            "update conn.connections set label=%s, description=%s, updated_at=now() where id=%s",
                            (label, str(data.get("description") or ""), cid),
                        )
                        connctl.audit(cur, "connection.edit", cid, {"label": label, "via": "panel"})
                        return self.send(200, {"ok": True})

                    if action == "touch":
                        cur.execute("update conn.connections set last_used_at=now() where id=%s", (cid,))
                        return self.send(200, {"ok": True})

                return self.send(404, {"error": "нет такого метода"})
        except ValueError as exc:
            return self.send(400, {"error": str(exc)})
        except Exception as exc:  # noqa: BLE001 — панель должна увидеть причину, а не пустоту
            return self.send(500, {"error": f"{type(exc).__name__}: {exc}"})
        finally:
            conn.close()

    def do_DELETE(self):
        if not self.allowed():
            return self.send(403, {"error": "нет токена"})
        parts = self.route()
        conn = connctl.db()
        try:
            with conn.cursor() as cur:
                if len(parts) == 3 and parts[:2] == ["", "connections"]:
                    cur.execute("select provider, label from conn.connections where id = %s", (parts[2],))
                    row = cur.fetchone()
                    cur.execute("delete from conn.connections where id = %s", (parts[2],))
                    connctl.audit(cur, "connection.remove", None, {"id": parts[2], "was": row, "via": "panel"})
                    return self.send(200, {"ok": True})
                if len(parts) == 3 and parts[:2] == ["", "providers"]:
                    code = parts[2]
                    cur.execute("select is_custom from conn.providers where code = %s", (code,))
                    row = cur.fetchone()
                    if not row:
                        return self.send(404, {"error": "нет такого провайдера"})
                    if not row[0]:
                        return self.send(400, {"error": "встроенный провайдер удалить нельзя"})
                    cur.execute("select count(*) from conn.connections where provider = %s", (code,))
                    if cur.fetchone()[0]:
                        return self.send(400, {"error": "сначала удалите подключения этого провайдера"})
                    cur.execute("delete from conn.providers where code = %s", (code,))
                    connctl.audit(cur, "provider.remove", None, {"code": code, "via": "panel"})
                    return self.send(200, {"ok": True})
                return self.send(404, {"error": "нет такого метода"})
        finally:
            conn.close()


def main() -> int:
    token()  # создаём при первом старте
    port = config.api_port()
    server = ThreadingHTTPServer((HOST, port), Handler)
    print(f"conn-api: http://{HOST}:{port}", flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
