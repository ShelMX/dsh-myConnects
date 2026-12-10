"""A6: `verify.sh` больше не врёт — заголовок, разбор `providers`, без Ubuntu-путей.

Разбор ответа вынесен в `scripts/verify_probe.py`, потому что bash-конвейер
(`len()` объекта вместо списка) и был дефектом: тест держит и разбор, и сам bash.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import verify_probe

REPO_ROOT = Path(__file__).resolve().parents[1]
VERIFY = REPO_ROOT / "scripts" / "verify.sh"


# ------------------------------------------------------------------ разбор


def test_parse_object_with_providers():
    payload = json.dumps({"providers": [{"code": "a"}, {"code": "b"}, {"code": "c"}]})
    assert len(verify_probe.parse_providers(payload)) == 3


def test_parse_bare_list():
    assert len(verify_probe.parse_providers('[{"code": "a"}, {"code": "b"}]')) == 2


def test_parse_empty_list_is_zero_not_error():
    assert verify_probe.parse_providers('{"providers": []}') == []


def test_parse_object_without_providers_is_an_error():
    with pytest.raises(ValueError) as exc:
        verify_probe.parse_providers('{"ok": true}')
    assert "providers" in str(exc.value)


def test_parse_non_list_providers_is_an_error():
    with pytest.raises(ValueError) as exc:
        verify_probe.parse_providers('{"providers": 3}')
    assert "providers" in str(exc.value)


def test_parse_garbage_is_an_error():
    with pytest.raises(ValueError) as exc:
        verify_probe.parse_providers("<html>not json</html>")
    assert "JSON" in str(exc.value)


def test_cli_prints_count_from_stdin():
    payload = json.dumps({"providers": [{"code": "a"}, {"code": "b"}]})
    result = subprocess.run(
        ["python3", str(REPO_ROOT / "scripts" / "verify_probe.py"), "providers"],
        input=payload,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "2"


def test_cli_failure_is_one_line_and_no_traceback():
    result = subprocess.run(
        ["python3", str(REPO_ROOT / "scripts" / "verify_probe.py"), "providers"],
        input="{}",
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "FAIL" in result.stderr
    assert "Traceback" not in result.stderr


# --------------------------------------------------------------- verify.sh


class _Handler(BaseHTTPRequestHandler):
    expected_token = "secret-token"

    def do_GET(self):  # noqa: N802 — имя задаёт http.server
        if self.headers.get("x-conn-token") != self.expected_token:
            body = b'{"error": "forbidden"}'
            self.send_response(403)
        elif self.path == "/health":
            body = json.dumps({"ok": True}).encode()
            self.send_response(200)
        elif self.path == "/providers":
            body = json.dumps({"providers": [{"code": "a"}, {"code": "b"}, {"code": "c"}]}).encode()
            self.send_response(200)
        else:
            body = b'{"error": "not found"}'
            self.send_response(404)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # тишина в выводе теста
        pass


@pytest.fixture
def stub_api():
    handler = type("StubHandler", (_Handler,), {"expected_token": "secret-token"})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _home(tmp_path: Path, token: str | None) -> Path:
    home = tmp_path / "home"
    conn_home = home / ".dsh" / "conn"
    conn_home.mkdir(parents=True)
    if token is not None:
        (conn_home / "api-token").write_text(token, encoding="utf-8")
    return home


def _run(home: Path, port: int, *args):
    env = {
        "HOME": str(home),
        "CONN_HOME": str(home / ".dsh" / "conn"),
        "CONN_API_PORT": str(port),
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
    }
    return subprocess.run(
        ["bash", str(VERIFY), *args],
        capture_output=True,
        text=True,
        env=env,
        cwd=str(REPO_ROOT),
    )


def test_verify_passes_with_correct_header_and_list_parsing(tmp_path, stub_api):
    home = _home(tmp_path, "secret-token")
    result = _run(home, stub_api)
    assert result.returncode == 0, result.stderr
    assert "providers: 3" in result.stdout
    assert "OK" in result.stdout


def test_verify_fails_loudly_when_header_is_wrong(tmp_path, stub_api):
    home = _home(tmp_path, "другой-токен")
    result = _run(home, stub_api)
    assert result.returncode != 0
    assert "FAIL" in result.stderr
    assert "Traceback" not in result.stderr
    assert "OK" not in result.stdout


def test_verify_fails_when_api_is_down(tmp_path):
    home = _home(tmp_path, "secret-token")
    port = _free_port()
    result = _run(home, port)
    assert result.returncode != 0
    assert "FAIL" in result.stderr
    assert "conn-api" in result.stderr
    assert "Traceback" not in result.stderr


def test_verify_fails_without_token_file(tmp_path, stub_api):
    home = _home(tmp_path, None)
    result = _run(home, stub_api)
    assert result.returncode != 0
    assert "api-token" in result.stderr
    assert "FAIL" in result.stderr


def test_verify_local_uses_temp_home_and_refuses_honestly(tmp_path):
    """Склад `file` появится в C4: до тех пор `--local` обязан отказать, а не соврать."""
    home = _home(tmp_path, None)
    result = _run(home, 8010, "--local")
    assert result.returncode != 0
    assert "C4" in result.stderr
    assert "Traceback" not in result.stderr


def test_verify_has_no_ubuntu_paths_and_no_bearer_code():
    text = VERIFY.read_text(encoding="utf-8")
    assert "/home/" + "user" not in text
    code = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
    assert not any("Authorization: Bearer" in line for line in code)
