#!/usr/bin/env bash
# Установка коннектора на macOS (LaunchAgents) или Linux (systemd --user).
#
# Раскладка (одна и та же на обеих ОС):
#   $PREFIX/app-v<версия>/   код (атомарная замена)
#   $PREFIX/app              симлинк на текущую версию
#   $PREFIX/venv             зависимости (cryptography, PyYAML; psycopg2-binary для pg)
#   $PREFIX/conn.json        порты и склад, если файла ещё нет
#   $PREFIX/api-token        создаёт connctl.py init; повторная установка НЕ меняет
#   $PREFIX/master.key       создаёт connctl.py init; повторная установка НЕ меняет
#
# macOS: ~/Library/LaunchAgents/ru.local.dsh-conn-{api,mcp}.plist,
#        логи ~/Library/Logs/dsh-conn/.
# Linux: ~/.config/systemd/user/dsh-conn.service, логи $PREFIX/logs/.
#
# --dry-run ничего не создаёт. Реальная установка требует достижимый Postgres:
# склад file появится только на шаге C4, без него connctl.py init/check не работают.
set -euo pipefail

SOURCE="$(cd "$(dirname "$0")/.." && pwd -P)"
OS="$(uname -s)"
PREFIX="${CONN_HOME:-$HOME/.dsh/conn}"
PROFILE=""
DRY_RUN=0
ROLLBACK=0
PYTHON="${PYTHON:-python3}"

usage() {
  cat <<EOF
usage: scripts/install.sh [--dry-run] [--prefix DIR] [--profile NAME]

  --dry-run   показать шаги и пути, ничего не менять
  --prefix    каталог установки (по умолчанию \$CONN_HOME или ~/.dsh/conn)
  --profile   профиль DSH для панели (Darwin: desktop, Linux: web)
  --rollback  вернуть симлинк app на предыдущую установку (app.prev)
EOF
}

fail() {
  echo "FAIL $*" >&2
  exit 1
}

while (($#)); do
  case "$1" in
    --dry-run) DRY_RUN=1 ;;
    --prefix)
      [[ $# -ge 2 ]] || fail "у --prefix нет значения"
      PREFIX="$2"
      shift
      ;;
    --prefix=*) PREFIX="${1#*=}" ;;
    --profile)
      [[ $# -ge 2 ]] || fail "у --profile нет значения"
      PROFILE="$2"
      shift
      ;;
    --profile=*) PROFILE="${1#*=}" ;;
    --rollback) ROLLBACK=1 ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; echo "FAIL неизвестный флаг: $1" >&2; exit 2 ;;
  esac
  shift
done

[[ "$OS" == "Darwin" || "$OS" == "Linux" ]] || fail "поддерживаются Darwin и Linux, а не $OS"
[[ "$PREFIX" == /* ]] || fail "--prefix должен быть абсолютным путём: $PREFIX"
PREFIX="${PREFIX%/}"
[[ -n "$PREFIX" && "$PREFIX" != "/" ]] || fail "нельзя ставить в корень: $PREFIX"
if [[ -z "$PROFILE" ]]; then
  if [[ "$OS" == "Darwin" ]]; then PROFILE=desktop; else PROFILE=web; fi
fi

if ((ROLLBACK)); then
  if [[ -L "$PREFIX/app.prev" ]]; then
    target="$(readlink "$PREFIX/app.prev")"
  elif [[ -f "$PREFIX/app.prev" ]]; then
    target="$(cat "$PREFIX/app.prev")"
  else
    fail "нет $PREFIX/app.prev — откатывать некуда"
  fi
  [[ -d "$target" ]] || fail "app.prev указывает на отсутствующий $target"
  current="$(readlink "$PREFIX/app" 2>/dev/null || true)"
  [[ "$target" != "$current" ]] \
    || fail "откатываться некуда: предыдущая версия совпадает с текущей ($target)"
  ln -sfn "$target" "$PREFIX/app" || fail "не удалось вернуть симлинк $PREFIX/app"
  echo "rollback: $PREFIX/app -> $target (службу перезапустите вручную)"
  exit 0
fi

command -v "$PYTHON" >/dev/null 2>&1 || fail "нет $PYTHON — нужен Python 3.12+"
"$PYTHON" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)' \
  || fail "нужен Python >= 3.12 (сейчас $("$PYTHON" --version 2>&1))"

# ------------------------------------------------------------------ раскладка

if [[ "$OS" == "Darwin" ]]; then
  PLIST_DIR="$HOME/Library/LaunchAgents"
  LOG_DIR="$HOME/Library/Logs/dsh-conn"
  API_LABEL="ru.local.dsh-conn-api"
  MCP_LABEL="ru.local.dsh-conn-mcp"
  API_PLIST="$PLIST_DIR/$API_LABEL.plist"
  MCP_PLIST="$PLIST_DIR/$MCP_LABEL.plist"
  UNIT=""
else
  UNIT_DIR="$HOME/.config/systemd/user"
  UNIT="$UNIT_DIR/dsh-conn.service"
  MCP_UNIT="$UNIT_DIR/dsh-conn-mcp.service"
  LOG_DIR="$PREFIX/logs"
  API_LABEL=""
  MCP_LABEL=""
  API_PLIST=""
  MCP_PLIST=""
fi

cfg() {
  local out
  if ! out="$(PYTHONPATH="$SOURCE/server" CONN_HOME="$PREFIX" "$PYTHON" -c "import config; print(config.$1())" 2>&1)"; then
    fail "server/config.py: ${out%%$'\n'*}"
  fi
  printf '%s' "$out"
}

STORE="$(cfg store)"
API_PORT="$(cfg api_port)"
MCP_PORT="$(cfg mcp_port)"
[[ "$API_PORT" != "$MCP_PORT" ]] || fail "CONN_API_PORT и CONN_MCP_PORT совпадают ($API_PORT)"

version_dir_name() {
  local version=""
  if command -v git >/dev/null 2>&1; then
    version="$(git -C "$SOURCE" describe --tags --always 2>/dev/null || true)"
  fi
  if [[ -z "$version" && -f "$SOURCE/panel/connectors-panel/package.json" ]]; then
    version="$("$PYTHON" -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"])' \
      "$SOURCE/panel/connectors-panel/package.json" 2>/dev/null || true)"
  fi
  [[ -n "$version" ]] || version="dev"
  version="${version#v}"
  printf '%s' "$version" | tr -c 'A-Za-z0-9._-' '-'
}

VERSION="$(version_dir_name)"
APP_DIR="$PREFIX/app-v$VERSION"
VENV="$PREFIX/venv"
CONN_JSON="$PREFIX/conn.json"
CONN_ENV="$PREFIX/conn.env"
LEGACY_SUPABASE_ENV="$HOME/supabase-docker/supabase/docker/.env"

# --------------------------------------------------------------- dry-run

if ((DRY_RUN)); then
  echo "== план установки (dry-run), изменений не будет"
  echo "os: $OS"
  echo "prefix: $PREFIX"
  echo "code: $APP_DIR (симлинк $PREFIX/app)"
  echo "venv: $VENV"
  echo "store: $STORE"
  echo "env: $CONN_ENV (0600: CONN_DSN или CONN_SUPABASE_ENV)"
  if [[ -n "${CONN_DSN:-}" ]]; then
    echo "dsn: задан (CONN_DSN)"
  elif [[ -n "${CONN_SUPABASE_ENV:-}" ]]; then
    echo "dsn: задан (CONN_SUPABASE_ENV)"
  elif [[ -f "$LEGACY_SUPABASE_ENV" ]]; then
    echo "dsn: задан (легаси: $LEGACY_SUPABASE_ENV)"
  else
    echo "dsn: НЕ задан — реальная установка откажет, пока нет Postgres"
  fi
  if [[ "$STORE" == "file" ]]; then
    echo "store file: не реализован до C4 — реальная установка откажет"
  fi
  echo "[1/8] проверки: python3, склад, порты"
  echo "[2/8] каталог $PREFIX (0700), conn.json"
  echo "[3/8] venv и зависимости (cryptography, PyYAML$(if [[ "$STORE" == "postgres" ]]; then printf ', psycopg2-binary'; fi))"
  echo "[4/8] атомарная копия кода в $APP_DIR + симлинк $PREFIX/app"
  echo "[5/8] connctl.py init (ключ и токен не перезаписываются)"
  if [[ "$OS" == "Darwin" ]]; then
    echo "[6/8] логи $LOG_DIR, plist'ы, launchctl bootout/bootstrap"
    echo "[7/8] панель: dsh plugin --profile $PROFILE add (fallback для CLI 0.1.x)"
    echo "plist: $API_PLIST"
    echo "plist: $MCP_PLIST"
  else
    echo "[6/8] логи $LOG_DIR, systemd --user dsh-conn.service и dsh-conn-mcp.service"
    echo "[7/8] панель: dsh plugin --profile $PROFILE add (fallback для CLI 0.1.x)"
    echo "unit: $UNIT"
    echo "unit: $MCP_UNIT"
  fi
  echo "[8/8] scripts/verify.sh"
  exit 0
fi

# ------------------------------------------------------------ предпроверки

# D3: установка до A2 сама читала этот файл. Если DSN не задан, читаем его снова,
# одной функцией совместимости: иначе `git pull + restart` теряет склад.
if [[ -z "${CONN_DSN:-}" && -z "${CONN_SUPABASE_ENV:-}" && -f "$LEGACY_SUPABASE_ENV" ]]; then
  export CONN_SUPABASE_ENV="$LEGACY_SUPABASE_ENV"
  echo "использую легаси-путь: $LEGACY_SUPABASE_ENV" >&2
fi

[[ "$STORE" == "postgres" ]] \
  || fail "склад $STORE ещё не реализован (шаг C4): фазе A нужен Postgres, задайте CONN_DSN"
if [[ -z "${CONN_DSN:-}" && -z "${CONN_SUPABASE_ENV:-}" ]]; then
  fail "нет CONN_DSN: задайте CONN_DSN (postgresql://…) или CONN_SUPABASE_ENV (файл .env Supabase-стека с POSTGRES_PASSWORD)"
fi
if [[ -n "${CONN_DSN:-}" && "$CONN_DSN" == *$'\n'* ]]; then
  fail "CONN_DSN содержит перевод строки — так нельзя записать conn.env"
fi
command -v curl >/dev/null 2>&1 || fail "нет curl — он нужен установщику и обёрткам launchd"

port_busy() {
  "$PYTHON" - "$1" <<'PY'
import socket, sys
sock = socket.socket()
sock.settimeout(0.3)
try:
    sock.connect(("127.0.0.1", int(sys.argv[1])))
except OSError:
    raise SystemExit(1)
finally:
    sock.close()
raise SystemExit(0)
PY
}

HEALTH_503=""
health_api() {
  local token="" answer="" code=""
  [[ -r "$PREFIX/api-token" ]] && token="$(cat "$PREFIX/api-token" 2>/dev/null || true)"
  [[ -n "$token" ]] || return 1
  answer="$(printf 'header = "x-conn-token: %s"\n' "$token" \
    | curl -sS -K - -m 2 -w $'\n%{http_code}' "http://127.0.0.1:$API_PORT/health" 2>/dev/null)" || return 1
  code="${answer##*$'\n'}"
  if [[ "$code" == "200" ]]; then
    return 0
  fi
  if [[ "$code" == "503" ]]; then
    HEALTH_503="${answer%$'\n'*}"
    return 2
  fi
  return 1
}

health_mcp() {
  curl -sf -m 2 "http://127.0.0.1:$MCP_PORT/health" 2>/dev/null | grep -q '"tools"'
}

if port_busy "$API_PORT"; then
  if health_api; then rc=0; else rc=$?; fi
  if ((rc == 2)); then
    fail "conn-api на $API_PORT отвечает 503 store down ($HEALTH_503) — проверьте CONN_DSN/склад"
  elif ((rc != 0)); then
    fail "порт $API_PORT занят: /health с токеном не отвечает; остановите чужой процесс или задайте CONN_API_PORT"
  fi
fi
if port_busy "$MCP_PORT" && ! health_mcp; then
  fail "порт $MCP_PORT занят: это не conn-mcp; остановите чужой процесс или задайте CONN_MCP_PORT"
fi

# ------------------------------------------------------------ каталог и venv

if [[ ! -d "$PREFIX" ]]; then
  mkdir -p "$PREFIX" 2>/dev/null || fail "не удалось создать $PREFIX"
  chmod 700 "$PREFIX" 2>/dev/null || true
fi

# N1: маркер владельца. uninstall --purge удаляет только каталог с этим
# файлом — `$PREFIX/..` (= `~/.dsh`) и чужие пути получают отказ.
MARKER="$PREFIX/.installed-by-dsh-conn"
if [[ ! -f "$MARKER" ]]; then
  printf 'dsh-conn installer\n' > "$MARKER" 2>/dev/null || fail "не удалось записать маркер $MARKER"
  chmod 600 "$MARKER"
fi

# D1/D3: сервис получает DSN из файла 0600, а не из plist/юнита. Если нового
# источника нет, существующий conn.env не трогаем — это путь обновления
# уже установленного экземпляра.
write_conn_env() {
  local tmp="$CONN_ENV.tmp.$$"
  if [[ -n "${CONN_DSN:-}" ]]; then
    printf 'CONN_DSN=%s\n' "$CONN_DSN" > "$tmp"
  elif [[ -n "${CONN_SUPABASE_ENV:-}" ]]; then
    printf 'CONN_SUPABASE_ENV=%s\n' "$CONN_SUPABASE_ENV" > "$tmp"
  else
    rm -f "$tmp"
    return 0
  fi
  chmod 600 "$tmp"
  mv "$tmp" "$CONN_ENV" || fail "не удалось записать $CONN_ENV"
}
write_conn_env

if [[ ! -d "$LOG_DIR" ]]; then
  mkdir -p "$LOG_DIR" 2>/dev/null || fail "не удалось создать $LOG_DIR"
  chmod 700 "$LOG_DIR" 2>/dev/null || true
fi

if [[ ! -f "$CONN_JSON" ]]; then
  printf '{\n  "apiPort": %s,\n  "mcpPort": %s,\n  "store": "%s"\n}\n' \
    "$API_PORT" "$MCP_PORT" "$STORE" > "$CONN_JSON"
  chmod 600 "$CONN_JSON"
fi

if [[ ! -x "$VENV/bin/python" ]]; then
  if ! err="$("$PYTHON" -m venv "$VENV" 2>&1)"; then
    fail "venv: ${err%%$'\n'*}"
  fi
fi
"$VENV/bin/python" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)' \
  || fail "venv $VENV собран на Python < 3.12 — удалите его и повторите"

PY_PREFIX="$VENV/bin/python"
need=()
"$PY_PREFIX" -c 'import cryptography' >/dev/null 2>&1 || need+=("cryptography")
"$PY_PREFIX" -c 'import yaml' >/dev/null 2>&1 || need+=("PyYAML")
if [[ "$STORE" == "postgres" ]]; then
  "$PY_PREFIX" -c 'import psycopg2' >/dev/null 2>&1 || need+=("psycopg2-binary")
fi
if ((${#need[@]})); then
  if ! err="$("$PY_PREFIX" -m pip install --quiet --upgrade "${need[@]}" 2>&1)"; then
    fail "pip install ${need[*]}: ${err##*$'\n'}"
  fi
fi

# Предпроверка склада до копирования кода: без неё launchd уйдёт в цикл.
if ! err="$(CONN_HOME="$PREFIX" PGCONNECT_TIMEOUT=5 "$PY_PREFIX" - "$SOURCE/server" <<'PY' 2>&1
import sys
sys.path.insert(0, sys.argv[1])
import connctl
connection = connctl.db()
cursor = connection.cursor()
cursor.execute("select 1")
cursor.fetchone()
connection.close()
PY
)"; then
  fail "предпроверка склада: ${err%%$'\n'*}"
fi

# ------------------------------------------------------------- копия кода

TMP_APP=""
cleanup() {
  if [[ -n "${TMP_APP:-}" ]]; then
    rm -rf "$TMP_APP"
  fi
}
trap cleanup EXIT

TMP_APP="$PREFIX/.app-v$VERSION.tmp.$$"
mkdir -p "$TMP_APP"
if ! err="$( { tar -C "$SOURCE" -cf - \
    --exclude='server/venv' --exclude='__pycache__' --exclude='*.pyc' --exclude='.DS_Store' \
    server scripts panel manifests | tar -C "$TMP_APP" -xf -; } 2>&1 )"; then
  fail "копирование кода: ${err%%$'\n'*}"
fi
chmod 755 "$TMP_APP/scripts/"*.sh "$TMP_APP/scripts/launchd/"*.sh 2>/dev/null || true

if ! err="$(CONN_HOME="$PREFIX" "$PY_PREFIX" "$TMP_APP/server/connctl.py" init 2>&1)"; then
  fail "connctl.py init: ${err%%$'\n'*}"
fi
printf '%s\n' "$err"

PREV_APP=""
[[ -L "$PREFIX/app" ]] && PREV_APP="$(readlink "$PREFIX/app")"

OLD_APP=""
if [[ -e "$APP_DIR" || -L "$APP_DIR" ]]; then
  OLD_APP="$APP_DIR.old.$$"
  mv "$APP_DIR" "$OLD_APP" || fail "не удалось отложить старую $APP_DIR"
fi
if ! mv "$TMP_APP" "$APP_DIR"; then
  [[ -n "$OLD_APP" ]] && mv "$OLD_APP" "$APP_DIR"
  fail "не удалось переключить $APP_DIR"
fi
TMP_APP=""
[[ -n "$OLD_APP" ]] && rm -rf "$OLD_APP"

ln -sfn "$APP_DIR" "$PREFIX/app" || fail "не удалось обновить симлинк $PREFIX/app"
# D5: при переустановке той же версии PREV_APP == APP_DIR; не затираем более
# старый app.prev — иначе откат после такой переустановки становится no-op.
if [[ -n "$PREV_APP" && "$PREV_APP" != "$APP_DIR" ]]; then
  ln -sfn "$PREV_APP" "$PREFIX/app.prev"
fi

rollback_app() {
  if [[ -n "${PREV_APP:-}" ]]; then
    ln -sfn "$PREV_APP" "$PREFIX/app"
  else
    rm -f "$PREFIX/app"
  fi
}

wait_health() {
  local i=0 rc=0
  while ((i < 30)); do
    "$@" && return 0
    rc=$?
    ((rc == 2)) && return 2
    sleep 0.5
    i=$((i + 1))
  done
  return 1
}

render() {
  local template="$1" target="$2"
  "$PY_PREFIX" "$SOURCE/scripts/render_template.py" "$template" "$target" \
    "@HOME@=$HOME" "@PREFIX@=$PREFIX" "@CONN_HOME@=$PREFIX" \
    "@APP@=$PREFIX/app" "@VENV@=$VENV" "@LOG_DIR@=$LOG_DIR" \
    "@API_PORT@=$API_PORT" "@MCP_PORT@=$MCP_PORT"
}

UID_NUM="$(id -u)"

wait_bootout() {
  local label="$1"
  local _
  for _ in {1..40}; do
    launchctl print "gui/$UID_NUM/$label" >/dev/null 2>&1 || return 0
    sleep 0.25
  done
  return 0
}

restore_launchd() {
  # N2: симметрично systemd — вернуть прежние plist целиком, а новый агент
  # снять. Иначе RunAtLoad=true остаётся без рабочей службы.
  launchctl bootout "gui/$UID_NUM/$API_LABEL" >/dev/null 2>&1 || true
  launchctl bootout "gui/$UID_NUM/$MCP_LABEL" >/dev/null 2>&1 || true
  if [[ -n "${API_BACKUP:-}" && -f "$API_BACKUP" ]]; then
    mv -f "$API_BACKUP" "$API_PLIST"
  else
    rm -f "$API_PLIST"
  fi
  if [[ -n "${MCP_BACKUP:-}" && -f "$MCP_BACKUP" ]]; then
    mv -f "$MCP_BACKUP" "$MCP_PLIST"
  else
    rm -f "$MCP_PLIST"
  fi
}

install_launchd() {
  mkdir -p "$PLIST_DIR" || fail "не удалось создать $PLIST_DIR"
  API_BACKUP=""
  MCP_BACKUP=""
  if [[ -f "$API_PLIST" ]]; then
    API_BACKUP="$API_PLIST.bak.$$"
    cp -p "$API_PLIST" "$API_BACKUP" || fail "не удалось сохранить $API_PLIST"
  fi
  if [[ -f "$MCP_PLIST" ]]; then
    MCP_BACKUP="$MCP_PLIST.bak.$$"
    cp -p "$MCP_PLIST" "$MCP_BACKUP" || fail "не удалось сохранить $MCP_PLIST"
  fi
  render "$APP_DIR/server/launchd/ru.local.dsh-conn-api.plist.in" "$API_PLIST"
  render "$APP_DIR/server/launchd/ru.local.dsh-conn-mcp.plist.in" "$MCP_PLIST"
  if command -v plutil >/dev/null 2>&1; then
    plutil -lint "$API_PLIST" >/dev/null || { restore_launchd; fail "plutil: $API_PLIST невалиден"; }
    plutil -lint "$MCP_PLIST" >/dev/null || { restore_launchd; fail "plutil: $MCP_PLIST невалиден"; }
  fi

  launchctl bootout "gui/$UID_NUM/$API_LABEL" >/dev/null 2>&1 || true
  launchctl bootout "gui/$UID_NUM/$MCP_LABEL" >/dev/null 2>&1 || true
  # bootout асинхронный: bootstrap того же label сразу после него — гонка.
  wait_bootout "$API_LABEL"
  wait_bootout "$MCP_LABEL"

  if ! err="$(launchctl bootstrap "gui/$UID_NUM" "$API_PLIST" 2>&1)"; then
    restore_launchd
    rollback_app
    fail "launchctl bootstrap api: ${err%%$'\n'*}"
  fi
  if wait_health health_api; then rc=0; else rc=$?; fi
  if ((rc != 0)); then
    tail -n 5 "$LOG_DIR/api.err.log" >&2 2>/dev/null || true
    restore_launchd
    rollback_app
    if ((rc == 2)); then
      fail "conn-api: /health 503 store down — служба жива, склад нет; проверьте $CONN_ENV"
    fi
    fail "conn-api не ответил /health за 15 с (лог: $LOG_DIR/api.err.log)"
  fi

  if ! err="$(launchctl bootstrap "gui/$UID_NUM" "$MCP_PLIST" 2>&1)"; then
    restore_launchd
    rollback_app
    fail "launchctl bootstrap mcp: ${err%%$'\n'*}"
  fi
  if ! wait_health health_mcp; then
    tail -n 5 "$LOG_DIR/mcp.err.log" >&2 2>/dev/null || true
    restore_launchd
    rollback_app
    fail "conn-mcp не ответил /health за 15 с (лог: $LOG_DIR/mcp.err.log)"
  fi
  [[ -n "$API_BACKUP" ]] && rm -f "$API_BACKUP"
  [[ -n "$MCP_BACKUP" ]] && rm -f "$MCP_BACKUP"
}

restore_systemd_unit() {
  # Вернуть прежние unit'ы целиком: при сбое новые не должны остаться на диске.
  if [[ -n "${UNIT_BACKUP:-}" && -f "$UNIT_BACKUP" ]]; then
    mv -f "$UNIT_BACKUP" "$UNIT"
  else
    systemctl --user disable --now dsh-conn.service >/dev/null 2>&1 || true
    rm -f "$UNIT"
  fi
  if [[ -n "${MCP_UNIT:-}" ]]; then
    if [[ -n "${MCP_UNIT_BACKUP:-}" && -f "$MCP_UNIT_BACKUP" ]]; then
      mv -f "$MCP_UNIT_BACKUP" "$MCP_UNIT"
    else
      systemctl --user disable --now dsh-conn-mcp.service >/dev/null 2>&1 || true
      rm -f "$MCP_UNIT"
    fi
  fi
  systemctl --user daemon-reload >/dev/null 2>&1 || true
  systemctl --user restart dsh-conn.service >/dev/null 2>&1 || true
  if [[ -n "${MCP_UNIT:-}" ]]; then
    systemctl --user restart dsh-conn-mcp.service >/dev/null 2>&1 || true
  fi
}

install_systemd() {
  mkdir -p "$UNIT_DIR"
  local new_unit="$UNIT_DIR/dsh-conn.service.new.$$"
  local new_mcp="$MCP_UNIT.new.$$"
  # Сначала рендер и проверка ExecStart: systemd не должен получить 203/EXEC.
  render "$APP_DIR/server/conn-api.service" "$new_unit"
  render "$APP_DIR/server/conn-mcp.service" "$new_mcp"
  UNIT_BACKUP=""
  MCP_UNIT_BACKUP=""
  if [[ -f "$UNIT" ]]; then
    UNIT_BACKUP="$UNIT.bak.$$"
    cp -p "$UNIT" "$UNIT_BACKUP"
  fi
  if [[ -f "$MCP_UNIT" ]]; then
    MCP_UNIT_BACKUP="$MCP_UNIT.bak.$$"
    cp -p "$MCP_UNIT" "$MCP_UNIT_BACKUP"
  fi
  mv -f "$new_unit" "$UNIT"
  mv -f "$new_mcp" "$MCP_UNIT"
  systemctl --user daemon-reload >/dev/null 2>&1 || { restore_systemd_unit; fail "systemctl --user daemon-reload"; }
  systemctl --user enable dsh-conn.service >/dev/null 2>&1 || { restore_systemd_unit; fail "systemctl --user enable dsh-conn.service"; }
  systemctl --user enable dsh-conn-mcp.service >/dev/null 2>&1 || { restore_systemd_unit; fail "systemctl --user enable dsh-conn-mcp.service"; }
  if ! err="$(systemctl --user restart dsh-conn.service 2>&1)"; then
    restore_systemd_unit
    rollback_app
    fail "systemctl --user restart: ${err%%$'\n'*}"
  fi
  if wait_health health_api; then rc=0; else rc=$?; fi
  if ((rc != 0)); then
    journalctl --user -u dsh-conn.service -n 10 --no-pager >&2 2>/dev/null || true
    restore_systemd_unit
    rollback_app
    if ((rc == 2)); then
      fail "conn-api: /health 503 store down — служба жива, склад нет; проверьте $CONN_ENV"
    fi
    fail "conn-api не ответил /health за 15 с"
  fi
  if ! err="$(systemctl --user restart dsh-conn-mcp.service 2>&1)"; then
    restore_systemd_unit
    rollback_app
    fail "systemctl --user restart dsh-conn-mcp.service: ${err%%$'\n'*}"
  fi
  if ! wait_health health_mcp; then
    journalctl --user -u dsh-conn-mcp.service -n 10 --no-pager >&2 2>/dev/null || true
    restore_systemd_unit
    rollback_app
    fail "conn-mcp не ответил /health за 15 с"
  fi
  if [[ -n "$UNIT_BACKUP" ]]; then rm -f "$UNIT_BACKUP"; fi
  if [[ -n "$MCP_UNIT_BACKUP" ]]; then rm -f "$MCP_UNIT_BACKUP"; fi
}

# ------------------------------------------------------------ корневые сертификаты
# MAX, Яндекс и ВК подписаны корнем Минцифры, которого нет в хранилище macOS:
# проверка токена падала «curl: (60) unable to get local issuer certificate» и
# выглядела как сеть, а не как ключ. Собираем бандл: системный + сертификаты репозитория.
install_ca_bundle() {
  local out="$PREFIX/ca-bundle.pem" system_bundle cert
  case "$OS" in
    Darwin) system_bundle="/etc/ssl/cert.pem" ;;
    *)      system_bundle="/etc/ssl/certs/ca-certificates.crt" ;;
  esac
  {
    [[ -f "$system_bundle" ]] && cat "$system_bundle"
    echo
    echo "# Сертификаты коннектора (репозиторий: server/certs)"
    for cert in "$APP_DIR"/server/certs/*.pem; do
      [[ -f "$cert" ]] && cat "$cert" && echo
    done
  } > "$out"
  chmod 0644 "$out"
  python3 - "$out" <<'PYSET' 2>/dev/null || true
import json, pathlib, sys
target = pathlib.Path(sys.argv[1])
cfg = target.parent / "conn.json"
try:
    data = json.loads(cfg.read_text(encoding="utf-8"))
except Exception:
    raise SystemExit(0)
if "caBundle" not in data:
    data["caBundle"] = str(target)
    cfg.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
PYSET
  echo "ca: $out ($(grep -c 'BEGIN CERTIFICATE' "$out") сертификатов)"
}

install_panel() {
  local panel="$APP_DIR/panel/connectors-panel" cli version
  if ! cli="$(command -v dsh 2>/dev/null)"; then
    echo "ПРЕДУПРЕЖДЕНИЕ: CLI dsh не найден — панель не установлена."
    echo "  вручную: dsh plugin --profile $PROFILE add $panel"
    return 0
  fi
  version="$("$cli" --version 2>/dev/null | head -n 1 || true)"
  if "$cli" plugin --profile "$PROFILE" add "$panel"; then
    return 0
  fi
  echo "ПРЕДУПРЕЖДЕНИЕ: CLI $version не принял --profile — пробую без него (fallback для 0.1.x)"
  if "$cli" plugin add "$panel"; then
    return 0
  fi
  echo "ПРЕДУПРЕЖДЕНИЕ: панель не установлена; вручную: dsh plugin --profile $PROFILE add $panel" >&2
  return 0
}

if [[ "$OS" == "Darwin" ]]; then
  install_launchd
else
  install_systemd
fi

install_ca_bundle
install_panel

if [[ -x "$SOURCE/scripts/verify.sh" ]]; then
  if ! CONN_PYTHON="$VENV/bin/python" CONN_HOME="$PREFIX" bash "$SOURCE/scripts/verify.sh"; then
    echo "ПРЕДУПРЕЖДЕНИЕ: verify.sh вернул ошибку; сервисы запущены, разберите вывод выше" >&2
  fi
fi

echo "OK: установлено в $PREFIX (версия $VERSION)"
