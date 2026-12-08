"""D2: рендер юнита заполняет все плейсхолдеры и проверяет ExecStart.

QA показал: `@CONN_HOME@`/`@VENV@` не подставлялись, и systemd получал
`ExecStart=@VENV@/bin/python` → 203/EXEC. Проверка должна падать до restart.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RENDER = ROOT / "scripts" / "render_template.py"
UNIT = ROOT / "server" / "conn-api.service"


def _fixture(tmp_path: Path, executable: bool = True) -> dict[str, str]:
    app = tmp_path / "prefix" / "app"
    (app / "server").mkdir(parents=True)
    (app / "server" / "conn_api.py").write_text("", encoding="utf-8")
    python = tmp_path / "prefix" / "venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("#!/bin/sh\n", encoding="utf-8")
    if executable:
        python.chmod(0o755)
    return {
        f"@PREFIX@={tmp_path / 'prefix'}",
        f"@CONN_HOME@={tmp_path / 'prefix'}",
        f"@VENV@={tmp_path / 'prefix' / 'venv'}",
        f"@APP@={app}",
        f"@LOG_DIR@={tmp_path / 'logs'}",
        "@API_PORT@=18010",
        "@MCP_PORT@=18090",
        f"@HOME@={tmp_path}",
    }


def test_render_fills_every_placeholder_and_accepts_executable(tmp_path):
    target = tmp_path / "dsh-conn.service"
    result = subprocess.run(
        [sys.executable, str(RENDER), str(UNIT), str(target), *_fixture(tmp_path)],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    text = target.read_text(encoding="utf-8")
    assert not re.search(r"@[A-Z_]+@", text), text
    assert "ExecStart=" in text
    assert str(tmp_path / "prefix" / "venv" / "bin" / "python") in text


def test_render_refuses_missing_execstart_before_install(tmp_path):
    target = tmp_path / "dsh-conn.service"
    result = subprocess.run(
        [sys.executable, str(RENDER), str(UNIT), str(target), *_fixture(tmp_path, executable=False)],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode != 0
    assert "ExecStart" in result.stderr
    assert not target.exists(), "сломанный юнит записан на место"


def test_render_mapping_covers_unit_placeholders():
    install = (ROOT / "scripts" / "install.sh").read_text(encoding="utf-8")
    mapped = set(re.findall(r"@([A-Z_]+)@=", install))
    used = set(re.findall(r"@([A-Z_]+)@", UNIT.read_text(encoding="utf-8")))
    assert not used - mapped, sorted(used - mapped)
