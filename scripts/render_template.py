#!/usr/bin/env python3
"""Рендер plist/юнита: подставляет `@KEY@` и проверяет `ExecStart`.

Вынесено из `install.sh`, чтобы один и тот же рендер использовали install и
тесты, а установка не могла записать юнит с неподставленным `@VENV@`
(systemd ответил бы 203/EXEC уже после рестарта живого сервиса).
"""

from __future__ import annotations

import os
import re
import shlex
import sys
import tempfile
from pathlib import Path

PLACEHOLDER = re.compile(r"@[A-Z_]+@")


def render(template: Path, target: Path, values: dict[str, str]) -> None:
    text = template.read_text(encoding="utf-8")
    for key, value in values.items():
        text = text.replace(f"@{key}@", value)
    left = PLACEHOLDER.findall(text)
    if left:
        raise SystemExit(f"{template}: не подставлены {sorted(set(left))}")
    if "ExecStart=" in text:
        match = re.search(r"^ExecStart=(-?)(.*)$", text, re.MULTILINE)
        if match is None:
            raise SystemExit(f"{template}: нет ExecStart")
        argv = shlex.split(match.group(2))
        if not argv or not os.path.isabs(argv[0]):
            raise SystemExit(f"{template}: ExecStart не абсолютный: {match.group(2)!r}")
        if not (os.path.isfile(argv[0]) and os.access(argv[0], os.X_OK)):
            raise SystemExit(f"{template}: ExecStart не исполняемый: {argv[0]}")
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=target.name + ".", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print("usage: render_template.py TEMPLATE TARGET KEY=VALUE...", file=sys.stderr)
        return 2
    template, target = Path(argv[1]), Path(argv[2])
    values: dict[str, str] = {}
    for item in argv[3:]:
        key, sep, value = item.partition("=")
        if not sep:
            print(f"не KEY=VALUE: {item}", file=sys.stderr)
            return 2
        values[key.strip("@")] = value
    render(template, target, values)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
