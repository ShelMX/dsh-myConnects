"""Версия ↔ CHANGELOG ↔ тег ↔ README: один номер, три места."""

from __future__ import annotations

from pathlib import Path

from check_version import check, release_section, version_from

ROOT = Path(__file__).resolve().parents[1]


def _repo(tmp_path: Path, *, version: str = "0.12.0", changelog: str | None = None) -> Path:
    (tmp_path / "server").mkdir()
    (tmp_path / "server" / "__version__.py").write_text(
        f'"""Версия."""\n\n__version__ = "{version}"\n', encoding="utf-8"
    )
    text = changelog if changelog is not None else (
        "# Changelog\n\n## [Unreleased]\n\n"
        f"## [{version}] — 2026-12-10\n\nНомер: minor — операции стали инструментами.\n\nПринято: владелец.\n"
    )
    (tmp_path / "CHANGELOG.md").write_text(text, encoding="utf-8")
    for name in ("README.md", "README.en.md", "README.zh.md"):
        (tmp_path / name).write_text("# dsh-myConnects\n\nРусский · English · 中文\n", encoding="utf-8")
    return tmp_path


def test_version_from_reads_the_number():
    assert version_from('__version__ = "1.2.3"') == "1.2.3"
    assert version_from("no version here") is None


def test_release_section_stops_at_the_next_heading():
    changelog = "## [Unreleased]\n\n## [0.12.0]\nНомер: minor — x\n\n## [0.11.1]\nНомер: patch — y\n"
    section = release_section(changelog, "0.12.0")
    assert section is not None
    assert "Номер: minor" in section
    assert "0.11.1" not in section


def test_current_repository_is_consistent():
    assert check(ROOT, require_tag=False) == []


def test_missing_release_section_is_reported(tmp_path):
    root = _repo(tmp_path, changelog="# Changelog\n\n## [Unreleased]\n")
    errors = check(root, require_tag=False)
    assert any("нет раздела ## [0.12.0]" in error for error in errors)


def test_missing_unreleased_is_reported(tmp_path):
    root = _repo(tmp_path, changelog="## [0.12.0]\n\nНомер: minor — x\n\nПринято: владелец.\n")
    errors = check(root, require_tag=False)
    assert any("Unreleased" in error for error in errors)


def test_missing_number_line_is_reported(tmp_path):
    root = _repo(tmp_path, changelog="## [Unreleased]\n\n## [0.12.0] — 2026-12-10\n\nПринято: владелец.\n")
    errors = check(root, require_tag=False)
    assert any("Номер" in error for error in errors)


def test_readme_with_version_is_reported(tmp_path):
    root = _repo(tmp_path)
    (root / "README.en.md").write_text("# dsh-myConnects\n\nVersion 0.12.0\n", encoding="utf-8")
    errors = check(root, require_tag=False)
    assert any("README.en.md" in error for error in errors)


def test_require_tag_fails_before_the_tag_exists(tmp_path):
    root = _repo(tmp_path)
    errors = check(root, require_tag=True)
    assert any("нет тега v0.12.0" in error for error in errors)
