#!/usr/bin/env bash
# Обёртка LaunchAgent для conn-mcp.
#
# /health у MCP публичный (`{"ok": true, "tools": N}`). Если сервис уже отвечает,
# выходим с 0: KeepAlive.SuccessfulExit=false не перезапускает успешный выход.
set -u

CONN_HOME="${CONN_HOME:-$HOME/.dsh/conn}"
# DSN или путь к .env Supabase: файл 0600 рядом с ключом, а не значение в plist.
ENV_FILE="${CONN_ENV_FILE:-$CONN_HOME/conn.env}"
if [[ -r "$ENV_FILE" ]]; then
  set -a
  # shellcheck disable=SC1090
  . "$ENV_FILE"
  set +a
fi
PORT="${CONN_MCP_PORT:-8090}"

if curl -sf -m 2 "http://127.0.0.1:$PORT/health" 2>/dev/null | grep -q '"tools"'; then
  echo "conn-mcp уже отвечает на 127.0.0.1:$PORT/health — выхожу без рестарта"
  exit 0
fi

exec "$CONN_HOME/venv/bin/python" "$CONN_HOME/app/server/mcp_server.py"
