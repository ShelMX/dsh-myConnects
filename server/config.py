"""Единый источник настроек коннектора (шаг A2).

Порядок разрешения каждого значения: переменная окружения → `~/.dsh/conn/conn.json`
→ умолчание. Репозиторный `.env` не читается: он бывает чужим (Supabase-стек на
станции), и подхватывать из него DSN — ровно та ошибка, которую A2 убирает.

Никаких абсолютных путей станции здесь нет: путь к приложению — каталог `server/`,
путь к домашнему складу — `CONN_HOME` или `~/.dsh/conn`.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent
"""Каталог приложения (`server/`): рядом лежат `connctl.py`, `schema/`, `ca-bundle.pem`."""

DEFAULTS = {
    "apiPort": 8010,
    "mcpPort": 8090,
    "store": "postgres",
    "socks": "127.0.0.1:1080",
}
STORES = ("postgres", "file")


def _fail(message: str) -> "SystemExit":
    """Одна строка отказа вместо стека: команды запускаются людьми и агентами."""
    return SystemExit(message)


def _env(name: str) -> str | None:
    value = os.environ.get(name)
    return value if value else None


def home() -> Path:
    """`CONN_HOME` → `conn.json:home` → `~/.dsh/conn`."""
    env = _env("CONN_HOME")
    if env:
        return Path(env)
    return Path.home() / ".dsh" / "conn"


def _conn_json() -> dict:
    path = home() / "conn.json"
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise _fail(f"сломан {path}: {exc} — поправьте файл или удалите его")
    if not isinstance(data, dict):
        raise _fail(f"сломан {path}: ожидался объект JSON")
    return data


def _from_json(json_data: dict, key: str):
    """Значение из conn.json; `null` считается отсутствующим."""
    return json_data.get(key)


def _positive_port(value, source: str) -> int:
    try:
        port = int(value)
    except (TypeError, ValueError):
        raise _fail(f"порт из {source} не число: {value!r}")
    if not 1 <= port <= 65535:
        raise _fail(f"порт из {source} вне диапазона 1..65535: {port}")
    return port


def api_port() -> int:
    """Порт HTTP API: `CONN_API_PORT` → `conn.json:apiPort` → 8010."""
    env = _env("CONN_API_PORT")
    if env is not None:
        return _positive_port(env, "CONN_API_PORT")
    json_data = _conn_json()
    if json_data.get("apiPort") is not None:
        return _positive_port(json_data["apiPort"], "conn.json:apiPort")
    return DEFAULTS["apiPort"]


def mcp_port() -> int:
    """Порт MCP: `CONN_MCP_PORT` → `conn.json:mcpPort` → 8090."""
    env = _env("CONN_MCP_PORT")
    if env is not None:
        return _positive_port(env, "CONN_MCP_PORT")
    json_data = _conn_json()
    if json_data.get("mcpPort") is not None:
        return _positive_port(json_data["mcpPort"], "conn.json:mcpPort")
    return DEFAULTS["mcpPort"]


def store() -> str:
    """Склад: `CONN_STORE` → `conn.json:store` → postgres; file — только явно."""
    env = _env("CONN_STORE")
    value = env if env is not None else _from_json(_conn_json(), "store")
    if value is None:
        return DEFAULTS["store"]
    value = str(value).strip()
    if value not in STORES:
        raise _fail(f"CONN_STORE={value!r}: поддерживается только {' или '.join(STORES)}")
    return value


def master_key_file() -> Path:
    """`CONN_MASTER_KEY_FILE` → `conn.json:masterKeyFile` → `$CONN_HOME/master.key`."""
    env = _env("CONN_MASTER_KEY_FILE")
    if env:
        return Path(env)
    from_json = _from_json(_conn_json(), "masterKeyFile")
    if from_json:
        return Path(str(from_json))
    return home() / "master.key"


def token_file() -> Path:
    """Токен API: всегда `$CONN_HOME/api-token`."""
    return home() / "api-token"


def ca_bundle() -> Path:
    """Корневой сертификат: `CONN_CA_BUNDLE` → `conn.json:caBundle` → `server/ca-bundle.pem`."""
    env = _env("CONN_CA_BUNDLE")
    if env:
        return Path(env)
    from_json = _from_json(_conn_json(), "caBundle")
    if from_json:
        return Path(str(from_json))
    return APP_ROOT / "ca-bundle.pem"


def socks() -> str:
    """SOCKS для площадок, которым закрыт прямой вход: `CONN_SOCKS` → `conn.json:socks`."""
    env = _env("CONN_SOCKS")
    if env:
        return env
    from_json = _from_json(_conn_json(), "socks")
    if from_json:
        return str(from_json)
    return DEFAULTS["socks"]


def schema_file() -> Path:
    """Схема склада, которую применяет `connctl.py migrate`.

    Путь можно переопределить переменной `CONN_SCHEMA_FILE` — тестам и
    упаковщику это нужно, чтобы проверить отказ без файла.
    """
    override = os.environ.get("CONN_SCHEMA_FILE")
    return Path(override).expanduser() if override else APP_ROOT / "schema" / "conn.sql"


def supabase_env() -> Path | None:
    """Путь к `.env` Supabase-стека, если он задан явно (`CONN_SUPABASE_ENV`).

    Нужен только на станции и только пока `CONN_DSN` не задан; на маке не используется.
    """
    env = _env("CONN_SUPABASE_ENV")
    return Path(env) if env else None


def legacy_supabase_env() -> Path | None:
    """D3: старый дом DSN на станции — `$HOME/supabase-docker/supabase/docker/.env`.

    До A2 сервис читал этот файл сам. Путь собран от `HOME`, а не абсолютом
    станции: на маке такого файла нет, и функция возвращает `None`.
    """
    path = Path.home() / "supabase-docker" / "supabase" / "docker" / ".env"
    return path if path.exists() else None


def legacy_credentials_file() -> Path:
    """Старый дом ключа (до A2): читается, но больше не пишется."""
    return Path.home() / ".dsh" / ".credentials.yaml"
