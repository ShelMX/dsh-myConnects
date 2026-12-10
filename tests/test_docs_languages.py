"""Три языка: канон русский, переводы полные, переключатель в каждом файле.

Тест держит не текст, а договор: файлы есть, ссылки-переключатели ведут на
существующие файлы, английские версии не отстают структурно.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SWITCHER = re.compile(r"\[English\]\(README\.en\.md\)")


def _text(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def test_all_readme_languages_exist_and_link_each_other():
    targets = ("README.md", "README.en.md", "README.zh.md")
    for name in targets:
        assert (ROOT / name).is_file(), name
        text = _text(name)
        for target in targets:
            if target == name:
                continue
            assert f"]({target})" in text, f"{name} не ссылается на {target}"


def test_agents_english_is_a_full_translation():
    ru = _text("AGENTS.md")
    en = _text("AGENTS.en.md")
    for heading in ("## 1.", "## 2.", "## 3.", "## 4.", "## 5.", "## 6.", "## 7.", "## 8."):
        assert heading in ru, f"AGENTS.md: нет раздела {heading}"
        assert heading in en, f"AGENTS.en.md: нет раздела {heading}"


def test_security_english_exists():
    assert (ROOT / "SECURITY.en.md").is_file()
    assert "Reporting" in _text("SECURITY.en.md")
    assert "Как сообщить" in _text("SECURITY.md")


def test_russian_readme_is_the_canon():
    assert SWITCHER.search(_text("README.md")), "README.md: нет переключателя на English"
    assert "· [English](README.en.md) · [中文](README.zh.md)" in _text("README.md")
