"""R9T5: каталог инструментов MCP — имена, схемы и фильтры публикации.

Чистые функции, без склада: имя и схема — функции от данных реестра, поэтому
их можно проверить до поднятия сервера. Числа профилей считаются на маленьком
реестре, повторяющем форму живого (read/write/irreversible, скрытые MAX).
"""

from __future__ import annotations

import pytest

import connctl
import mcp_server


def op_spec(code: str, op_id: str, side: str, capabilities: dict | None = None,
            params: dict | None = None) -> mcp_server.ToolSpec:
    tool = mcp_server.build_operation_tool(
        code, connctl.provider_prefix(code, capabilities),
        {"op_id": op_id, "title": op_id.replace("_", " "), "side": side,
         "params": params or {"type": "object", "properties": {}},
         "service_limit": {"requests": 10, "per": "minute"}},
        capabilities, f"{code} title")
    assert tool is not None, (code, op_id)
    legacy = (mcp_server.LEGACY_OPERATION_NAMES[(code, op_id)],) \
        if (code, op_id) in mcp_server.LEGACY_OPERATION_NAMES else ()
    return mcp_server.ToolSpec(name=tool["name"], kind="operation", provider=code,
                               op=op_id, side=side, tool=tool, legacy_names=legacy)


@pytest.fixture()
def specs() -> list[mcp_server.ToolSpec]:
    return mcp_server.management_specs() + [
        op_spec("max-bots", "send_message", "write"),
        op_spec("max-bots", "edit_message", "write"),
        op_spec("max-bots", "delete_message", "irreversible"),
        op_spec("max-bots", "get_me", "read"),
        op_spec("max-bots", "send_media", "write"),
        op_spec("max-bots", "get_updates", "read"),
        op_spec("github", "list_repos", "read"),
        op_spec("github", "create_release", "irreversible"),
    ]


def names(catalog: mcp_server.Catalog) -> list[str]:
    return [tool["name"] for tool in catalog.tools]


# ------------------------------------------------------------------ нейминг

def test_tool_name_is_lowercase_underscores_and_slugged():
    assert connctl.tool_name("max-bots", "send_message") == "conn_max_bots_send_message"
    assert connctl.tool_name("google-drive", "files.create") == "conn_google_drive_files_create"
    assert connctl.tool_name("yandex-direct", "campaigns.update") == "conn_yandex_direct_campaigns_update"
    assert connctl.tool_name("max-bots", "send_message", {"mcp": {"prefix": "max"}}) == "conn_max_send_message"
    assert connctl.tool_name("github", "list-repos") == "conn_github_list_repos"
    assert connctl.tool_slug("__a--b..c__") == "a_b_c"


def test_schema_copies_required_and_types_and_adds_connection():
    params = {"type": "object", "required": ["text"],
              "properties": {"text": {"type": "string"},
                             "limit": {"type": "integer", "maximum": 5}}}
    tool = mcp_server.build_operation_tool(
        "max-bots", "max_bots", {"op_id": "send_message", "title": "Отправить", "side": "write",
                                 "params": params, "service_limit": {}}, None, "MAX-боты")
    schema = tool["inputSchema"]
    assert schema["required"] == ["text"]
    assert schema["additionalProperties"] is False
    assert schema["properties"]["limit"]["maximum"] == 5
    assert "connection" in schema["properties"]
    assert "approval" not in schema["properties"], "approval только у irreversible"
    assert "Необратимо" not in tool["description"]


def test_irreversible_schema_has_approval_and_warning():
    tool = mcp_server.build_operation_tool(
        "max-bots", "max_bots", {"op_id": "delete_message", "title": "Удалить",
                                 "side": "irreversible", "params": {"type": "object", "properties": {}},
                                 "service_limit": {"requests": 1, "per": "second"}}, None, "MAX-боты")
    assert "approval" in tool["inputSchema"]["properties"]
    assert "Необратимо" in tool["description"]
    assert "Лимит 1/second" in tool["description"]


def test_empty_schema_is_normalized():
    # Живой `max-bots.get_me` объявлен с `params = {}`; операция не должна выпадать.
    tool = mcp_server.build_operation_tool(
        "max-bots", "max_bots", {"op_id": "get_me", "title": "Кто я", "side": "read",
                                 "params": {}, "service_limit": {}}, None, "MAX-боты")
    assert tool is not None
    assert tool["inputSchema"] == {
        "type": "object",
        "properties": {"connection": tool["inputSchema"]["properties"]["connection"]},
        "additionalProperties": False,
    }


def test_reserved_or_broken_schema_is_not_published():
    reserved = {"type": "object", "properties": {"connection": {"type": "string"}}}
    assert mcp_server.build_operation_tool("p", "p", {"op_id": "x", "side": "read",
                                                     "params": reserved}, None, "P") is None
    not_object = {"type": "array", "properties": {}}
    assert mcp_server.build_operation_tool("p", "p", {"op_id": "x", "side": "read",
                                                     "params": not_object}, None, "P") is None
    bad_props = {"type": "object", "properties": []}
    assert mcp_server.build_operation_tool("p", "p", {"op_id": "x", "side": "read",
                                                     "params": bad_props}, None, "P") is None
    missing_required = {"type": "object", "required": ["nope"], "properties": {}}
    assert mcp_server.build_operation_tool("p", "p", {"op_id": "x", "side": "read",
                                                     "params": missing_required}, None, "P") is None


# -------------------------------------------------------------- профили

def test_profiles_default_safe_all_compat(specs):
    hidden = mcp_server.default_hide()
    default = mcp_server.Catalog(specs=specs, expose=["default"], hidden=hidden)
    safe = mcp_server.Catalog(specs=specs, expose=["safe"], hidden=hidden)
    everything = mcp_server.Catalog(specs=specs, expose=["all"], hidden=hidden)
    compat = mcp_server.Catalog(specs=specs, expose=["compat"], hidden=hidden)

    assert len(default.tools) == 9
    assert len(safe.tools) == 8
    assert len(everything.tools) == 10
    assert len(compat.tools) == 7
    assert "conn_max_bots_delete_message" in names(default)
    assert "conn_max_bots_delete_message" not in names(safe)
    assert "conn_max_bots_send_message" not in names(everything), "HIDE сильнее профиля"
    assert "max.send_message" not in names(default)
    assert sorted(n for n in names(compat) if n.startswith("connections")) == [
        "connections_check", "connections_delete", "connections_get",
        "connections_list", "connections_save"]


def test_explicit_provider_and_op_tokens(specs):
    catalog = mcp_server.Catalog(specs=specs, expose=["github"], hidden=set())
    assert names(catalog) == [
        "conn_github_list_repos",
        "connections_check", "connections_delete", "connections_get",
        "connections_list", "connections_save"]
    only = mcp_server.Catalog(specs=specs, expose=["op:github.list_repos"], hidden=set())
    assert "conn_github_list_repos" in names(only)
    assert "conn_github_create_release" not in names(only)


# ----------------------------------------------------------------- HIDE

@pytest.mark.parametrize("hidden_name", [
    "max.send_message",
    "conn_max_bots_send_message",
    "max-bots.send_message",
    "max-bots:send_message",
])
def test_hide_resolves_old_new_and_pair_forms(specs, hidden_name):
    catalog = mcp_server.Catalog(specs=specs, expose=["all"], hidden={hidden_name})
    assert "conn_max_bots_send_message" not in names(catalog)
    assert catalog.resolve("max.send_message") is None or \
        mcp_server.is_hidden(catalog.resolve("max.send_message"), catalog.hidden)


def test_hidden_tool_resolves_for_minus_32601(specs):
    catalog = mcp_server.Catalog(specs=specs, expose=["all"], hidden={"max.send_message"})
    spec = catalog.resolve("max.send_message")
    assert spec is not None and mcp_server.is_hidden(spec, catalog.hidden)


# --------------------------------------------------------------- legacy

def test_legacy_aliases_not_in_list_by_default(specs):
    catalog = mcp_server.Catalog(specs=specs, expose=["default"], hidden=mcp_server.default_hide())
    listed = names(catalog)
    assert "max.edit_message" not in listed
    assert "connections.list" not in listed
    assert catalog.resolve("max.edit_message") is not None
    assert catalog.resolve("connections.list").name == "connections_list"


def test_legacy_names_never_listed_even_with_old_flag(specs):
    """`CONN_MCP_LEGACY=list|all` больше не дублирует старые имена в списке."""
    for legacy in ("aliases", "list", "all"):
        catalog = mcp_server.Catalog(specs=specs, expose=["all"], hidden=set(), legacy=legacy)
        listed = names(catalog)
        assert "max.edit_message" not in listed, legacy
        assert "connections.list" not in listed, legacy
        assert "github.list_repos" not in listed, legacy
        assert not any("." in name for name in listed), listed
        assert catalog.resolve("max.edit_message") is not None


def test_duplicate_names_never_listed_twice(specs):
    catalog = mcp_server.Catalog(specs=specs, expose=["all"], hidden=set())
    listed = names(catalog)
    assert len(listed) == len(set(listed))
