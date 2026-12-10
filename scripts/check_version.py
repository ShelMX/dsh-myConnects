#!/usr/bin/env python3
"""Проверка «версия ↔ CHANGELOG ↔ тег ↔ README».

Один номер живёт в `server/__version__.py`; заголовок выпуска `CHANGELOG.md`
называет его же, тег `vX.Y.Z` указывает на коммит, где в этом файле та же
версия. README номер не содержит: он быстро устаревает и живёт в манифесте.

Запуск: `python3 scripts/check_version.py .` — без требования тега (удобно до
публикации); `--require-tag` — для CI: тег обязан существовать.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

VERSION_FILE = Path("server/__version__.py")
CHANGELOG = Path("CHANGELOG.md")
READMES = ("README.md", "README.en.md", "README.zh.md")
_VERSION_RE = re.compile(r'__version__\s*=\s*"(\d+\.\d+\.\d+)"')


def version_from(text: str) -> str | None:
    match = _VERSION_RE.search(text)
    return match.group(1) if match else None


def release_section(changelog: str, version: str) -> str | None:
    """Тело раздела `## [version]` до следующего заголовка выпуска."""
    match = re.search(rf"^## \[{re.escape(version)}\][^\n]*$", changelog, re.M)
    if not match:
        return None
    rest = changelog[match.end():]
    following = re.search(r"^## \[", rest, re.M)
    return rest[: following.start()] if following else rest


def _git(root: Path, *args: str) -> str | None:
    try:
        out = subprocess.run(
            ["git", "-C", str(root), *args],
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return out.stdout


def check(root: Path, require_tag: bool) -> list[str]:
    errors: list[str] = []
    version_file = root / VERSION_FILE
    if not version_file.is_file():
        return [f"нет {VERSION_FILE}"]
    version = version_from(version_file.read_text(encoding="utf-8"))
    if not version:
        return [f'{VERSION_FILE}: нет __version__ = "X.Y.Z"']

    changelog_path = root / CHANGELOG
    if not changelog_path.is_file():
        return [f"нет {CHANGELOG}"]
    changelog = changelog_path.read_text(encoding="utf-8")
    if not re.search(r"^## \[Unreleased\]", changelog, re.M):
        errors.append("CHANGELOG.md: нет раздела ## [Unreleased]")
    section = release_section(changelog, version)
    if section is None:
        errors.append(f"CHANGELOG.md: нет раздела ## [{version}]")
    else:
        if not re.search(r"^Номер: (patch|minor|major) — ", section, re.M):
            errors.append(f"CHANGELOG.md: в разделе {version} нет строки «Номер: …»")
        if "Принято:" not in section:
            errors.append(f"CHANGELOG.md: в разделе {version} нет строки «Принято: …»")

    for name in READMES:
        path = root / name
        if not path.is_file():
            errors.append(f"нет {name}")
            continue
        if version in path.read_text(encoding="utf-8"):
            errors.append(f"{name}: номер версии {version} должен жить в манифесте, не в README")

    tag = f"v{version}"
    tag_exists = _git(root, "rev-parse", "-q", "--verify", f"refs/tags/{tag}") is not None
    if require_tag and not tag_exists:
        errors.append(f"нет тега {tag}")
    if tag_exists:
        tag_version = _git(root, "show", f"{tag}:{VERSION_FILE}")
        resolved = version_from(tag_version or "")
        if resolved != version:
            errors.append(f"тег {tag}: версия в {VERSION_FILE} — {resolved or 'нет'}, а в main — {version}")
        tag_changelog = _git(root, "show", f"{tag}:{CHANGELOG}")
        tag_section = release_section(tag_changelog or "", version)
        if tag_section is None or not re.search(r"^Номер: (patch|minor|major) — ", tag_section, re.M):
            errors.append(f"тег {tag}: в CHANGELOG.md нет раздела ## [{version}] со строкой «Номер: …»")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="версия ↔ CHANGELOG ↔ тег ↔ README")
    parser.add_argument("root", nargs="?", default=".", help="каталог репозитория")
    parser.add_argument("--require-tag", action="store_true", help="тег vX.Y.Z обязан существовать (CI)")
    args = parser.parse_args(argv)
    errors = check(Path(args.root).resolve(), args.require_tag)
    if errors:
        for error in errors:
            print(f"ОШИБКА: {error}", file=sys.stderr)
        return 1
    print("OK: версия, CHANGELOG, тег и README согласованы")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
