"""MAX `POST /answers`: `callback_id` — query-параметр, а не поле тела.

Живой дефект: `run_max_answer_callback` клал id в JSON-тело, и MAX на каждое
нажатие кнопки отвечал `400 proto.payload: Missing required parameter:
callback_id`. Тест поднимает фейковый HTTP-сервер вместо `platform-api2.max.ru`
и проверяет реальный `max_call`: где оказался id, что попало в тело и что при
пустом id запроса нет вовсе.
"""

from __future__ import annotations

import json
import socket
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import connctl  # noqa: E402  (conftest добавляет server/ в sys.path)

CALLBACK_ID = "cb-" + "a" * 113  # 116 символов, как приходит от MAX


class Recorder(BaseHTTPRequestHandler):
    """Запоминает запрос и отвечает заданным кодом/телом."""

    protocol_version = "HTTP/1.1"
    requests: list[dict] = []
    response: tuple[int, dict] = (200, {"success": True})

    def log_message(self, fmt, *args):  # тишина в выводе тестов
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        type(self).requests.append({
            "path": self.path,
            "body": json.loads(raw) if raw else None,
            "headers": dict(self.headers),
        })
        code, payload = type(self).response
        data = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def max_api(monkeypatch):
    port = _free_port()
    server = ThreadingHTTPServer(("127.0.0.1", port), Recorder)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setattr(connctl, "MAX_BASE_PRIMARY", f"http://127.0.0.1:{port}")
    monkeypatch.setattr(connctl, "ssl_context", lambda *args, **kwargs: None)
    Recorder.requests = []
    Recorder.response = (200, {"success": True})
    try:
        yield Recorder
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _query(request: dict) -> dict:
    return urllib.parse.parse_qs(urllib.parse.urlsplit(request["path"]).query)


def test_callback_id_is_query_and_not_in_body(max_api):
    ok, text = connctl.run_max_answer_callback(
        {"BOT_TOKEN": "token"}, {"callback_id": CALLBACK_ID, "notification": "Готово"})

    assert ok is True, text
    assert len(max_api.requests) == 1
    request = max_api.requests[0]
    assert urllib.parse.urlsplit(request["path"]).path == "/answers"
    assert _query(request) == {"callback_id": [CALLBACK_ID]}
    # notification из старого контракта в теле не остаётся: MAX его не принимает.
    assert request["body"] == {}
    assert "callback_id" not in request["body"]


def test_message_is_forwarded_and_only_known_fields(max_api):
    message = {"text": "обновлённое сообщение", "attachments": []}
    ok, text = connctl.run_max_answer_callback(
        {"BOT_TOKEN": "token"}, {"callback_id": CALLBACK_ID, "message": message,
                                "notification": "тост"})

    assert ok is True, text
    body = max_api.requests[0]["body"]
    assert body == {"message": message}
    assert set(body) <= {"message", "notify", "format"}
    assert _query(max_api.requests[0]) == {"callback_id": [CALLBACK_ID]}


def test_notify_and_format_are_known_body_fields(max_api):
    ok, _ = connctl.run_max_answer_callback(
        {"BOT_TOKEN": "token"},
        {"callback_id": CALLBACK_ID, "notify": False, "format": "markdown"})

    assert ok is True
    assert max_api.requests[0]["body"] == {"notify": False, "format": "markdown"}


@pytest.mark.parametrize("params", [
    {},
    {"callback_id": ""},
    {"callback_id": "   "},
    {"callback_id": 123},
    {"callback_id": None},
])
def test_bad_callback_id_is_refused_before_http(max_api, params):
    with pytest.raises(SystemExit) as exc:
        connctl.run_max_answer_callback({"BOT_TOKEN": "token"}, params)
    assert str(exc.value).strip()
    assert max_api.requests == [], "MAX не должен вызываться с пустым/нестроковым id"


def test_success_200_is_ok_true(max_api):
    max_api.response = (200, {"success": True})
    ok, text = connctl.run_max_answer_callback(
        {"BOT_TOKEN": "token"}, {"callback_id": CALLBACK_ID})
    assert ok is True
    assert text.startswith("max 200:")


def test_error_400_is_ok_false(max_api):
    max_api.response = (400, {"code": "proto.payload",
                              "message": "Missing required parameter: callback_id"})
    ok, text = connctl.run_max_answer_callback(
        {"BOT_TOKEN": "token"}, {"callback_id": CALLBACK_ID})
    assert ok is False
    assert "max 400:" in text
