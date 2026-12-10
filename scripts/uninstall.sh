#!/usr/bin/env bash
# Удаление коннектора: агенты/юнит и plist'ы, данные по умолчанию остаются.
#
#   scripts/uninstall.sh [--dry-run] [--prefix DIR] [--profile NAME] [--purge]
#
# --purge удаляет $PREFIX (ключ, токен, БД, код). Логи в ~/Library/Logs/dsh-conn
# не трогаются: они не секрет и нужны для разбора.
set -euo pipefail

OS="$(uname -s)"
PREFIX="${CONN_HOME:-$HOME/.dsh/conn}"
PROFILE=""
DRY_RUN=0
PURGE=0

usage() {
  cat <<EOF
usage: scripts/uninstall.sh [--dry-run] [--prefix DIR] [--profile NAME] [--purge]

  --dry-run   показать, что будет удалено, ничего не менять
  --prefix    каталог установки (по умолчанию \$CONN_HOME или ~/.dsh/conn)
  --profile   профиль DSH, из которого убрать панель (Darwin: desktop, Linux: web)
  --purge     удалить данные: ключ, токен, БД и код в каталоге установки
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
    --purge) PURGE=1 ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; echo "FAIL неизвестный флаг: $1" >&2; exit 2 ;;
  esac
  shift
done

[[ "$OS" == "Darwin" || "$OS" == "Linux" ]] || fail "поддерживаются Darwin и Linux, а не $OS"
[[ "$PREFIX" == /* ]] || fail "--prefix должен быть абсолютным путём: $PREFIX"
PREFIX="${PREFIX%/}"
[[ -n "$PREFIX" && "$PREFIX" != "/" ]] || fail "нельзя удалять корень: $PREFIX"

# D6: нормализовать до проверки. Строковое сравнение пропускало `$HOME/.` и
# `..`, и `rm -rf` уходил выше каталога установки.
normalize_path() {
  local path="$1"
  # realpath на macOS падает на несуществующем пути, а `foo/..` без foo
  # разбирается вручную неверно. Python разрешает и то, и другое.
  if command -v python3 >/dev/null 2>&1; then
    python3 -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "$path"
    return 0
  fi
  if command -v realpath >/dev/null 2>&1; then
    realpath "$path"
    return 0
  fi
  local parent base
  parent="$(dirname "$path")"
  base="$(basename "$path")"
  [[ -d "$parent" ]] && parent="$(cd "$parent" && pwd -P)"
  printf '%s/%s\n' "${parent%/}" "$base"
}
PREFIX="$(normalize_path "$PREFIX")"
HOME_REAL="$(normalize_path "$HOME")"
case "$HOME_REAL" in
  "$PREFIX"|"$PREFIX"/*)
    fail "отказ: --prefix $PREFIX — это HOME или его предок; --purge не удаляет $HOME_REAL"
    ;;
esac
[[ "$PREFIX" != "/" ]] || fail "нельзя удалять корень: $PREFIX"

# N1: `--purge` — только данные, созданные установщиком. `~/.dsh` — чужой
# каталог (профили, креды), даже если он лежит рядом с CONN_HOME.
if ((PURGE)); then
  CONN_HOME_REAL="$(normalize_path "${CONN_HOME:-$HOME/.dsh/conn}")"
  [[ "$CONN_HOME_REAL" == /* && "$CONN_HOME_REAL" != "/" ]] \
    || fail "отказ: CONN_HOME должен быть абсолютным каталогом: $CONN_HOME_REAL"
  case "$PREFIX" in
    "$CONN_HOME_REAL"|"$CONN_HOME_REAL"/*) ;;
    *)
      fail "отказ: --purge разрешён только для $CONN_HOME_REAL или внутри него, а не $PREFIX"
      ;;
  esac
  [[ -f "$CONN_HOME_REAL/.installed-by-dsh-conn" ]] \
    || fail "отказ: $CONN_HOME_REAL не помечен как установка dsh-conn; --purge не удаляет чужие данные"
fi
if [[ -z "$PROFILE" ]]; then
  if [[ "$OS" == "Darwin" ]]; then PROFILE=desktop; else PROFILE=web; fi
fi

if [[ "$OS" == "Darwin" ]]; then
  PLIST_DIR="$HOME/Library/LaunchAgents"
  API_LABEL="ru.local.dsh-conn-api"
  MCP_LABEL="ru.local.dsh-conn-mcp"
  API_PLIST="$PLIST_DIR/$API_LABEL.plist"
  MCP_PLIST="$PLIST_DIR/$MCP_LABEL.plist"
  UNIT=""
else
  UNIT="$HOME/.config/systemd/user/dsh-conn.service"
  MCP_UNIT="$HOME/.config/systemd/user/dsh-conn-mcp.service"
  API_LABEL=""
  MCP_LABEL=""
  API_PLIST=""
  MCP_PLIST=""
fi

UID_NUM="$(id -u)"

remove_panel() {
  local cli
  if ! cli="$(command -v dsh 2>/dev/null)"; then
    echo "ПРЕДУПРЕЖДЕНИЕ: CLI dsh не найден — панель не удалена"
    return 0
  fi
  "$cli" plugin --profile "$PROFILE" remove connectors-panel \
    || "$cli" plugin --profile "$PROFILE" rm connectors-panel \
    || echo "ПРЕДУПРЕЖДЕНИЕ: панель не удалена; вручную: dsh plugin --profile $PROFILE remove connectors-panel" >&2
  return 0
}

if ((DRY_RUN)); then
  echo "== план удаления (dry-run), изменений не будет"
  echo "os: $OS"
  if [[ "$OS" == "Darwin" ]]; then
    echo "bootout: gui/$UID_NUM/$API_LABEL"
    echo "bootout: gui/$UID_NUM/$MCP_LABEL"
    echo "plist: $API_PLIST"
    echo "plist: $MCP_PLIST"
  else
    echo "systemctl --user disable --now dsh-conn.service"
    echo "systemctl --user disable --now dsh-conn-mcp.service"
    echo "unit: $UNIT"
    echo "unit: $MCP_UNIT"
  fi
  echo "panel: dsh plugin --profile $PROFILE remove connectors-panel"
  if ((PURGE)); then
    echo "purge: $PREFIX (ключ, токен, БД и код)"
  else
    echo "данные: $PREFIX не трогаются (--purge удалит ключ, токен, БД и код)"
  fi
  exit 0
fi

if [[ "$OS" == "Darwin" ]]; then
  launchctl bootout "gui/$UID_NUM/$API_LABEL" >/dev/null 2>&1 || true
  launchctl bootout "gui/$UID_NUM/$MCP_LABEL" >/dev/null 2>&1 || true
  rm -f "$API_PLIST" "$MCP_PLIST"
else
  systemctl --user disable --now dsh-conn.service >/dev/null 2>&1 || true
  systemctl --user disable --now dsh-conn-mcp.service >/dev/null 2>&1 || true
  rm -f "$UNIT" "$MCP_UNIT"
  systemctl --user daemon-reload >/dev/null 2>&1 || true
fi

remove_panel

if ((PURGE)); then
  if [[ -d "$PREFIX" ]]; then
    rm -rf -- "$PREFIX" || fail "не удалось удалить $PREFIX"
  fi
  echo "OK: удалено, включая данные в $PREFIX"
else
  echo "OK: агенты и plist'ы удалены; данные в $PREFIX сохранены"
fi
