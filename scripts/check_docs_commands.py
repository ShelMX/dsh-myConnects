#!/usr/bin/env python3
"""Проверка команд `connctl.py` в документации против реального CLI.

Документация обещала `connctl.py set`, которой нет (QA D8). Скрипт читает
README/AGENTS/ARCHITECTURE/CONFIG/QA, находит `connctl.py <команда>` и
падает на неизвестной команде — дрейф ловится до релиза, а не на сервере.

usage: check_docs_commands.py [FILE ...]
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT = [
    ROOT / "README.md",
    ROOT / "README.en.md",
    ROOT / "README.zh.md",
    ROOT / "AGENTS.md",
    ROOT / "AGENTS.en.md",
    ROOT / "docs" / "ARCHITECTURE.md",
    ROOT / "docs" / "CONFIG.md",
]
# `python3 server/connctl.py --help` (актуальный список команд).
COMMANDS = {
    "init", "migrate", "providers", "list", "ops", "add", "secret", "show",
    "scope", "transport", "check", "push", "release", "invoke", "approve",
    "report", "audit", "rm",
}
PATTERN = re.compile(r"connctl\.py\s+([a-zA-Z][\w-]*)")


def scan(paths: list[Path]) -> list[str]:
    errors: list[str] = []
    for path in paths:
        if not path.exists():
            errors.append(f"{path}: файла нет")
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for command in PATTERN.findall(line):
                if command not in COMMANDS:
                    errors.append(f"{path}:{number}: нет команды connctl.py {command}")
    return errors


def main(argv: list[str]) -> int:
    paths = [Path(arg) for arg in argv[1:]] or DEFAULT
    errors = scan(paths)
    for error in errors:
        print(error, file=sys.stderr)
    print(f"OK: команд connctl.py в документации — {len(COMMANDS)} известных" if not errors else "FAIL")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
