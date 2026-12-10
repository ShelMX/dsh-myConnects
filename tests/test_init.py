"""A1: `connctl.py init` и `migrate` — артефакты, склад, честный отказ.

Тесты гоняют настоящий CLI в подпроцессе с временным HOME: так проверяются права
файлов и порядок «сначала артефакты, потом склад». Склад pg подменяется файлом
`psycopg2.py` в PYTHONPATH — настоящий сервер тесту не нужен.
"""

from __future__ import annotations

import base64
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

import config
import connctl

REPO_ROOT = Path(__file__).resolve().parents[1]
CONNCTL = REPO_ROOT / "server" / "connctl.py"

FAKE_PSYCOPG2 = '''\
class Error(Exception):
    pass

class _Cur:
    def __init__(self, conn=None):
        self.connection = conn
    def execute(self, sql, params=None):
        pass
    def fetchone(self):
        return (1,)
    def close(self):
        pass

class _Conn:
    def __init__(self):
        self.autocommit = False
    def cursor(self):
        return _Cur(self)
    def commit(self):
        pass
    def close(self):
        pass

def connect(dsn):
    return _Conn()
'''


@pytest.fixture
def home(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    return home


def _env(home: Path, **extra) -> dict:
    env = {
        "HOME": str(home),
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
    }
    env.update({k: v for k, v in extra.items() if v is not None})
    return env


def _run(home: Path, *args, pythonpath=None, **extra):
    env = _env(home, **extra)
    if pythonpath:
        env["PYTHONPATH"] = pythonpath
    return subprocess.run(
        [sys.executable, str(CONNCTL), *args],
        capture_output=True,
        text=True,
        env=env,
        cwd=str(REPO_ROOT),
    )


def _fake_pg(tmp_path: Path) -> str:
    fake = tmp_path / "fake-pg"
    fake.mkdir()
    (fake / "psycopg2.py").write_text(FAKE_PSYCOPG2, encoding="utf-8")
    return str(fake)


def _artifacts(home: Path):
    base = home / ".dsh" / "conn"
    return base, base / "master.key", base / "api-token"


def test_init_help_is_a_command(home):
    result = _run(home, "init", "--help")
    assert result.returncode == 0, result.stderr
    assert "CONN_HOME" in result.stdout


def test_init_creates_private_artifacts_and_checks_pg(home, tmp_path):
    result = _run(
        home,
        "init",
        pythonpath=_fake_pg(tmp_path),
        CONN_DSN="postgresql://user@127.0.0.1:5432/db",
    )
    base, key_file, token_file = _artifacts(home)
    assert result.returncode == 0, result.stderr
    assert "store: pg ok" in result.stdout
    assert base.is_dir()
    assert oct(base.stat().st_mode & 0o777) == "0o700"
    for path in (key_file, token_file):
        assert path.exists(), path
        assert oct(path.stat().st_mode & 0o777) == "0o600", path
    assert len(base64.b64decode(key_file.read_text().strip())) == 32
    assert len(token_file.read_text().strip()) >= 32


def test_init_creates_artifacts_before_it_touches_store(home):
    """Нет DSN — склад недоступен, но ключ и токен уже на месте (и ни строчки стека)."""
    result = _run(home, "init")
    base, key_file, token_file = _artifacts(home)
    assert result.returncode != 0
    assert "нет CONN_DSN" in result.stderr
    assert "Traceback" not in result.stderr
    assert key_file.exists() and token_file.exists()


def test_init_is_rerunnable(home, tmp_path):
    env = dict(
        pythonpath=_fake_pg(tmp_path),
        CONN_DSN="postgresql://user@127.0.0.1:5432/db",
    )
    first = _run(home, "init", **env)
    _, key_file, token_file = _artifacts(home)
    key_before = key_file.read_text()
    token_before = token_file.read_text()
    second = _run(home, "init", **env)
    assert first.returncode == 0, first.stderr
    assert second.returncode == 0, second.stderr
    assert key_file.read_text() == key_before
    assert token_file.read_text() == token_before


def test_init_refuses_file_store_honestly(home):
    result = _run(home, "init", CONN_STORE="file")
    assert result.returncode != 0
    assert "file" in result.stderr and "C4" in result.stderr
    assert "store: pg ok" not in result.stdout
    assert "Traceback" not in result.stderr


def test_migrate_without_schema_refuses_and_does_not_traceback(home, monkeypatch):
    # Схема теперь лежит в репозитории (server/schema/conn.sql), поэтому проверяем
    # отказ на пустом месте: каталог схемы подменяем на несуществующий.
    result = _run(home, "migrate", CONN_SCHEMA_FILE=str(home / "missing" / "conn.sql"))
    assert result.returncode != 0
    assert "нет схемы" in result.stderr
    assert "conn.sql" in result.stderr
    assert "Traceback" not in result.stderr


def test_migrate_applies_every_statement_in_order(monkeypatch, tmp_path):
    executed: list[str] = []

    class FakeError(Exception):
        pass

    class FakeCur:
        def execute(self, sql, params=None):
            executed.append(sql)

        def close(self):
            pass

    class FakeConn:
        autocommit = False

        def cursor(self):
            return FakeCur()

        def close(self):
            pass

    fake = types.ModuleType("psycopg2")
    fake.Error = FakeError
    fake.connect = lambda dsn: FakeConn()
    monkeypatch.setitem(sys.modules, "psycopg2", fake)
    monkeypatch.setenv("CONN_DSN", "postgresql://user@127.0.0.1:5432/db")
    schema = tmp_path / "conn.sql"
    schema.write_text(
        "create table if not exists conn.providers (code text primary key);\n"
        "insert into conn.providers(code) values ('max') on conflict do nothing;\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(connctl.config, "schema_file", lambda: schema)

    assert connctl.cmd_migrate(None) == 0
    assert [s.split()[0] for s in executed] == ["create", "insert"]

    executed.clear()
    assert connctl.cmd_migrate(None) == 0
    assert len(executed) == 2, "повторный migrate обязан снова применить те же операторы"


def test_migrate_applies_server_sql_migrations_in_order(monkeypatch, tmp_path):
    """R9T5: `migrate` доносит `server/sql/0xx_*.sql` до уже существующих БД."""
    executed: list[str] = []

    class FakeCur:
        def execute(self, sql, params=None):
            executed.append(sql)

        def close(self):
            pass

    class FakeConn:
        autocommit = False

        def cursor(self):
            return FakeCur()

        def close(self):
            pass

    fake = types.ModuleType("psycopg2")
    fake.Error = Exception
    fake.connect = lambda dsn: FakeConn()
    monkeypatch.setitem(sys.modules, "psycopg2", fake)
    monkeypatch.setenv("CONN_DSN", "postgresql://user@127.0.0.1:5432/db")

    schema_dir = tmp_path / "server" / "schema"
    sql_dir = tmp_path / "server" / "sql"
    schema_dir.mkdir(parents=True)
    sql_dir.mkdir()
    (schema_dir / "conn.sql").write_text("create schema if not exists conn;\n", encoding="utf-8")
    (sql_dir / "012_r9t5.sql").write_text(
        "alter table conn.approvals add column if not exists consumed_at timestamptz;\n",
        encoding="utf-8")
    monkeypatch.setattr(connctl.config, "schema_file", lambda: schema_dir / "conn.sql")

    assert connctl.cmd_migrate(None) == 0
    assert executed == [
        "create schema if not exists conn",
        "alter table conn.approvals add column if not exists consumed_at timestamptz",
    ]


def test_split_sql_keeps_dollar_quotes_comments_and_literals():
    text = """\
-- комментарий; точка с запятой внутри не режет
create table conn.t (a text default 'a;b');
create or replace function conn.f() returns void language plpgsql as $$
begin
  insert into conn.t values ('x;y');
end;
$$;
insert into conn.t values ("колонка; имя");
"""
    statements = connctl.split_sql(text)
    assert len(statements) == 3, statements
    assert statements[0].startswith("--")
    assert "create table" in statements[0]
    assert "create or replace function" in statements[1]
    assert "$$" in statements[1]
    assert statements[2].startswith("insert")


def test_docs_do_not_promise_removed_commands():
    """A1 DoD: export/import/logs/stats/set не обещаются в README/AGENTS/OPERATIONS."""
    import re

    removed = re.compile(r"connctl\.py\s+(export|import|logs|stats|set)\b")
    offenders = []
    for relative in ("README.md", "AGENTS.md", "docs/OPERATIONS.md"):
        path = REPO_ROOT / relative
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if removed.search(line):
                offenders.append(f"{relative}:{number}: {line.strip()}")
    assert not offenders, offenders


def test_docs_use_real_api_header():
    """A6-смежное: документация не учит `Authorization: Bearer`, API ждёт `x-conn-token`."""
    offenders = []
    for relative in ("README.md", "AGENTS.md", "docs/OPERATIONS.md"):
        path = REPO_ROOT / relative
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if "Authorization: Bearer" in line or "authorization: bearer" in line:
                offenders.append(f"{relative}:{number}: {line.strip()}")
    assert not offenders, offenders
