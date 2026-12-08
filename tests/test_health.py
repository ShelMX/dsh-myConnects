"""D1/D4: `/health` без склада — 503 с телом, а не пустой ответ.

До этого теста `do_GET` вызывал `connctl.db()` до маршрута health: при
отсутствии DSN поток падал, и клиент получал `curl 52`/обрыв. Установщик
ждал 15 с и откатывался без причины. Теперь health сам проверяет склад.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "server" / "conn_api.py"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _env(home: Path, port: int) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("CONN_")}
    env["HOME"] = str(home)
    env["CONN_HOME"] = str(home / ".dsh" / "conn")
    env["CONN_API_PORT"] = str(port)
    env.pop("CONN_DSN", None)
    env.pop("CONN_SUPABASE_ENV", None)
    return env


def _start(home: Path, port: int) -> subprocess.Popen:
    # init создаёт ключ и токен даже без склада (порядок A1) и затем падает.
    subprocess.run(
        [sys.executable, "server/connctl.py", "init"],
        cwd=ROOT,
        env=_env(home, port),
        capture_output=True,
        text=True,
        timeout=30,
    )
    process = subprocess.Popen(
        [sys.executable, str(SERVER)],
        cwd=ROOT,
        env=_env(home, port),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    for _ in range(100):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                return process
        except OSError:
            time.sleep(0.05)
    process.kill()
    raise AssertionError("conn-api не поднялся")


def test_health_without_store_is_503_with_body(tmp_path):
    port = _free_port()
    home = tmp_path / "home"
    home.mkdir()
    process = _start(home, port)
    token = (home / ".dsh" / "conn" / "api-token").read_text(encoding="utf-8").strip()
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/health", headers={"x-conn-token": token}
    )
    try:
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(request, timeout=5)
        assert exc.value.code == 503
        body = json.loads(exc.value.read())
        assert body == {"ok": False, "store": "down"}
    finally:
        process.terminate()
        process.wait(timeout=5)
