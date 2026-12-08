#!/usr/bin/env python3
"""Разбор ответа conn-api для `scripts/verify.sh` (шаг A6).

API отдаёт объект `{"providers": [...]}` (`server/conn_api.py`, метод `providers`).
Старый `verify.sh` делал `len(json.load(sys.stdin))` — это длина объекта, а не
списка, поэтому число провайдеров было ложью. Разбор живёт здесь, а не в bash:
его можно проверить тестом, и сообщение об ошибке остаётся одной строкой.

    printf 'header = "x-conn-token: %s"\n' "$TOKEN" | curl -s -K - .../providers \
      | python3 scripts/verify_probe.py providers
"""

from __future__ import annotations

import json
import sys


def parse_providers(payload: str) -> list:
    """Возвращает список провайдеров из ответа `/providers`.

    Принимает и объект `{"providers": [...]}` (как отдаёт API), и голый список —
    второй вид удобно отдавать заглушкам в тестах. Всё остальное — ValueError
    с текстом, который человек может прочитать.
    """
    try:
        data = json.loads(payload)
    except ValueError as exc:
        raise ValueError(f"ответ /providers не JSON: {exc}")
    items = data.get("providers") if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise ValueError("в ответе /providers нет списка providers — проверьте заголовок x-conn-token")
    return items


def main(argv: list[str]) -> int:
    command = argv[1] if len(argv) > 1 else "providers"
    if command != "providers":
        print(f"неизвестная команда {command!r}: поддерживается только providers", file=sys.stderr)
        return 2
    try:
        items = parse_providers(sys.stdin.read())
    except ValueError as exc:
        print(f"FAIL разбор /providers: {exc}", file=sys.stderr)
        return 1
    print(len(items))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
