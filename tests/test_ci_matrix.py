"""A7: CI-матрица держит обе ОС и не тащит Postgres в фазу A.

Сервис `postgres:16` — это C2/C3: в A схема ещё не готова, и job, который
требует её, краснел бы на пустом месте.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CI = ROOT / ".github" / "workflows" / "ci.yml"


def test_matrix_has_linux_and_macos():
    text = CI.read_text(encoding="utf-8")
    assert "runs-on: ubuntu-latest" in text
    assert "runs-on: macos-14" in text


def test_matrix_runs_the_required_checks():
    text = CI.read_text(encoding="utf-8")
    for command in (
        "scripts/scan_secrets.py",
        "py_compile",
        "tests/test_lazy_imports.py",
        "node --test",
        "bash -n",
        "plutil -lint",
    ):
        assert command in text, command


def test_no_postgres_service_in_phase_a():
    text = CI.read_text(encoding="utf-8")
    assert "services:" not in text
    assert "image: postgres" not in text


def test_plutil_and_install_dry_run_are_macos_only():
    text = CI.read_text(encoding="utf-8")
    marker = "\n  macos:\n"
    assert marker in text
    linux, macos = text.split(marker, 1)
    assert "plutil" not in linux
    assert "plutil" in macos
    assert "install.sh --dry-run" not in linux
    assert "install.sh --dry-run" in macos
