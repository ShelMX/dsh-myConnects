#!/usr/bin/env python3
"""MCP-слой коннектора: операция коннектора — инструмент агента.

Никакой логики продукта здесь нет: один инструмент = одна исполняемая операция
или управление реестром. Каталог строится из `conn.operations`, `conn.providers`
и `connctl.EXECUTORS`; имена, схемы и описания — чистые функции от этих данных,
поэтому новая интеграция не требует правки этого файла.

Транспорт — JSON-RPC 2.0 по HTTP (`POST /mcp`), как его понимает DSH. Порт
`127.0.0.1:8090`; каждый запрос обязан нести `x-conn-token` из
`$CONN_HOME/api-token` — тот же токен, что у `/invoke`.
"""
from __future__ import annotations

import copy
import hmac
import json
import os
import re
import sys
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import connctl  # noqa: E402

PORT = int(os.environ.get("CONN_MCP_PORT", "8090"))
PROTOCOL = "2025-06-18"
TEXT_LIMIT = 16 * 1024  # 16 КиБ на text/data в конверте
MAX_RAW_NAME = 40  # mcp__connectors__ (17) + 40 = 57 < 64 у DSH
DEFAULT_HIDE = "max.send_message,max.send_media,max.get_updates"
ORIGINS = {"tool", "mcp", "max", "cli", "chat", "telegram"}

# Старые сырые имена: alias для `tools/call` на переходный период. В `tools/list`
# попадают только при `CONN_MCP_LEGACY=list|all`.
MANAGEMENT_ALIASES = {
    "connections.list": "connections_list",
    "connections.get": "connections_get",
    "connections.save": "connections_save",
    "connections.check": "connections_check",
    "connections.delete": "connections_delete",
}
LEGACY_OPERATIONS = {
    "max.send_message": ("max-bots", "send_message"),
    "max.edit_message": ("max-bots", "edit_message"),
    "max.send_media": ("max-bots", "send_media"),
    "max.delete_message": ("max-bots", "delete_message"),
    "max.get_updates": ("max-bots", "get_updates"),
}
LEGACY_OPERATION_NAMES = {value: key for key, value in LEGACY_OPERATIONS.items()}


def log(message: str) -> None:
    """Диагностика сервера — в stderr (systemd/launchd отведут его в лог)."""
    print(f"conn-mcp: {message}", file=sys.stderr, flush=True)


@dataclass(frozen=True)
class ToolSpec:
    """Каталог: инструмент плюс данные, по которым он построен."""

    name: str
    kind: str  # management | operation
    provider: str = ""
    op: str = ""
    side: str = ""
    tool: dict = field(default_factory=dict)
    legacy_names: tuple[str, ...] = ()
    strict: bool = True


def env_list(name: str, default: str = "") -> list[str]:
    return [item.strip().lower() for item in os.environ.get(name, default).split(",") if item.strip()]


def default_hide() -> set[str]:
    """Правило продукта: доставкой в MAX занимается бот, а не агент."""
    return set(env_list("CONN_MCP_HIDE", DEFAULT_HIDE))


# ------------------------------------------------------------------ нейминг

def slug(value: str) -> str:
    """`op_id` → `[a-z0-9_]`, повторные `_` сжаты, крайние срезаны."""
    return re.sub(r"[^a-z0-9]+", "_", str(value).lower()).strip("_")


def provider_prefix(code: str, capabilities: dict | None) -> str:
    return connctl.provider_prefix(code, capabilities)


def operation_name(code: str, op_id: str, capabilities: dict | None) -> str:
    return connctl.tool_name(code, op_id, capabilities)


# ------------------------------------------------------- управление реестром

def _management_defs() -> list[dict]:
    """Пять инструментов управления: контракт `v0.11.1`, только имя без точки."""
    return [
        {
            "name": "connections_list",
            "description": "Список подключений: id, провайдер, метка, доступ, транспорт, состояние проверки.",
            "inputSchema": {"type": "object", "properties": {}},
        },
        {
            "name": "connections_get",
            "description": "Одно подключение целиком: поля, имена ключей, правила проверки, последняя проверка.",
            "inputSchema": {
                "type": "object",
                "properties": {"connection": {"type": "string"}},
                "required": ["connection"],
            },
        },
        {
            "name": "connections_save",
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
            "name": "connections_check",
            "description": "Проверить подключение живым запросом провайдера.",
            "inputSchema": {
                "type": "object",
                "properties": {"connection": {"type": "string"}},
                "required": ["connection"],
            },
        },
        {
            "name": "connections_delete",
            "description": "Удалить подключение и его значения.",
            "inputSchema": {
                "type": "object",
                "properties": {"connection": {"type": "string"}},
                "required": ["connection"],
            },
        },
    ]


def management_specs() -> list[ToolSpec]:
    return [
        ToolSpec(
            name=tool["name"],
            kind="management",
            tool=tool,
            legacy_names=tuple(old for old, new in MANAGEMENT_ALIASES.items() if new == tool["name"]),
            strict=False,
        )
        for tool in _management_defs()
    ]


# ------------------------------------------------------------ операции

def _description(provider_title: str, op: dict) -> str:
    side = str(op.get("side") or "")
    text = f"{provider_title}: {op.get('title') or op.get('op_id')} ({side})."
    limit = op.get("service_limit") or {}
    requests = limit.get("requests") if isinstance(limit, dict) else None
    if requests:
        per = limit.get("per") or ""
        text += f" Лимит {requests}/{per}." if per else f" Лимит {requests}."
    if side == "irreversible":
        text += " Необратимо: первый вызов вернёт approval_required."
    return text


def build_operation_tool(code: str, prefix: str, op: dict, capabilities: dict | None,
                         provider_title: str) -> dict | None:
    """Собрать MCP-описание операции или вернуть `None` (дефект реестра).

    Схема — копия `op.params` с `connection` и (только для необратимых)
    `approval`; `additionalProperties: false` даёт внятную ошибку на лишний
    параметр вместо `KeyError` внутри исполнителя.
    """
    params = op.get("params")
    # Правило 7 контракта: `{}` и `{"type":"object"}` — та же пустая схема, что
    # `{"type":"object","properties":{}}`. Живой реестр содержит `get_me` с `{}`;
    # без нормализации операция молча выпадала бы из каталога.
    if not params:
        params = {"type": "object", "properties": {}}
    if not isinstance(params, dict) or params.get("type") != "object":
        log(f"bad_operation_schema: {code}.{op.get('op_id')} — params.type != object")
        return None
    properties = params.get("properties")
    if properties is None:
        properties = {}
    if not isinstance(properties, dict):
        log(f"bad_operation_schema: {code}.{op.get('op_id')} — properties не объект")
        return None
    # Реестр может быть уже/беднее исполнителя: `run_max_*` принимают
    # `attachments`, `reply_to`, `notify`, `paths` и т.п. Схема — объединение,
    # фрагмент исполнителя уточняет тип и описание. Без этого строгая проверка
    # отрезает легальный вызов плагина (`attachments: "[]"`).
    properties = copy.deepcopy(properties)
    for name, fragment in connctl.executor_params(code, str(op.get("op_id"))).items():
        base = properties.get(name)
        merged = copy.deepcopy(fragment)
        if isinstance(base, dict):
            merged = {**copy.deepcopy(base), **merged}
        properties[name] = merged
    required = params.get("required") or []
    override = connctl.executor_required(code, str(op.get("op_id")))
    if override is not None:
        required = override
    if not isinstance(required, list) or any(not isinstance(key, str) for key in required):
        log(f"bad_operation_schema: {code}.{op.get('op_id')} — required не список строк")
        return None
    if any(key not in properties for key in required):
        log(f"bad_operation_schema: {code}.{op.get('op_id')} — required вне properties")
        return None
    if "connection" in properties or "approval" in properties:
        log(f"bad_operation_schema: {code}.{op.get('op_id')} — параметр connection/approval уже объявлен")
        return None

    schema = {"type": "object", "properties": properties, "additionalProperties": False}
    schema["properties"]["connection"] = {
        "type": "string",
        "description": "id, provider:label или код провайдера, если подключение одно; "
                       "по умолчанию — единственное подключение провайдера",
    }
    if op.get("side") == "irreversible":
        schema["properties"]["approval"] = {
            "type": "string",
            "description": "id согласования; без него необратимая операция вернёт approval_required",
        }
    if required:
        schema["required"] = list(required)

    return {
        "name": operation_name(code, str(op.get("op_id")), capabilities),
        "description": _description(provider_title, op),
        "inputSchema": schema,
    }


def load_catalog() -> tuple[list[ToolSpec], str]:
    """Прочитать реестр и построить каталог. Недоступный склад не роняет сервер."""
    specs = management_specs()
    try:
        db = connctl.db()
    except BaseException as exc:  # noqa: BLE001 — сервер должен пережить склад
        return specs, f"catalog_unavailable: {exc}"
    try:
        with db.cursor() as cur:
            cur.execute("select code, title, coalesce(capabilities, '{}'::jsonb) from conn.providers")
            providers = {row[0]: {"title": row[1], "capabilities": row[2] or {}} for row in cur.fetchall()}
            cur.execute(
                "select provider_code, op_id, title, side, params, service_limit "
                "from conn.operations order by provider_code, op_id")
            rows = cur.fetchall()
    except BaseException as exc:  # noqa: BLE001 — диагностика вместо падения
        return specs, f"catalog_unavailable: {exc}"
    finally:
        db.close()

    implemented = connctl.implemented_operations()
    prefixes: dict[str, list[str]] = {}
    for code, meta in providers.items():
        prefixes.setdefault(provider_prefix(code, meta["capabilities"]), []).append(code)
    collisions = {prefix for prefix, codes in prefixes.items() if len(codes) > 1}
    for prefix in sorted(collisions):
        log("provider_prefix_collision: " + ", ".join(prefixes[prefix]))

    built: list[tuple[ToolSpec, str]] = []
    for code, op_id, title, side, params, service_limit in rows:
        if (code, op_id) not in implemented:
            continue
        if code not in providers:
            log(f"unknown_provider: {code}.{op_id} — нет строки в conn.providers")
            continue
        prefix = provider_prefix(code, providers[code]["capabilities"])
        if prefix in collisions:
            continue
        op = {"op_id": op_id, "title": title, "side": side, "params": params,
              "service_limit": service_limit}
        tool = build_operation_tool(code, prefix, op, providers[code]["capabilities"],
                                    providers[code]["title"])
        if tool is None:
            continue
        if len(tool["name"]) > MAX_RAW_NAME:
            log(f"tool_name_too_long: {code}.{op_id} → {tool['name']} ({len(tool['name'])} > {MAX_RAW_NAME}); "
                "задайте короткий capabilities.mcp.prefix")
            continue
        legacy = (LEGACY_OPERATION_NAMES[(code, op_id)],) if (code, op_id) in LEGACY_OPERATION_NAMES else ()
        spec = ToolSpec(name=tool["name"], kind="operation", provider=code, op=op_id,
                        side=side, tool=tool, legacy_names=legacy)
        built.append((spec, code))

    by_name: dict[str, list[ToolSpec]] = {}
    for spec, _ in built:
        by_name.setdefault(spec.name, []).append(spec)
    unique = []
    for name, group in by_name.items():
        if len(group) > 1:
            log("tool_name_collision: " + ", ".join(f"{s.provider}.{s.op}" for s in group))
            continue
        unique.append(group[0])
    return specs + unique, ""


# ------------------------------------------------------------ фильтрация

def is_hidden(spec: ToolSpec, hidden: set[str]) -> bool:
    if not hidden:
        return False
    names = {spec.name.lower(), *(name.lower() for name in spec.legacy_names)}
    if spec.kind == "operation":
        names.add(f"{spec.provider}.{spec.op}".lower())
        names.add(f"{spec.provider}:{spec.op}".lower())
    return bool(names & hidden)


def _profile_allows(spec: ToolSpec, tokens: list[str]) -> bool:
    if spec.kind == "management":
        return True
    for token in tokens:
        if token == "all":
            return True
        if token == "safe" and spec.side in ("read", "write"):
            return True
        if token == "default" and (spec.side in ("read", "write") or
                                   (spec.provider, spec.op) == ("max-bots", "delete_message")):
            return True
        if token == "compat" and (spec.provider, spec.op) in {
                ("max-bots", "edit_message"), ("max-bots", "delete_message")}:
            return True
        if token.startswith("op:"):
            pair = token[3:]
            provider, _, op = pair.partition(".")
            if provider == spec.provider and op == spec.op:
                return True
        elif token == spec.provider and spec.side in ("read", "write"):
            return True
    return False


def visible_specs(specs: list[ToolSpec], expose: list[str], hidden: set[str]) -> list[ToolSpec]:
    tokens = expose or ["default"]
    valid = {"compat", "default", "safe", "all"}
    for token in tokens:
        if token not in valid and not token.startswith("op:") and token not in {
                spec.provider for spec in specs if spec.kind == "operation"}:
            log(f"bad_expose: {token!r} — не профиль, не провайдер и не op:<provider>.<op>")
    visible = [spec for spec in specs if not is_hidden(spec, hidden) and _profile_allows(spec, tokens)]
    return sorted(visible, key=lambda spec: spec.name)


def list_tools(specs: list[ToolSpec]) -> list[dict]:
    """`tools/list` отдаёт только канон (`conn_*`, `connections_*`).

    Старые сырые имена (`max.send_message`, `connections.list`) остаются
    исключительно alias'ами для `tools/call`: DSH превращает точку в `_` и
    добавляет 12-hex-хеш, и такой инструмент в контексте только мешает.
    """
    tools = []
    seen: set[str] = set()
    for spec in specs:
        if spec.name in seen:
            continue
        tools.append(copy.deepcopy(spec.tool))
        seen.add(spec.name)
    return tools


def alias_index(specs: list[ToolSpec]) -> dict[str, str]:
    aliases = dict(MANAGEMENT_ALIASES)
    for spec in specs:
        for old in spec.legacy_names:
            aliases[old] = spec.name
    return aliases


# ------------------------------------------------------------ аргументы

_TYPE_NAMES = {"string", "integer", "number", "boolean", "array", "object"}


def _type_error(name: str, expected: str) -> dict:
    return {"ok": False, "status": "invalid_params", "error": f'parameter "{name}" must be {expected}'}


def _coerce(value, spec: dict, name: str) -> tuple[object, dict | None]:
    expected = spec.get("type")
    if isinstance(expected, list):
        if value is None and "null" in expected:
            return None, None
        expected = next((kind for kind in expected if kind != "null"), None)
    if expected is None or expected not in _TYPE_NAMES:
        return value, None
    if expected == "integer":
        if isinstance(value, bool):
            return value, _type_error(name, "integer")
        if isinstance(value, int):
            return value, None
        if isinstance(value, str) and re.fullmatch(r"-?\d+", value.strip()):
            return int(value.strip()), None
        return value, _type_error(name, "integer")
    if expected == "number":
        if isinstance(value, bool):
            return value, _type_error(name, "number")
        if isinstance(value, (int, float)):
            return value, None
        if isinstance(value, str):
            try:
                return float(value), None
            except ValueError:
                pass
        return value, _type_error(name, "number")
    if expected == "boolean":
        return (value, None) if isinstance(value, bool) else (value, _type_error(name, "boolean"))
    if expected == "string":
        return (value, None) if isinstance(value, str) else (value, _type_error(name, "string"))
    if expected == "array":
        if isinstance(value, list):
            return value, None
        if isinstance(value, str):
            try:
                parsed = json.loads(value)
            except ValueError:
                parsed = None
            if isinstance(parsed, list):
                return parsed, None
        return value, _type_error(name, "array")
    if expected == "object":
        if isinstance(value, dict):
            return value, None
        if isinstance(value, str):
            try:
                parsed = json.loads(value)
            except ValueError:
                parsed = None
            if isinstance(parsed, dict):
                return parsed, None
        return value, _type_error(name, "object")
    return value, None


def validate_args(spec: ToolSpec, args) -> tuple[dict | None, dict | None]:
    """Проверить аргументы до исполнителя. `(clean, error)`; error — конверт ошибки."""
    if not isinstance(args, dict):
        return None, {"ok": False, "status": "invalid_params", "error": "arguments должен быть объектом"}
    schema = spec.tool.get("inputSchema") or {}
    properties = schema.get("properties") or {}
    allowed = sorted(properties)
    if spec.strict:
        unknown = [key for key in args if key not in properties]
        if unknown:
            return None, {"ok": False, "status": "invalid_params",
                          "error": f'unknown parameter "{unknown[0]}"', "allowed": allowed}
    missing = [key for key in schema.get("required") or []
               if key not in args or args[key] is None]
    if missing:
        return None, {"ok": False, "status": "invalid_params",
                      "error": f'missing required parameter "{missing[0]}"'}
    clean: dict = {}
    for key, value in args.items():
        param = properties.get(key)
        if not isinstance(param, dict):
            continue
        coerced, error = _coerce(value, param, key)
        if error:
            return None, error
        if param.get("enum") is not None and coerced not in param["enum"]:
            return None, {"ok": False, "status": "invalid_params",
                          "error": f'parameter "{key}" must be one of {param["enum"]}'}
        maximum = param.get("maximum")
        if maximum is not None and isinstance(coerced, (int, float)) and not isinstance(coerced, bool):
            if coerced > maximum:
                return None, {"ok": False, "status": "invalid_params",
                              "error": f'parameter "{key}" must be <= {maximum}'}
        clean[key] = coerced
    return clean, None


def origin_from(headers) -> str:
    raw = str(headers.get("x-conn-origin") or "").strip().lower()
    if not raw:
        return "mcp"
    if raw in ORIGINS:
        return raw
    log(f"bad_origin: {raw!r} → mcp")
    return "mcp"


# ------------------------------------------------------------- конверт

def _clip(value: str) -> tuple[str, bool]:
    raw = str(value).encode("utf-8")
    if len(raw) <= TEXT_LIMIT:
        return str(value), False
    return raw[:TEXT_LIMIT].decode("utf-8", "ignore"), True


def envelope(spec: ToolSpec, result: dict) -> dict:
    """Конверт сгенерированной операции: `isError` = `!ok`, текст — одна строка."""
    ok = bool(result.get("ok"))
    out: dict = {"ok": ok, "provider": spec.provider, "op": spec.op, "side": spec.side}
    if result.get("ms") is not None:
        out["ms"] = result["ms"]
    status = result.get("status")
    if status == "approval_required":
        out.update({"status": "approval_required", "approval": result.get("approval"),
                    "expires": result.get("expires"),
                    "message": f"нужно подтверждение {result.get('approval')}"})
        out["text"] = (f"нужно подтверждение {result.get('approval')} до {result.get('expires')}; "
                       "повторите вызов с approval")
        return out
    if status == "approval_invalid":
        out.update({"status": "approval_invalid", "error": result.get("error")})
        out["text"] = str(result.get("error") or "согласование недействительно")
        return out
    if ok:
        text, clipped = _clip(str(result.get("text") or ""))
        out["text"] = text
        if clipped:
            out["truncated"] = True
        if spec.side == "read" and result.get("raw") is not None:
            data, data_cut = _clip(json.dumps(result["raw"], ensure_ascii=False, default=str))
            out["data"] = data
            if data_cut:
                out["truncated"] = True
        return out
    error = str(result.get("error") or result.get("text") or "")
    code = result.get("code") or ("not_implemented" if "исполнитель" in error else "service")
    out.update({"status": status or "error", "code": code})
    out["text"] = _clip(error or "операция завершилась ошибкой")[0]
    return out


def mcp_result(payload: dict, is_error: bool | None = None) -> dict:
    # `text`/`data` внутри конверта уже ограничены 16 КиБ; повторная обрезка
    # здесь разрезала бы JSON и ломала `content[0].text` как JSON-строку.
    text = json.dumps(payload, ensure_ascii=False, default=str)
    return {"content": [{"type": "text", "text": text}],
            "structuredContent": payload,
            "isError": (not payload.get("ok")) if is_error is None else is_error}


def error_payload(status: str, error: str, **extra) -> dict:
    return {"ok": False, "status": status, "error": error, **extra}


# ------------------------------------------------------------ исполнение

def call_management(spec: ToolSpec, args: dict, origin: str) -> dict:
    """Прежний контракт `connections.*`: list/check работают, остальные — как были."""
    connection = str(args.get("connection") or "")
    db = connctl.db()
    try:
        with db.cursor() as cur:
            if spec.name == "connections_list":
                cur.execute("""select id::text, provider, label, scope_kind, transport, status,
                                      last_check_note, last_used_at
                                 from conn.connections order by created_at""")
                rows = [
                    {"id": r[0], "provider": r[1], "label": r[2], "scope": r[3], "transport": r[4],
                     "status": r[5], "note": r[6], "last_used_at": r[7]}
                    for r in cur.fetchall()
                ]
                return {"content": [{"type": "text", "text": json.dumps(rows, ensure_ascii=False, indent=2, default=str)}]}
            if spec.name == "connections_check":
                current = connctl.resolve(cur, connection)
                ok, note, _ = connctl.run_check(cur, current)
                cur.execute("update conn.connections set status=%s, last_check_at=now(), last_check_note=%s where id=%s",
                            ("ok" if ok else "fail", note, current["id"]))
                cur.execute("insert into conn.checks (connection, ok, note) values (%s,%s,%s)",
                            (current["id"], ok, note))
                db.commit()
                return {"content": [{"type": "text", "text": f"{'связь есть' if ok else 'нет связи'}: {note}"}],
                        "isError": not ok}
            # get/save/delete: поведение v0.11.1 (объявлены, но исполняются как
            # операция реестра и упираются в отсутствие исполнителя). R9T5 его не
            # меняет: management-операции не проходят approval-гейт.
            op = spec.name.split("_", 1)[1]
            params = {key: value for key, value in args.items() if key != "connection"}
            result = connctl.invoke_op(cur, connection, op, params, origin, None)
            db.commit()
            return mcp_result(envelope(spec, result))
    finally:
        db.close()


def call_operation(spec: ToolSpec, args: dict, origin: str) -> dict:
    clean, invalid = validate_args(spec, args)
    if invalid:
        return mcp_result(invalid)
    connection = str(clean.pop("connection", "") or spec.provider)
    approval = clean.pop("approval", None)
    db = connctl.db()
    try:
        with db.cursor() as cur:
            result = connctl.invoke_op(cur, connection, spec.op, clean, origin, approval)
            db.commit()
    except BaseException as exc:  # noqa: BLE001 — клиент получает статус, не стек
        log(f"call_failed: {spec.name}: {type(exc).__name__}: {exc}")
        return mcp_result(error_payload("unavailable", f"{type(exc).__name__}: {exc}"))
    finally:
        db.close()
    if result.get("status") in ("not_found", "invalid_params"):
        return mcp_result(result)
    return mcp_result(envelope(spec, result))


class Catalog:
    """Состояние сервера: каталог, индекс имён, alias'ы и видимость."""

    def __init__(self, specs: list[ToolSpec] | None = None, expose: list[str] | None = None,
                 hidden: set[str] | None = None, legacy: str = "aliases", diagnostics: str = ""):
        self.all_specs = specs if specs is not None else management_specs()
        self.expose = expose if expose is not None else env_list("CONN_MCP_EXPOSE", "default")
        self.hidden = hidden if hidden is not None else set(env_list("CONN_MCP_HIDE", DEFAULT_HIDE))
        self.legacy = legacy
        self.diagnostics = diagnostics
        self.specs = visible_specs(self.all_specs, self.expose, self.hidden)
        self.index = {spec.name: spec for spec in self.specs}
        self.aliases = alias_index(self.specs)
        # Полный индекс нужен только чтобы отличить «скрыт» (-32601) от
        # «неизвестен» (-32602): скрытый инструмент не публикуется, но его
        # старое имя всё равно обязано получить внятный отказ.
        self.full_index = {spec.name: spec for spec in self.all_specs}
        self.full_aliases = alias_index(self.all_specs)
        self.tools = list_tools(self.specs)

    def resolve(self, name: str) -> ToolSpec | None:
        if name in self.index:
            return self.index[name]
        target = self.aliases.get(name)
        if target in self.index:
            return self.index[target]
        spec = self.full_index.get(name) or self.full_index.get(self.full_aliases.get(name, ""))
        if spec is not None and is_hidden(spec, self.hidden):
            return spec
        return None


def refresh_catalog() -> Catalog:
    specs, diagnostics = load_catalog()
    if diagnostics:
        log(diagnostics)
    legacy = (os.environ.get("CONN_MCP_LEGACY", "aliases").strip().lower() or "aliases")
    if legacy not in ("aliases", "list", "all"):
        log(f"bad_legacy: {legacy!r} → aliases")
        legacy = "aliases"
    elif legacy != "aliases":
        # Переходный флаг оставлен ради старых профилей, но список больше не
        # дублируется: DSH-хешированные имена в контексте не нужны.
        log(f"legacy_list_disabled: CONN_MCP_LEGACY={legacy}; tools/list всегда канон")
    return Catalog(specs=specs, diagnostics=diagnostics, legacy=legacy)


STATE = {"catalog": Catalog()}


def _token() -> str:
    try:
        return connctl.write_api_token().read_text(encoding="utf-8").strip()
    except OSError:
        return ""


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args):
        pass

    def _send(self, code: int, payload: dict, extra_headers: dict | None = None):
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self) -> bool:
        expected = _token()
        got = self.headers.get("x-conn-token", "")
        return bool(expected) and hmac.compare_digest(got.strip(), expected)

    def do_POST(self):
        if urlsplit(self.path).path.rstrip("/") not in ("/mcp", ""):
            return self._send(404, {"error": "not found"})
        if not self._authorized():
            return self._send(401, {"error": "нужен x-conn-token"},
                              {"WWW-Authenticate": 'Bearer realm="conn-mcp"'})
        length = int(self.headers.get("Content-Length") or 0)
        try:
            request = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            return self._send(400, {"jsonrpc": "2.0", "id": None,
                                    "error": {"code": -32700, "message": "parse error"}})
        rid = request.get("id")
        method = request.get("method")
        params = request.get("params") or {}
        catalog: Catalog = STATE["catalog"]
        if method == "initialize":
            return self._send(200, {"jsonrpc": "2.0", "id": rid, "result": {
                "protocolVersion": PROTOCOL,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "dsh-connectors", "version": "0.12.0"},
            }})
        if method in ("notifications/initialized", "initialized"):
            return self._send(202, {})
        if method == "tools/list":
            return self._send(200, {"jsonrpc": "2.0", "id": rid,
                                    "result": {"tools": catalog.tools}})
        if method == "tools/call":
            name = str(params.get("name"))
            args = params.get("arguments") or {}
            spec = catalog.resolve(name)
            if spec is None:
                return self._send(200, {"jsonrpc": "2.0", "id": rid,
                                        "error": {"code": -32602,
                                                  "message": f"unknown tool {name}"}})
            if is_hidden(spec, catalog.hidden):
                return self._send(200, {"jsonrpc": "2.0", "id": rid,
                                        "error": {"code": -32601,
                                                  "message": f"операция {name} скрыта для MCP (CONN_MCP_HIDE)"}})
            try:
                if spec.kind == "management":
                    result = call_management(spec, args, origin_from(self.headers))
                else:
                    result = call_operation(spec, args, origin_from(self.headers))
            except BaseException as error:  # noqa: BLE001 — ошибку отдаём клиенту текстом
                log(f"tool_crashed: {name}: {type(error).__name__}: {error}")
                result = mcp_result(error_payload("unavailable", f"{type(error).__name__}: {error}"))
            return self._send(200, {"jsonrpc": "2.0", "id": rid, "result": result})
        return self._send(200, {"jsonrpc": "2.0", "id": rid,
                                "error": {"code": -32601, "message": f"unknown method {method}"}})

    def do_GET(self):
        if urlsplit(self.path).path.rstrip("/") == "/health":
            catalog: Catalog = STATE["catalog"]
            return self._send(200, {"ok": True, "tools": len(catalog.tools),
                                    "error": catalog.diagnostics})
        return self._send(404, {"error": "not found"})


def main() -> int:
    STATE["catalog"] = refresh_catalog()
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    log(f"http://127.0.0.1:{PORT} tools={len(STATE['catalog'].tools)}")
    server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
