"""R9T5: валидация аргументов до исполнителя и конверт результата.

Живой дефект `v0.11.1`: `tools/call` с лишним `bogus` и без `text` доходил до
исполнителя и отдавал `KeyError: 'text'`. Здесь проверяется, что слой отвечает
`invalid_params` с `allowed`/именем параметра, не вызывая исполнитель.
"""

from __future__ import annotations

import connctl
import mcp_server


def spec(side: str = "write", params: dict | None = None) -> mcp_server.ToolSpec:
    tool = mcp_server.build_operation_tool(
        "max-bots", "max_bots",
        {"op_id": "send_message", "title": "Отправить", "side": side,
         "params": params or {"type": "object", "required": ["text"],
                              "properties": {"text": {"type": "string"},
                                             "count": {"type": "integer", "maximum": 5},
                                             "flag": {"type": "boolean"},
                                             "payload": {"type": "object"},
                                             "items": {"type": "array"}}},
         "service_limit": {}},
        None, "MAX-боты")
    return mcp_server.ToolSpec(name=tool["name"], kind="operation", provider="max-bots",
                               op="send_message", side=side, tool=tool)


def test_unknown_parameter_returns_invalid_params_and_allowed():
    clean, error = mcp_server.validate_args(spec(), {"text": "hi", "bogus": 1})
    assert clean is None
    assert error["status"] == "invalid_params"
    assert error["error"] == 'unknown parameter "bogus"'
    assert "text" in error["allowed"] and "connection" in error["allowed"]


def test_missing_required_is_named_not_keyerror():
    clean, error = mcp_server.validate_args(spec(), {"connection": "max-bots"})
    assert clean is None
    assert error["status"] == "invalid_params"
    assert error["error"] == 'missing required parameter "text"'


def test_integer_accepts_string_and_number_rejects_bool_and_max():
    tool = spec()
    assert mcp_server.validate_args(tool, {"text": "x", "count": "5"})[0]["count"] == 5
    assert mcp_server.validate_args(tool, {"text": "x", "count": 5})[0]["count"] == 5
    assert mcp_server.validate_args(tool, {"text": "x", "count": "abc"})[1]["status"] == "invalid_params"
    assert mcp_server.validate_args(tool, {"text": "x", "count": True})[1]["status"] == "invalid_params"
    assert mcp_server.validate_args(tool, {"text": "x", "count": 6})[1]["error"] == \
        'parameter "count" must be <= 5'


def test_boolean_is_not_coerced_from_string():
    clean, error = mcp_server.validate_args(spec(), {"text": "x", "flag": "true"})
    assert clean is None
    assert error["status"] == "invalid_params"


def test_object_and_array_accept_object_or_json_string():
    # Задача R9T5: вложенный объект/массив принимается объектом или JSON-строкой.
    clean, error = mcp_server.validate_args(spec(), {"text": "x", "payload": '{"a": 1}'})
    assert error is None and clean["payload"] == {"a": 1}
    clean, error = mcp_server.validate_args(spec(), {"text": "x", "items": "[1,2]"})
    assert error is None and clean["items"] == [1, 2]
    clean, error = mcp_server.validate_args(spec(), {"text": "x", "payload": {"a": 1}, "items": [1, 2]})
    assert error is None and clean["payload"] == {"a": 1} and clean["items"] == [1, 2]
    # Строка, которая не разбирается в нужный тип, остаётся ошибкой.
    assert mcp_server.validate_args(spec(), {"text": "x", "payload": "not-json"})[1]["status"] == "invalid_params"
    assert mcp_server.validate_args(spec(), {"text": "x", "items": '{"a": 1}'})[1]["status"] == "invalid_params"


def test_origin_header_whitelist():
    assert mcp_server.origin_from({}) == "mcp"
    assert mcp_server.origin_from({"x-conn-origin": "tool"}) == "tool"
    assert mcp_server.origin_from({"x-conn-origin": "max"}) == "max"
    assert mcp_server.origin_from({"x-conn-origin": "garbage"}) == "mcp"


def test_envelope_ok_read_has_data_and_write_does_not():
    read_spec = spec(side="read")
    out = mcp_server.envelope(read_spec, {"ok": True, "ms": 12, "text": "ok", "raw": {"n": 1}})
    assert out == {"ok": True, "provider": "max-bots", "op": "send_message", "side": "read",
                   "ms": 12, "text": "ok", "data": '{"n": 1}'}
    write = mcp_server.envelope(spec(), {"ok": True, "text": "ok", "raw": {"secret": "never"}})
    assert "data" not in write


def test_envelope_service_error_is_not_success():
    out = mcp_server.envelope(spec(), {"ok": False, "text": "max 200: chat.denied — Invalid chatId: 0"})
    assert out["ok"] is False and out["status"] == "error" and out["code"] == "service"
    result = mcp_server.mcp_result(out)
    assert result["isError"] is True
    assert result["structuredContent"]["status"] == "error"


def test_envelope_approval_required_has_id_and_is_error():
    out = mcp_server.envelope(spec(side="irreversible"),
                              {"ok": False, "status": "approval_required",
                               "approval": "u-1", "expires": "2026-12-09 20:00"})
    assert out["status"] == "approval_required" and out["approval"] == "u-1"
    assert out["message"] == "нужно подтверждение u-1"
    assert mcp_server.mcp_result(out)["isError"] is True


def test_unknown_tool_and_alias_resolution():
    catalog = mcp_server.Catalog(expose=["default"], hidden=set())
    assert catalog.resolve("no.such.tool") is None
    # management-алиас v0.11.1 продолжает разрешаться в канон
    assert catalog.resolve("connections.list").name == "connections_list"


# ------------------------------------------- схема из фактического исполнителя

def _registry_tool(provider: str, op_id: str, side: str, params: dict) -> mcp_server.ToolSpec:
    tool = mcp_server.build_operation_tool(
        provider, provider.replace("-", "_"),
        {"op_id": op_id, "title": op_id, "side": side, "params": params,
         "service_limit": {}}, None, provider)
    assert tool is not None
    return mcp_server.ToolSpec(name=tool["name"], kind="operation", provider=provider,
                               op=op_id, side=side, tool=tool)


def test_edit_message_schema_includes_attachments_and_full_allowed():
    params = {"type": "object", "required": ["message_id", "text"],
              "properties": {"message_id": {"type": "string"},
                             "text": {"type": "string"},
                             "format": {"type": "string"}}}
    tool = _registry_tool("max-bots", "edit_message", "write", params)
    properties = tool.tool["inputSchema"]["properties"]
    assert properties["attachments"]["type"] == ["array", "string"]
    assert sorted(properties) == ["attachments", "connection", "format", "message_id", "text"]

    for value in ("[]", []):
        clean, error = mcp_server.validate_args(
            tool, {"message_id": "mid.1", "text": "x", "attachments": value})
        assert error is None, error
        assert clean["attachments"] == []

    clean, error = mcp_server.validate_args(
        tool, {"message_id": "mid.1", "text": "x",
               "attachments": [{"type": "inline_keyboard", "payload": {"buttons": []}}]})
    assert error is None and isinstance(clean["attachments"], list)

    clean, error = mcp_server.validate_args(tool, {"message_id": "mid.1", "text": "x", "bogus": 1})
    assert clean is None and error["status"] == "invalid_params"
    assert "attachments" in error["allowed"] and "text" in error["allowed"]


def test_send_message_schema_includes_plugin_params():
    params = {"type": "object", "required": ["text"],
              "properties": {"chat_id": {"type": "integer"},
                             "text": {"type": "string"},
                             "format": {"type": "string"},
                             "reply_to": {"type": "string"},
                             "notify": {"type": "boolean"}}}
    tool = _registry_tool("max-bots", "send_message", "write", params)
    properties = tool.tool["inputSchema"]["properties"]
    assert properties["attachments"]["type"] == ["array", "string"]
    assert properties["chat_id"]["type"] == ["integer", "string"]
    clean, error = mcp_server.validate_args(tool, {
        "chat_id": "123", "text": "x", "reply_to": "mid.1", "notify": True, "attachments": "[]"})
    assert error is None, error
    assert clean["chat_id"] == 123 and clean["notify"] is True and clean["attachments"] == []
    # boolean по-прежнему не приводится из строки
    assert mcp_server.validate_args(tool, {"text": "x", "notify": "true"})[1]["status"] == "invalid_params"


def test_send_media_paths_and_set_commands_accept_json_strings():
    media = _registry_tool("max-bots", "send_media", "write",
                           {"type": "object", "required": ["chat_id", "path"],
                            "properties": {"chat_id": {"type": "integer"},
                                           "path": {"type": "string"},
                                           "type": {"type": "string"},
                                           "caption": {"type": "string"}}})
    clean, error = mcp_server.validate_args(
        media, {"chat_id": "1", "paths": '["/tmp/a.png"]', "type": "image"})
    assert error is None, error
    assert clean["paths"] == ["/tmp/a.png"]
    assert "paths" in media.tool["inputSchema"]["properties"]

    commands = _registry_tool("max-bots", "set_commands", "write",
                              {"type": "object", "required": ["commands"],
                               "properties": {"commands": {"type": "array"}}})
    clean, error = mcp_server.validate_args(commands, {"commands": '[{"name": "start"}]'})
    assert error is None and clean["commands"] == [{"name": "start"}]


def test_answer_callback_message_object_or_json_string():
    tool = _registry_tool("max-bots", "answer_callback", "write",
                          {"type": "object", "required": ["callback_id"],
                           "properties": {"callback_id": {"type": "string"},
                                          "notification": {"type": "string"}}})
    assert tool.tool["inputSchema"]["properties"]["message"]["type"] == ["object", "string"]
    for value in ({"text": "ok"}, '{"text": "ok"}'):
        clean, error = mcp_server.validate_args(
            tool, {"callback_id": "cb-1", "message": value, "notify": False, "format": "markdown"})
        assert error is None, error
        assert clean["message"] == {"text": "ok"} and clean["notify"] is False
