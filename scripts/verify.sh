#!/usr/bin/env bash
# Health, provider count, one live check, panel bundle present.
#
# Заголовок — `x-conn-token`: именно его ждёт `server/conn_api.py`, а не
# `Authorization: Bearer`. Ответ `/providers` разбирает `scripts/verify_probe.py`
# (объект `{"providers": [...]}`, а не len() объекта).
#
# `--local` — прогон на временном HOME и складе file. Пока склад file не
# реализован (шаг C4), команда честно отказывает, а не делает вид, что прошла.
set -euo pipefail
cd "$(dirname "$0")/.."
fail() { echo "FAIL $*" >&2; exit 1; }

PY="${CONN_PYTHON:-server/venv/bin/python}"
[[ -x "$PY" ]] || PY="python3"

if [[ "${1:-}" == "--local" ]]; then
  tmp="$(mktemp -d)"
  trap 'rm -rf "$tmp"' EXIT
  export HOME="$tmp"
  export CONN_HOME="$tmp/.dsh/conn"
  export CONN_STORE=file
  "$PY" server/connctl.py init || fail "--local: init склада file (шаг C4 ещё не сделан)"
  echo "OK: --local init прошёл"
  exit 0
fi

api="$("$PY" -c 'import sys; sys.path.insert(0, "server"); import config; print(f"http://127.0.0.1:{config.api_port()}")')" \
  || fail "server/config.py не читается: сломан conn.json или CONN_API_PORT"
token_file="$("$PY" -c 'import sys; sys.path.insert(0, "server"); import config; print(config.token_file())')" \
  || fail "server/config.py не читается: не удалось получить путь токена"

TOKEN="$(cat "$token_file" 2>/dev/null || true)"
[[ -n "$TOKEN" ]] || fail "нет $token_file — запустите connctl.py init"

# D7: заголовок через stdin-конфиг curl, а не argv — иначе токен виден в `ps`.
curl_auth() { printf 'header = "x-conn-token: %s"\n' "$TOKEN" | curl -K - "$@"; }

curl_auth -sf --max-time 10 "$api/health" >/dev/null \
  || fail "conn-api не отвечает на $api/health с заголовком x-conn-token (сервис лежит или токен чужой)"

payload="$(curl_auth -sf --max-time 10 "$api/providers")" \
  || fail "conn-api не отдал $api/providers (проверьте токен и сервис)"

count="$(printf '%s' "$payload" | "$PY" scripts/verify_probe.py providers)" \
  || fail "разбор ответа $api/providers: ожидался объект с списком providers"
echo "providers: $count"
[[ "$count" -gt 0 ]] || echo "предупреждение: каталог провайдеров пуст — нужен migrate (шаг C6)"

echo "== checks"
for ref in "$@"; do
  "$PY" server/connctl.py check "$ref" || fail "проверка $ref"
done

[[ -f panel/connectors-panel/client.js ]] || fail "нет клиента панели"
if command -v node >/dev/null 2>&1; then
  node --check panel/connectors-panel/client.js || fail "синтаксис client.js"
else
  echo "предупреждение: node нет — синтаксис client.js не проверен (панель работает без node)" >&2
fi

echo "OK: сервис жив, провайдеров $count"
