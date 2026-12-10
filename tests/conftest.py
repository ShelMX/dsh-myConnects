"""Общее для тестов: server/ и scripts/ импортируются как модули репозитория.

`pg_cluster` — настоящий временный Postgres в `tmp_path` для тестов, которым
нужен склад. Живая база не трогается: кластер поднимается на свободном порту и
умирает вместе с тестом. Если `psycopg2` или бинарей Postgres нет — skip, как
в `tests/test_approval_http.py`.
"""

from __future__ import annotations

import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT / "server", ROOT / "scripts"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))


@pytest.fixture(scope="module")
def pg_cluster(tmp_path_factory):
    """`dsn` живого временного кластера; схема уже применена."""
    psycopg2 = pytest.importorskip("psycopg2")
    import connctl

    initdb = shutil.which("initdb")
    postgres = shutil.which("postgres")
    if not initdb or not postgres:
        pytest.skip("нет initdb/postgres — тест склада требует Postgres")
    base = tmp_path_factory.mktemp("conn-pg")
    data = base / "data"
    subprocess.run(
        [initdb, "-D", str(data), "-U", "postgres", "--auth=trust", "-E", "UTF8", "--no-locale"],
        check=True, capture_output=True, text=True, timeout=60,
    )
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    process = subprocess.Popen(
        # Только TCP: путь unix-сокета в tmp_path pytest длиннее 103 байт.
        [postgres, "-D", str(data), "-p", str(port), "-c", "listen_addresses=127.0.0.1",
         "-c", "unix_socket_directories="],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
    )
    dsn = f"postgresql://postgres@127.0.0.1:{port}/postgres"
    try:
        for _ in range(150):
            if process.poll() is not None:
                stderr = process.stderr.read() if process.stderr else ""
                raise AssertionError(f"postgres завершился до готовности:\n{stderr}")
            try:
                probe = psycopg2.connect(dsn, connect_timeout=1)
            except psycopg2.Error:
                time.sleep(0.1)
                continue
            probe.close()
            break
        else:
            raise AssertionError("временный postgres не поднялся за 15 с")
        connection = psycopg2.connect(dsn)
        connection.autocommit = True
        with connection.cursor() as cur:
            schema = ROOT / "server" / "schema" / "conn.sql"
            for statement in connctl.split_sql(schema.read_text(encoding="utf-8")):
                if re.sub(r"--[^\n]*", "", statement).strip():
                    cur.execute(statement)
        connection.close()
        yield {"dsn": dsn}
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
