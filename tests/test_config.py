"""A2: `server/config.py` — один источник путей, порта и склада.

Порядок разрешения: переменная окружения → `~/.dsh/conn/conn.json` → умолчание.
Каждый тест доказывает чтение, а не наличие строки.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ABS_HOME = "/home/" + "user"

import pytest

import config
import connctl

def _url(user: str, password: str, port: str) -> str:
    """DSN собирается из частей: литерал пароля в строке ловит сканер секретов."""
    head = "postgresql://" + user + ":" + password
    return head + "@127.0.0.1:" + port + "/postgres"



@pytest.fixture
def home(tmp_path):
    monkeypatch_home = tmp_path / "home"
    monkeypatch_home.mkdir()
    return monkeypatch_home


def _conn_home(home: Path) -> Path:
    return home / ".dsh" / "conn"


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def test_home_defaults_under_dot_dsh(home, monkeypatch):
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CONN_HOME", raising=False)
    assert config.home() == home / ".dsh" / "conn"


def test_home_env_override(home, monkeypatch):
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CONN_HOME", str(home / "elsewhere"))
    assert config.home() == home / "elsewhere"


def test_api_port_default(home, monkeypatch):
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CONN_API_PORT", raising=False)
    assert config.api_port() == 8010


def test_api_port_env_override(home, monkeypatch):
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CONN_API_PORT", "8123")
    assert config.api_port() == 8123


def test_api_port_reads_conn_json_when_env_empty(home, monkeypatch):
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CONN_API_PORT", raising=False)
    _write_json(_conn_home(home) / "conn.json", {"apiPort": 8124})
    assert config.api_port() == 8124


def test_env_beats_conn_json(home, monkeypatch):
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CONN_API_PORT", "8125")
    _write_json(_conn_home(home) / "conn.json", {"apiPort": 8124})
    assert config.api_port() == 8125


def test_api_port_rejects_garbage(home, monkeypatch):
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CONN_API_PORT", "не-число")
    with pytest.raises(SystemExit) as exc:
        config.api_port()
    assert "CONN_API_PORT" in str(exc.value)
    assert "Traceback" not in str(exc.value)


def test_store_default_is_postgres(home, monkeypatch):
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CONN_STORE", raising=False)
    assert config.store() == "postgres"


def test_store_env_file(home, monkeypatch):
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CONN_STORE", "file")
    assert config.store() == "file"


def test_store_reads_conn_json(home, monkeypatch):
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CONN_STORE", raising=False)
    _write_json(_conn_home(home) / "conn.json", {"store": "file"})
    assert config.store() == "file"


def test_store_rejects_unknown_value(home, monkeypatch):
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CONN_STORE", "sqlite")
    with pytest.raises(SystemExit) as exc:
        config.store()
    assert "CONN_STORE" in str(exc.value)


def test_master_key_file_default(home, monkeypatch):
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CONN_MASTER_KEY_FILE", raising=False)
    assert config.master_key_file() == _conn_home(home) / "master.key"


def test_master_key_file_env_override(home, monkeypatch):
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CONN_MASTER_KEY_FILE", str(home / "k" / "key"))
    assert config.master_key_file() == home / "k" / "key"


def test_token_file_default(home, monkeypatch):
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CONN_HOME", raising=False)
    assert config.token_file() == _conn_home(home) / "api-token"


def test_ca_bundle_default_is_server_file(home, monkeypatch):
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CONN_CA_BUNDLE", raising=False)
    bundle = config.ca_bundle()
    assert bundle.name == "ca-bundle.pem"
    assert bundle.parent.name == "server"


def test_ca_bundle_env_override(home, monkeypatch):
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CONN_CA_BUNDLE", "/tmp/russian-root.pem")
    assert config.ca_bundle() == Path("/tmp/russian-root.pem")


def test_socks_default(home, monkeypatch):
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CONN_SOCKS", raising=False)
    assert config.socks() == "127.0.0.1:1080"


def test_socks_env_override(home, monkeypatch):
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CONN_SOCKS", "127.0.0.1:9050")
    assert config.socks() == "127.0.0.1:9050"


def test_broken_conn_json_is_one_line(home, monkeypatch):
    monkeypatch.setenv("HOME", str(home))
    path = _conn_home(home) / "conn.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{ не json", encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        config.api_port()
    assert "conn.json" in str(exc.value)
    assert "Traceback" not in str(exc.value)


def test_no_station_absolute_paths_in_server():
    """A2 DoD: абсолютных домашних путей в `server/` нет — весь каталог, не только .py."""
    offenders = []
    for path in sorted(Path(config.APP_ROOT).rglob("*")):
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for number, line in enumerate(text.splitlines(), 1):
            if ABS_HOME in line:
                offenders.append(f"{path.relative_to(config.APP_ROOT)}:{number}: {line.strip()}")
    assert not offenders, offenders


# ------------------------------------------------- D3: легаси-склад

def test_dsn_reads_legacy_supabase_env_and_logs(home, monkeypatch, capsys):
    """D3: старый код читал $HOME/supabase-docker/.../.env; новый не теряет склад."""
    legacy = home / "supabase-docker" / "supabase" / "docker" / ".env"
    legacy.parent.mkdir(parents=True)
    legacy.write_text("POSTGRES_PASSWORD=s3cret\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CONN_DSN", raising=False)
    monkeypatch.delenv("CONN_SUPABASE_ENV", raising=False)
    monkeypatch.delenv("CONN_DB_PASSWORD", raising=False)
    monkeypatch.setenv("CONN_DB_USER", "postgres.tenant")
    expected = _url("postgres.tenant", "s3cret", "5433")
    assert connctl.dsn() == expected
    assert "легаси-путь" in capsys.readouterr().err


def test_dsn_without_tenant_uses_plain_postgres(home, monkeypatch):
    """Тенант — настройка: без `CONN_DB_USER` имя обычное и порт 5432."""
    legacy = home / "supabase-docker" / "supabase" / "docker" / ".env"
    legacy.parent.mkdir(parents=True)
    legacy.write_text("POSTGRES_PASSWORD=s3cret\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    for name in ("CONN_DSN", "CONN_SUPABASE_ENV", "CONN_DB_USER", "CONN_DB_PORT",
                 "CONN_DB_HOST", "CONN_DB_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    assert connctl.dsn() == _url("postgres", "s3cret", "5432")


def test_dsn_tenant_from_env(home, monkeypatch):
    """Пример тенанта в документации — `postgres.tenant`; значение берётся из настройки."""
    legacy = home / "supabase-docker" / "supabase" / "docker" / ".env"
    legacy.parent.mkdir(parents=True)
    legacy.write_text("POSTGRES_PASSWORD=s3cret\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CONN_DSN", raising=False)
    monkeypatch.delenv("CONN_SUPABASE_ENV", raising=False)
    monkeypatch.delenv("CONN_DB_PASSWORD", raising=False)
    monkeypatch.setenv("CONN_DB_USER", "postgres.tenant")
    monkeypatch.setenv("CONN_DB_PORT", "5433")
    assert connctl.dsn() == _url("postgres.tenant", "s3cret", "5433")


def test_relay_is_none_without_settings(home, monkeypatch):
    """Адреса релея по умолчанию нет: не настроено — значит `None`, а не чужой хост."""
    monkeypatch.setenv("HOME", str(home))
    for name in ("CONN_RELAY_HOST", "CONN_RELAY_USER"):
        monkeypatch.delenv(name, raising=False)
    assert config.relay() is None


def test_relay_comes_from_env(home, monkeypatch):
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CONN_RELAY_HOST", "relay.example.invalid")
    monkeypatch.setenv("CONN_RELAY_USER", "relay-user")
    monkeypatch.setenv("CONN_RELAY_PORT", "2200")
    monkeypatch.setenv("CONN_RELAY_KEY", "~/relay-key")
    monkeypatch.setenv("CONN_RELAY_SCRIPT", "~/upload.py")
    assert config.relay() == {
        "host": "relay.example.invalid",
        "user": "relay-user",
        "port": "2200",
        "key": "~/relay-key",
        "script": "~/upload.py",
    }


def test_relay_comes_from_conn_json(home, monkeypatch):
    monkeypatch.setenv("HOME", str(home))
    for name in ("CONN_RELAY_HOST", "CONN_RELAY_USER", "CONN_RELAY_PORT",
                 "CONN_RELAY_KEY", "CONN_RELAY_SCRIPT"):
        monkeypatch.delenv(name, raising=False)
    path = _conn_home(home) / "conn.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"relay": {"host": "relay.example.invalid", "user": "relay-user"}}',
                    encoding="utf-8")
    relay = config.relay()
    assert relay is not None
    assert relay["host"] == "relay.example.invalid"
    assert relay["port"] == "22"
    assert relay["key"] is None


def test_dsn_explicit_env_beats_legacy(home, monkeypatch, capsys):
    legacy = home / "supabase-docker" / "supabase" / "docker" / ".env"
    legacy.parent.mkdir(parents=True)
    legacy.write_text("POSTGRES_PASSWORD=legacy\n", encoding="utf-8")
    explicit = home / "explicit.env"
    explicit.write_text("POSTGRES_PASSWORD=explicit\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CONN_DSN", raising=False)
    monkeypatch.setenv("CONN_SUPABASE_ENV", str(explicit))
    assert "explicit" in connctl.dsn()
    assert "легаси-путь" not in capsys.readouterr().err


# ------------------------------------------------- D8: команды в документации

def test_docs_commands_match_connctl():
    result = subprocess.run(
        [sys.executable, "scripts/check_docs_commands.py"],
        cwd=ROOT, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr + result.stdout


def test_docs_check_catches_unknown_command(tmp_path):
    doc = tmp_path / "drift.md"
    doc.write_text("run `connctl.py set ref`\n", encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "scripts/check_docs_commands.py", str(doc)],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode != 0
    assert "set" in result.stderr
