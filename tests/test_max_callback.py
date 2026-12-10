"""MAX: `answer_callback` и разбор ответа `success:false` при HTTP 200.

Два живых дефекта. Первый: `run_max_answer_callback` клал `callback_id` в
JSON-тело, и MAX на каждое нажатие отвечал `400 proto.payload: Missing required
parameter: callback_id`. Второй: все `run_max_*` считали успех как
`200 <= code < 300`, хотя MAX умеет отдавать ошибку с HTTP 200 и
`{"success": false}` — коннектор говорил «ок», когда операция не выполнена.

Тест поднимает фейковый HTTP-сервер вместо `platform-api2.max.ru` и проверяет
реальный `max_call`: query/тело callback-ответа и разбор `success` у нескольких
операций.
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

    def _record(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        type(self).requests.append({
            "method": self.command,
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

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = _record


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


# --- 0.11.1: MAX отдаёт ошибку с HTTP 200 -------------------------------------

MAX_FAILURE = {"success": False, "code": "chat.denied", "message": "Invalid chatId: 0"}

OPERATIONS = [
    ("send_message", connctl.run_max_send_message, {"chat_id": 1, "text": "привет"}),
    ("edit_message", connctl.run_max_edit_message, {"message_id": "mid.x", "text": "привет"}),
    ("delete_message", connctl.run_max_delete_message, {"message_id": "mid.x"}),
    ("get_updates", connctl.run_max_get_updates, {"timeout": 1, "limit": 5}),
]


@pytest.mark.parametrize("name,fn,params", OPERATIONS, ids=[item[0] for item in OPERATIONS])
def test_http_200_success_false_is_failure(max_api, name, fn, params):
    max_api.response = (200, MAX_FAILURE)
    ok, text = fn({"BOT_TOKEN": "token"}, params)

    assert ok is False, f"{name} объявил успех на success:false"
    assert "max 200" in text
    assert "chat.denied" in text
    assert "Invalid chatId: 0" in text


@pytest.mark.parametrize("name,fn,params", OPERATIONS, ids=[item[0] for item in OPERATIONS])
def test_http_200_without_success_is_still_success(max_api, name, fn, params):
    # get_updates/get_me и прочие успешные ответы поля success не несут.
    max_api.response = (200, {"message": {"mid": "mid.x"}})
    result = fn({"BOT_TOKEN": "token"}, params)

    assert result[0] is True, f"{name} сломал нормальный путь без поля success"


@pytest.mark.parametrize("code", [400, 500])
def test_http_error_status_is_failure(max_api, code):
    max_api.response = (code, {"code": "proto.payload", "message": "bad request"})
    ok, text = connctl.run_max_delete_message({"BOT_TOKEN": "token"}, {"message_id": "mid.x"})

    assert ok is False
    assert f"max {code}" in text
    assert "proto.payload" in text


def test_get_updates_success_false_is_not_zero_events(max_api):
    max_api.response = (200, {"success": False, "code": "updates.denied",
                              "message": "updates unavailable"})
    result = connctl.run_max_get_updates({"BOT_TOKEN": "token"}, {"timeout": 1})

    assert result[0] is False
    assert len(result) == 2, "при ошибке не отдаём фальшивый raw с нулём событий"
    assert "0 событий" not in result[1]
    assert "updates.denied" in result[1]


def test_live_reproduction_edit_message_invalid_chat(max_api):
    """Точный запрос с macOS: MAX ответил 200, а в теле success:false."""
    max_api.response = (200, {"success": False, "message": "Invalid chatId: 0",
                              "code": "chat.denied"})
    ok, text = connctl.run_max_edit_message(
        {"BOT_TOKEN": "token"},
        {"message_id": "mid.00000000000000000000000000000000",
         "text": "проверка", "attachments": "[]"})

    assert ok is False
    assert text == "max 200: chat.denied — Invalid chatId: 0"
