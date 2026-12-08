#!/usr/bin/env bash
# Create the venv, install deps, install the systemd unit and link the panel.
set -euo pipefail
cd "$(dirname "$0")/.."

if [[ ! -f server/connctl.py ]]; then echo "нет server/connctl.py" >&2; exit 2; fi

echo "== venv"
python3 -m venv server/venv
server/venv/bin/pip -q install --upgrade pip
server/venv/bin/pip -q install cryptography 'psycopg[binary]'

echo "== key + catalogue"
server/venv/bin/python server/connctl.py init

echo "== systemd"
mkdir -p ~/.config/systemd/user
ROOT="$(pwd)"
sed "s|@APP_ROOT@|$ROOT|g" server/conn-api.service > ~/.config/systemd/user/dsh-conn.service
systemctl --user daemon-reload
systemctl --user enable --now dsh-conn

echo "== panel"
dsh plugin --profile web add ./panel/connectors-panel

echo "== done: проверьте ./scripts/verify.sh"
