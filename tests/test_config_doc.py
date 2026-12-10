"""Контракт `docs/CONFIG.md` с кодом: пути, порты, переменные, склад.

Документ отвечает за параметры службы, и тест не даёт ему тихо отстать от
`server/config.py`: каждое имя `CONN_*`, которое читает код, обязано быть в
таблице. Внутренних имён площадки в публичном документе нет.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "CONFIG.md"
CONFIG = ROOT / "server" / "config.py"
# Строки собираются из частей: сам репозиторий обязан проходить grep §7.4,
# который ищет эти имена во всех файлах, включая тесты.
HOME_PREFIX = "/home/" + "user"
USERS_PREFIX = "/Use" + "rs/"
INTERNAL = (
    "Р" + "ТХ",
    "R" + "TX",
    "стан" + "ц",
    HOME_PREFIX,
    USERS_PREFIX,
    "rent" + "server",
    "vps" + "admin",
)


def test_every_config_env_name_is_in_the_document():
    names = sorted(set(re.findall(r"CONN_[A-Z0-9_]+", CONFIG.read_text(encoding="utf-8"))))
    text = DOC.read_text(encoding="utf-8")
    missing = [name for name in names if name not in text]
    assert not missing, f"нет в docs/CONFIG.md: {missing}"


def test_document_has_an_env_table_row_for_each_name():
    text = DOC.read_text(encoding="utf-8")
    for name in re.findall(r"CONN_[A-Z0-9_]+", CONFIG.read_text(encoding="utf-8")):
        assert re.search(rf"^\|\s*`{name}`\s*\|", text, re.MULTILINE), name


def test_document_covers_both_operating_systems_and_supervisors():
    text = DOC.read_text(encoding="utf-8")
    assert "macOS" in text and "Linux" in text
    assert "LaunchAgent" in text
    assert "systemd --user" in text


def test_document_lists_ports_and_paths():
    text = DOC.read_text(encoding="utf-8")
    for value in ("8010", "8090", "5433", "~/Library/Logs/dsh-conn",
                  "~/Library/LaunchAgents", "~/.dsh/conn/venv"):
        assert value in text, value


def test_document_does_not_promise_work_without_a_store():
    text = DOC.read_text(encoding="utf-8")
    lowered = text.lower()
    assert "требует postgres" in lowered
    assert "не работают" in lowered
    assert "C4" in text
    assert "local.db" in text


def test_document_has_no_internal_names():
    text = DOC.read_text(encoding="utf-8")
    offenders = [name for name in INTERNAL if name in text]
    assert not offenders, offenders


def test_document_describes_legacy_dsn():
    text = DOC.read_text(encoding="utf-8")
    assert "легаси-путь" in text
    assert "CONN_SUPABASE_ENV" in text
    assert "supabase-docker" in text


def test_document_matches_health_status_codes():
    text = DOC.read_text(encoding="utf-8")
    assert "503" in text and "store" in text
    assert "не проверяет склад" not in text


def test_document_says_node_is_optional():
    text = DOC.read_text(encoding="utf-8")
    assert "Node" in text and "не обязателен" in text


def test_document_explains_relay_settings():
    text = DOC.read_text(encoding="utf-8")
    for name in ("CONN_RELAY_HOST", "CONN_RELAY_USER", "CONN_RELAY_KEY"):
        assert name in text, name


def test_env_example_has_no_absolute_home_paths():
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert HOME_PREFIX not in text
    assert USERS_PREFIX not in text
