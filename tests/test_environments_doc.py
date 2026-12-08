"""A8: `docs/ENVIRONMENTS.md` отвечает за пути, порты и переменные.

Тест держит контракт документа с кодом: каждое имя `CONN_*`, которое читает
`server/config.py`, обязано быть в таблице. Иначе документ тихо отстаёт от
конфига — так уже было с `CONN_HOME` до A2.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "ENVIRONMENTS.md"
CONFIG = ROOT / "server" / "config.py"


def test_every_config_env_name_is_in_the_document():
    names = sorted(set(re.findall(r"CONN_[A-Z0-9_]+", CONFIG.read_text(encoding="utf-8"))))
    text = DOC.read_text(encoding="utf-8")
    missing = [name for name in names if name not in text]
    assert not missing, f"нет в docs/ENVIRONMENTS.md: {missing}"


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


def test_document_has_no_station_paths():
    assert "/home/user" not in DOC.read_text(encoding="utf-8")


def test_document_describes_station_migration():
    text = DOC.read_text(encoding="utf-8")
    assert "легаси-путь" in text
    assert "conn.env" in text
    assert "supabase-docker" in text


def test_document_matches_health_status_codes():
    text = DOC.read_text(encoding="utf-8")
    assert "503" in text and "store" in text
    assert "не проверяет склад" not in text


def test_document_says_node_is_optional():
    text = DOC.read_text(encoding="utf-8")
    assert "Node" in text and "не обязателен" in text
