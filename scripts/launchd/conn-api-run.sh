#!/usr/bin/env bash
# Обёртка LaunchAgent для conn-api.
#
# Если сервис уже отвечает на /health (например, запущен руками или это
# переустановка), выходим с 0: KeepAlive.SuccessfulExit=false не перезапускает
# успешный выход, поэтому цикла рестартов каждые 10 секунд нет.
set -u

CONN_HOME="${CONN_HOME:-$HOME/.dsh/conn}"
PORT="${CONN_API_PORT:-8010}"
TOKEN_FILE="$CONN_HOME/api-token"

if [[ -r "$TOKEN_FILE" ]]; then
  TOKEN="$(cat "$TOKEN_FILE" 2>/dev/null || true)"
  if [[ -n "$TOKEN" ]] \
    && curl -sf -m 2 -H "x-conn-token: $TOKEN" "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then
    echo "conn-api уже отвечает на 127.0.0.1:$PORT/health — выхожу без рестарта"
    exit 0
  fi
fi

exec "$CONN_HOME/venv/bin/python" "$CONN_HOME/app/server/conn_api.py"
