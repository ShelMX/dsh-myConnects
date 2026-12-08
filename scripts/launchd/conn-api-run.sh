#!/usr/bin/env bash
# Обёртка LaunchAgent для conn-api.
#
# Если сервис уже отвечает на /health (например, запущен руками или это
# переустановка), выходим с 0: KeepAlive.SuccessfulExit=false не перезапускает
# успешный выход, поэтому цикла рестартов каждые 10 секунд нет.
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
PORT="${CONN_API_PORT:-8010}"
TOKEN_FILE="$CONN_HOME/api-token"

if [[ -r "$TOKEN_FILE" ]]; then
  TOKEN="$(cat "$TOKEN_FILE" 2>/dev/null || true)"
  if [[ -n "$TOKEN" ]]; then
    # R1: 503 — это живой процесс с мёртвым складом, а не «запусти второй».
    CODE="$(printf 'header = "x-conn-token: %s"\n' "$TOKEN" \
      | curl -s -o /dev/null -w '%{http_code}' -K - -m 2 \
        "http://127.0.0.1:$PORT/health" 2>/dev/null || true)"
    case "$CODE" in
      200)
        echo "conn-api уже отвечает на 127.0.0.1:$PORT/health — выхожу без рестарта"
        exit 0
        ;;
      503)
        echo "conn-api жив, но /health отдаёт 503 (склад недоступен) — выхожу без рестарта"
        exit 0
        ;;
    esac
  fi
fi

# R1: порт занят, а /health не ответил — вероятно, служба уже поднята
# (или отвечает не на наш токен). Второй экземпляр получил бы EADDRINUSE.
if (exec 3<>"/dev/tcp/127.0.0.1/$PORT") 2>/dev/null; then
  echo "conn-api: порт 127.0.0.1:$PORT занят, вероятно уже запущено — выхожу без рестарта"
  exit 0
fi

exec "$CONN_HOME/venv/bin/python" "$CONN_HOME/app/server/conn_api.py"
