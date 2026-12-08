"""A5: шаблоны LaunchAgent и обёртки запуска.

`plutil -lint` проверяется, когда он есть (macOS); на Linux те же файлы
разбирает `plistlib`. Секретов в шаблонах быть не должно: токен — файл.
"""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INSTALL = ROOT / "scripts" / "install.sh"
TEMPLATES = ROOT / "server" / "launchd"
API_TEMPLATE = TEMPLATES / "ru.local.dsh-conn-api.plist.in"
MCP_TEMPLATE = TEMPLATES / "ru.local.dsh-conn-mcp.plist.in"
API_WRAPPER = ROOT / "scripts" / "launchd" / "conn-api-run.sh"
MCP_WRAPPER = ROOT / "scripts" / "launchd" / "conn-mcp-run.sh"


def _plist(path: Path) -> dict:
    return plistlib.loads(path.read_bytes())


def _fake_tool(directory: Path, name: str, body: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def _env(prefix: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    env["CONN_HOME"] = str(prefix)
    env.pop("CONN_API_PORT", None)
    env.pop("CONN_MCP_PORT", None)
    if extra:
        env.update(extra)
    return env


def test_plists_parse_with_plistlib():
    for template in (API_TEMPLATE, MCP_TEMPLATE):
        assert isinstance(_plist(template), dict), template


def test_plutil_lint_when_available():
    plutil = shutil.which("plutil")
    if plutil is None:
        return
    for template in (API_TEMPLATE, MCP_TEMPLATE):
        result = subprocess.run(
            [plutil, "-lint", str(template)], capture_output=True, text=True, timeout=30
        )
        assert result.returncode == 0, (template, result.stdout, result.stderr)


def test_api_plist_shape():
    data = _plist(API_TEMPLATE)
    assert data["Label"] == "ru.local.dsh-conn-api"
    assert data["ProgramArguments"] == ["@APP@/scripts/launchd/conn-api-run.sh"]
    assert data["WorkingDirectory"] == "@APP@"
    assert data["RunAtLoad"] is True
    assert data["KeepAlive"] == {"SuccessfulExit": False}
    assert data["ThrottleInterval"] == 10
    assert data["StandardOutPath"] == "@LOG_DIR@/api.log"
    assert data["StandardErrorPath"] == "@LOG_DIR@/api.err.log"
    env = data["EnvironmentVariables"]
    assert env["CONN_HOME"] == "@PREFIX@"
    assert env["CONN_API_PORT"] == "@API_PORT@"
    assert env["CONN_STORE"] == "postgres"
    assert env["HOME"] == "@HOME@"


def test_mcp_plist_shape():
    data = _plist(MCP_TEMPLATE)
    assert data["Label"] == "ru.local.dsh-conn-mcp"
    assert data["ProgramArguments"] == ["@APP@/scripts/launchd/conn-mcp-run.sh"]
    assert data["KeepAlive"] == {"SuccessfulExit": False}
    assert data["StandardOutPath"] == "@LOG_DIR@/mcp.log"
    env = data["EnvironmentVariables"]
    assert env["CONN_MCP_PORT"] == "@MCP_PORT@"
    assert env["CONN_STORE"] == "postgres"


def test_templates_contain_no_secret_value_or_token_path():
    for template in (API_TEMPLATE, MCP_TEMPLATE):
        text = template.read_text(encoding="utf-8")
        assert "CONN_API_TOKEN" not in text
        assert "x-conn-token" not in text
        assert "master.key" not in text
        for key in _plist(template)["EnvironmentVariables"]:
            assert "TOKEN" not in key and "SECRET" not in key, key


def _free_port() -> int:
    import socket

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _function_block(script: Path, name: str) -> str:
    text = script.read_text(encoding="utf-8")
    start = text.index(f"{name}() {{")
    end = text.index("\n}\n", start) + 3
    return text[start:end]


def test_launchd_failure_restores_previous_plists(tmp_path):
    """N2: сбой установки возвращает прежние plist, а не оставляет новый."""
    old = tmp_path / "old.plist"
    old.write_text("OLD", encoding="utf-8")
    api = tmp_path / "api.plist"
    api.write_text("NEW", encoding="utf-8")
    mcp = tmp_path / "mcp.plist"
    mcp.write_text("NEW", encoding="utf-8")
    backups = tmp_path / "backups"
    backups.mkdir()
    (backups / "api.bak").write_text("OLD", encoding="utf-8")
    (backups / "mcp.bak").write_text("OLD-MCP", encoding="utf-8")
    log = tmp_path / "launchctl.log"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    tool = bin_dir / "launchctl"
    tool.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{log}"\n', encoding="utf-8")
    tool.chmod(0o755)
    function = _function_block(INSTALL, "restore_launchd")
    script = f"""set -u
UID_NUM=501
API_LABEL=ru.local.dsh-conn-api
MCP_LABEL=ru.local.dsh-conn-mcp
API_PLIST={api}
MCP_PLIST={mcp}
API_BACKUP={backups / 'api.bak'}
MCP_BACKUP={backups / 'mcp.bak'}
{function}
restore_launchd
"""
    result = subprocess.run(
        ["bash", "-c", script],
        env={"PATH": f"{bin_dir}:{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert api.read_text(encoding="utf-8") == "OLD"
    assert mcp.read_text(encoding="utf-8") == "OLD-MCP"
    calls = log.read_text(encoding="utf-8")
    assert "bootout gui/501/ru.local.dsh-conn-api" in calls
    assert "bootout gui/501/ru.local.dsh-conn-mcp" in calls


def test_api_wrapper_exits_zero_when_health_is_live(tmp_path):
    _fake_tool(tmp_path / "bin", "curl", "printf '200'")
    (tmp_path / "conn").mkdir()
    (tmp_path / "conn" / "api-token").write_text("tok", encoding="utf-8")
    result = subprocess.run(
        ["bash", str(API_WRAPPER)],
        env=_env(tmp_path / "conn", {"PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}"}),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert "уже отвечает" in result.stdout


def test_api_wrapper_exits_zero_when_health_is_503(tmp_path):
    """R1: 503 — служба жива, мёртв только склад; второй экземпляр не стартуем."""
    _fake_tool(tmp_path / "bin", "curl", "printf '503'")
    (tmp_path / "conn").mkdir()
    (tmp_path / "conn" / "api-token").write_text("tok", encoding="utf-8")
    result = subprocess.run(
        ["bash", str(API_WRAPPER)],
        env=_env(
            tmp_path / "conn",
            {
                "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}",
                "CONN_API_PORT": str(_free_port()),
            },
        ),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert "503" in result.stdout or "склад" in result.stdout


def test_api_wrapper_exits_zero_when_port_is_busy_without_health(tmp_path):
    """R1: порт занят, /health молчит — не второй экземпляр, а выход 0."""
    import socket

    _fake_tool(tmp_path / "bin", "curl", "exit 1")
    (tmp_path / "conn").mkdir()
    (tmp_path / "conn" / "api-token").write_text("tok", encoding="utf-8")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        port = sock.getsockname()[1]
        result = subprocess.run(
            ["bash", str(API_WRAPPER)],
            env=_env(
                tmp_path / "conn",
                {
                    "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}",
                    "CONN_API_PORT": str(port),
                },
            ),
            capture_output=True,
            text=True,
            timeout=30,
        )
    assert result.returncode == 0, result.stderr
    assert "занят" in result.stdout
    assert not (tmp_path / "marker").exists()


def test_api_wrapper_execs_server_when_port_is_free(tmp_path):
    _fake_tool(tmp_path / "bin", "curl", "exit 1")
    marker = tmp_path / "marker"
    _fake_tool(
        tmp_path / "conn" / "venv" / "bin",
        "python",
        'printf "%s\\n" "$*" > "$MARKER"',
    )
    (tmp_path / "conn" / "api-token").write_text("tok", encoding="utf-8")
    result = subprocess.run(
        ["bash", str(API_WRAPPER)],
        env=_env(
            tmp_path / "conn",
            {
                "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}",
                "MARKER": str(marker),
                "CONN_API_PORT": str(_free_port()),
            },
        ),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert marker.exists(), result.stdout + result.stderr
    assert "conn_api.py" in marker.read_text(encoding="utf-8")


def test_api_wrapper_sends_token_header(tmp_path):
    args_file = tmp_path / "curl-args"
    stdin_file = tmp_path / "curl-stdin"
    _fake_tool(
        tmp_path / "bin", "curl",
        'cat > "$CURL_STDIN"\nprintf "%s\\n" "$@" > "$CURL_ARGS"\nprintf \'200\'',
    )
    (tmp_path / "conn").mkdir()
    (tmp_path / "conn" / "api-token").write_text("tok-123", encoding="utf-8")
    result = subprocess.run(
        ["bash", str(API_WRAPPER)],
        env=_env(
            tmp_path / "conn",
            {
                "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}",
                "CURL_ARGS": str(args_file),
                "CURL_STDIN": str(stdin_file),
            },
        ),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    args = args_file.read_text(encoding="utf-8")
    sent = stdin_file.read_text(encoding="utf-8")
    assert "x-conn-token: tok-123" in sent
    assert "tok-123" not in args
    assert "/health" in args


def test_mcp_wrapper_exits_zero_when_health_is_live(tmp_path):
    _fake_tool(tmp_path / "bin", "curl", 'printf \'{"ok": true, "tools": 1}\\n\'\nexit 0')
    result = subprocess.run(
        ["bash", str(MCP_WRAPPER)],
        env=_env(tmp_path / "conn", {"PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}"}),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert "уже отвечает" in result.stdout


def test_mcp_wrapper_execs_server_when_port_is_free(tmp_path):
    _fake_tool(tmp_path / "bin", "curl", "exit 1")
    marker = tmp_path / "marker"
    _fake_tool(
        tmp_path / "conn" / "venv" / "bin",
        "python",
        'printf "%s\\n" "$*" > "$MARKER"',
    )
    result = subprocess.run(
        ["bash", str(MCP_WRAPPER)],
        env=_env(
            tmp_path / "conn",
            {
                "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}",
                "MARKER": str(marker),
                "CONN_API_PORT": str(_free_port()),
            },
        ),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert marker.exists(), result.stdout + result.stderr
    assert "mcp_server.py" in marker.read_text(encoding="utf-8")


def test_templates_pass_env_file_not_dsn():
    """D1: DSN — через файл 0600, а не значением в plist."""
    for template in (API_TEMPLATE, MCP_TEMPLATE):
        env = _plist(template)["EnvironmentVariables"]
        assert env["CONN_ENV_FILE"] == "@PREFIX@/conn.env"
        assert "CONN_DSN" not in env
        assert "CONN_SUPABASE_ENV" not in env


def test_systemd_unit_loads_env_file_and_has_no_dsn():
    unit = (ROOT / "server" / "conn-api.service").read_text(encoding="utf-8")
    assert "EnvironmentFile=-@PREFIX@/conn.env" in unit
    assert "CONN_DSN=" not in unit
