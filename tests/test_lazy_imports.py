"""A3: connctl импортируется и подсказывает зависимость, а не падает стеком.

`psycopg2`, `cryptography` и `yaml` — необязательные для импорта модуля:
их наличие проверяется в момент вызова, а не при `import connctl`.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run(code: str, home: Path, **extra: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.update({"HOME": str(home), **extra})
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_import_without_psycopg2(tmp_path):
    """В venv тестов psycopg2 нет — импорт модуля обязан пройти."""
    result = _run("import sys; sys.path.insert(0, 'server'); import connctl", tmp_path)
    assert result.returncode == 0, result.stderr
    assert "Traceback" not in result.stderr


def test_help_without_optional_dependencies(tmp_path):
    env = dict(os.environ, HOME=str(tmp_path))
    result = subprocess.run(
        [sys.executable, "server/connctl.py", "--help"],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert "Traceback" not in result.stderr


def test_db_without_psycopg2_is_one_line(tmp_path):
    code = """
import builtins, sys
real_import = builtins.__import__
def blocked(name, *args, **kwargs):
    if name == "psycopg2" or name.startswith("psycopg2."):
        raise ModuleNotFoundError("No module named 'psycopg2'")
    return real_import(name, *args, **kwargs)
builtins.__import__ = blocked
sys.path.insert(0, "server")
import connctl
connctl.db()
"""
    result = _run(code, tmp_path, CONN_DSN="postgresql://user@127.0.0.1:5432/db")
    assert result.returncode != 0
    assert "нужен psycopg2" in result.stderr
    assert "Traceback" not in result.stderr


def test_encrypt_without_cryptography_is_one_line(tmp_path):
    """cryptography блокируется в подпроцессе: сообщение — строка, не стек."""
    code = """
import builtins, sys
real_import = builtins.__import__
def blocked(name, *args, **kwargs):
    if name == "cryptography" or name.startswith("cryptography."):
        raise ModuleNotFoundError("No module named 'cryptography'")
    return real_import(name, *args, **kwargs)
builtins.__import__ = blocked
sys.path.insert(0, "server")
import connctl
try:
    connctl.encrypt("x")
except SystemExit as exc:
    message = str(exc)
    print(message)
    sys.exit(0 if "нужен cryptography" in message else 2)
sys.exit(3)
"""
    result = _run(code, tmp_path)
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert "Traceback" not in result.stderr


def test_cli_without_psycopg2_has_no_traceback(tmp_path):
    code = """
import builtins, runpy, sys
real_import = builtins.__import__
def blocked(name, *args, **kwargs):
    if name == "psycopg2" or name.startswith("psycopg2."):
        raise ModuleNotFoundError("No module named 'psycopg2'")
    return real_import(name, *args, **kwargs)
builtins.__import__ = blocked
sys.path.insert(0, "server")
sys.argv = ["connctl.py", "providers"]
runpy.run_path("server/connctl.py", run_name="__main__")
"""
    result = _run(code, tmp_path, CONN_DSN="postgresql://user@127.0.0.1:5432/db")
    output = result.stdout + result.stderr
    assert result.returncode != 0
    assert "нужен psycopg2" in output
    assert "Traceback" not in output


def test_secret_checks_cryptography_before_store(monkeypatch):
    """DoD A3: `connctl.py secret` без cryptography говорит «нужен cryptography», не стек.

    Проверка идёт до `db()`: иначе первым всплыл бы psycopg2 или отсутствие DSN.
    """
    import pytest
    import connctl

    def blocked():
        raise SystemExit("нужен cryptography — установите cryptography (шифрование секретов)")

    monkeypatch.setattr(connctl, "_aesgcm", blocked)
    monkeypatch.setattr(sys, "argv", ["connctl", "secret", "max:main", "MAX_TOKEN"])
    with pytest.raises(SystemExit) as exc:
        connctl.main()
    assert "нужен cryptography" in str(exc.value)
