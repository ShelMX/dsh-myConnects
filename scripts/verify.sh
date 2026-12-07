#!/usr/bin/env bash
# Health, provider count, one live check, panel bundle present.
set -euo pipefail
cd "$(dirname "$0")/.."
fail() { echo "FAIL $*" >&2; exit 1; }

TOKEN="$(cat "$HOME/.dsh/conn/api-token" 2>/dev/null || true)"
[[ -n "$TOKEN" ]] || fail "нет ~/.dsh/conn/api-token — запустите connctl.py init"

curl -sf http://127.0.0.1:8010/health >/dev/null || fail "conn-api не отвечает на 8010"

count=$(curl -sf -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8010/providers   | python3 -c 'import json,sys;print(len(json.load(sys.stdin)))')
[[ "$count" -ge 10 ]] || fail "провайдеров $count, ожидалось >= 10"

echo "== checks"
for ref in "$@"; do
  server/venv/bin/python server/connctl.py check "$ref" || fail "проверка $ref"
done

[[ -f panel/connectors-panel/client.js ]] || fail "нет клиента панели"
node --check panel/connectors-panel/client.js || fail "синтаксис client.js"

echo "OK: сервис жив, провайдеров $count"
