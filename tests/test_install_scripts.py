"""A4: `scripts/install.sh` — тесты по выводу `--dry-run`.

Установка на этой машине не запускается: тесты проверяют `bash -n`, план
(`--dry-run`), отказы предпроверок (до создания каталогов) и разбор путей.
"""

from __future__ import annotations

import os
import socket
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INSTALL = ROOT / "scripts" / "install.sh"
UNINSTALL = ROOT / "scripts" / "uninstall.sh"


def _env(home: Path, fake_uname: str | None = None, **extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("CONN_")}
    env["HOME"] = str(home)
    env.pop("CONN_DSN", None)
    env.pop("CONN_SUPABASE_ENV", None)
    if fake_uname is not None:
        bin_dir = home / "fakebin"
        bin_dir.mkdir(parents=True, exist_ok=True)
        script = bin_dir / "uname"
        script.write_text(f"#!/bin/sh\nprintf '%s\\n' '{fake_uname}'\n", encoding="utf-8")
        script.chmod(0o755)
        env["PATH"] = f"{bin_dir}:{os.environ['PATH']}"
    env.update(extra)
    return env


def _run(script: Path, args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(script), *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


# ------------------------------------------------------------------ синтаксис


def test_bash_syntax_of_shell_scripts():
    scripts = sorted((ROOT / "scripts").glob("*.sh"))
    scripts += sorted((ROOT / "scripts" / "launchd").glob("*.sh"))
    assert scripts, "нет shell-скриптов"
    for script in scripts:
        result = subprocess.run(
            ["bash", "-n", str(script)], capture_output=True, text=True, timeout=30
        )
        assert result.returncode == 0, f"{script}: {result.stderr}"


# ------------------------------------------------------------------ install


def test_install_dry_run_prints_eight_steps_and_two_plists(tmp_path):
    prefix = tmp_path / "conn"
    result = _run(INSTALL, ["--dry-run", "--prefix", str(prefix)], _env(tmp_path))
    assert result.returncode == 0, result.stderr
    output = result.stdout
    assert "Traceback" not in result.stderr
    steps = [line for line in output.splitlines() if line.startswith("[")]
    assert len(steps) == 8, output
    plists = [line for line in output.splitlines() if line.startswith("plist:")]
    assert len(plists) == 2, output
    assert all(str(tmp_path / "Library" / "LaunchAgents") in line for line in plists)
    assert f"prefix: {prefix}" in output
    assert not prefix.exists(), "dry-run создал каталог установки"
    assert not (tmp_path / ".dsh").exists(), "dry-run создал ~/.dsh"


def test_install_dry_run_linux_branch_reports_systemd_unit(tmp_path):
    prefix = tmp_path / "conn"
    result = _run(
        INSTALL, ["--dry-run", "--prefix", str(prefix)], _env(tmp_path, fake_uname="Linux")
    )
    assert result.returncode == 0, result.stderr
    output = result.stdout
    assert len([line for line in output.splitlines() if line.startswith("[")]) == 8
    assert not [line for line in output.splitlines() if line.startswith("plist:")]
    units = [line for line in output.splitlines() if line.startswith("unit:")]
    assert len(units) == 2, output
    assert all(str(tmp_path / ".config" / "systemd" / "user") in line for line in units)
    assert any("dsh-conn.service" in line and "dsh-conn-mcp" not in line for line in units)
    assert any("dsh-conn-mcp.service" in line for line in units)


def test_install_systemd_renders_both_api_and_mcp_units():
    """R9T5/G10: на Linux MCP — такой же юнит, как API, а не ручной запуск."""
    block = _function_block(INSTALL, "install_systemd")
    assert "conn-api.service" in block
    assert "conn-mcp.service" in block
    assert "enable dsh-conn-mcp.service" in block
    assert "restart dsh-conn-mcp.service" in block
    assert "health_mcp" in block
    unit = (ROOT / "server" / "conn-mcp.service").read_text(encoding="utf-8")
    assert "ExecStart=@VENV@/bin/python @APP@/server/mcp_server.py" in unit
    assert "CONN_MCP_PORT=@MCP_PORT@" in unit
    assert "Environment=CONN_HOME=@CONN_HOME@" in unit


def test_uninstall_removes_mcp_unit_on_linux():
    text = UNINSTALL.read_text(encoding="utf-8")
    assert "dsh-conn-mcp.service" in text
    assert 'rm -f "$UNIT" "$MCP_UNIT"' in text


def test_install_help_lists_flags(tmp_path):
    result = _run(INSTALL, ["--help"], _env(tmp_path))
    assert result.returncode == 0
    for flag in ("--dry-run", "--prefix", "--profile"):
        assert flag in result.stdout


def test_install_rejects_unknown_flag(tmp_path):
    result = _run(INSTALL, ["--wat"], _env(tmp_path))
    assert result.returncode == 2
    assert "--wat" in result.stderr
    assert "Traceback" not in result.stderr


def test_install_refuses_file_store_before_creating_prefix(tmp_path):
    prefix = tmp_path / "conn"
    env = _env(tmp_path, CONN_STORE="file", CONN_DSN="postgresql://u@127.0.0.1:5432/db")
    result = _run(INSTALL, ["--prefix", str(prefix)], env)
    assert result.returncode != 0
    stderr = result.stderr.strip()
    assert stderr.count("\n") == 0, stderr
    assert "C4" in stderr
    assert "Traceback" not in stderr
    assert not prefix.exists(), "отказ склада file успел создать каталог"


def test_install_refuses_missing_dsn_before_creating_prefix(tmp_path):
    prefix = tmp_path / "conn"
    result = _run(INSTALL, ["--prefix", str(prefix)], _env(tmp_path))
    assert result.returncode != 0
    stderr = result.stderr.strip()
    assert "CONN_DSN" in stderr
    assert stderr.count("\n") == 0, stderr
    assert not prefix.exists()


def test_install_refuses_occupied_port_before_creating_prefix(tmp_path):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]
        prefix = tmp_path / "conn"
        env = _env(
            tmp_path,
            CONN_DSN="postgresql://u@127.0.0.1:5432/db",
            CONN_API_PORT=str(port),
            CONN_MCP_PORT=str(port + 1),
        )
        result = _run(INSTALL, ["--prefix", str(prefix)], env)
        assert result.returncode != 0
        assert str(port) in result.stderr
        assert result.stderr.strip().count("\n") == 0, result.stderr
        assert not prefix.exists()


# ----------------------------------------------------------------- uninstall


def test_uninstall_dry_run_keeps_data(tmp_path):
    result = _run(UNINSTALL, ["--dry-run"], _env(tmp_path))
    assert result.returncode == 0, result.stderr
    output = result.stdout
    assert "ru.local.dsh-conn-api" in output
    assert "ru.local.dsh-conn-mcp" in output
    assert "данные" in output.lower() or "keep" in output.lower()
    assert not (tmp_path / ".dsh").exists()


def test_uninstall_help_lists_purge(tmp_path):
    result = _run(UNINSTALL, ["--help"], _env(tmp_path))
    assert result.returncode == 0
    assert "--purge" in result.stdout
    assert "--profile" in result.stdout


# ---------------------------------------------------- D1: 503 — внятная причина

def test_install_reports_health_503_as_store_down(tmp_path):
    """D1: служба жива, склад мёртв — установка говорит «store down», а не «15 с»."""
    import http.server
    import threading

    class Health503(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = b'{"ok": false, "store": "down"}'
            self.send_response(503)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Health503)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        prefix = tmp_path / "conn"
        prefix.mkdir()
        (prefix / "api-token").write_text("tok\n", encoding="utf-8")
        env = _env(
            tmp_path,
            CONN_DSN="postgresql://u@127.0.0.1:1/db",
            CONN_API_PORT=str(port),
            CONN_MCP_PORT=str(port + 1),
        )
        result = _run(INSTALL, ["--prefix", str(prefix)], env)
        assert result.returncode != 0
        assert "503" in result.stderr and "store down" in result.stderr, result.stderr
        assert "15 с" not in result.stderr
        assert not (prefix / "venv").exists(), "установка успела создать venv"
    finally:
        server.shutdown()
        server.server_close()


# ------------------------------------------------- D3: легаси-путь установки

def test_install_dry_run_reports_legacy_supabase_env(tmp_path):
    legacy = tmp_path / "supabase-docker" / "supabase" / "docker" / ".env"
    legacy.parent.mkdir(parents=True)
    legacy.write_text("POSTGRES_PASSWORD=x\n", encoding="utf-8")
    result = _run(INSTALL, ["--dry-run", "--prefix", str(tmp_path / "conn")], _env(tmp_path))
    assert result.returncode == 0, result.stderr
    assert "легаси" in result.stdout
    assert "НЕ задан" not in result.stdout


# ------------------------------------------------- D2: проверка до restart

def test_install_systemd_renders_and_checks_before_restart():
    text = INSTALL.read_text(encoding="utf-8")
    block = text[text.index("install_systemd() {"):]
    block = block[:block.index("\n}\n")]
    assert "render " in block
    assert "restore_systemd_unit" in block
    assert block.index("render ") < block.index("systemctl --user enable")
    assert "cp -p \"$UNIT\"" in block
    assert "dsh-conn.service.new" in block


def _function_block(script: Path, name: str) -> str:
    text = script.read_text(encoding="utf-8")
    start = text.index(f"{name}() {{")
    return text[start:text.index("\n}\n", start) + 3]


def test_restore_systemd_unit_restores_backup_behavior(tmp_path):
    """N3: не «строка есть», а реальный откат юнита из бэкапа."""
    unit = tmp_path / "dsh-conn.service"
    unit.write_text("NEW", encoding="utf-8")
    backup = tmp_path / "dsh-conn.service.bak"
    backup.write_text("OLD", encoding="utf-8")
    log = tmp_path / "systemctl.log"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    systemctl = bin_dir / "systemctl"
    systemctl.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{log}"\n', encoding="utf-8")
    systemctl.chmod(0o755)
    script = f"""set -u
UNIT={unit}
UNIT_BACKUP={backup}
{_function_block(INSTALL, "restore_systemd_unit")}
restore_systemd_unit
"""
    result = subprocess.run(
        ["bash", "-c", script],
        env={"PATH": f"{bin_dir}:{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert unit.read_text(encoding="utf-8") == "OLD"
    assert "daemon-reload" in log.read_text(encoding="utf-8")
    assert "restart dsh-conn.service" in log.read_text(encoding="utf-8")


# ------------------------------------------------- D5: откат и повторная установка

def test_install_rollback_restores_previous_app(tmp_path):
    prefix = tmp_path / "conn"
    (prefix / "app-v1").mkdir(parents=True)
    (prefix / "app-v2").mkdir()
    (prefix / "app").symlink_to(prefix / "app-v2")
    (prefix / "app.prev").symlink_to(prefix / "app-v1")
    result = _run(INSTALL, ["--prefix", str(prefix), "--rollback"], _env(tmp_path))
    assert result.returncode == 0, result.stderr
    assert (prefix / "app").resolve() == (prefix / "app-v1").resolve()


def test_install_reads_prev_app_before_deleting_old_app():
    text = INSTALL.read_text(encoding="utf-8")
    assert text.index('PREV_APP="$(readlink') < text.index('rm -rf "$OLD_APP"')


def test_install_rollback_after_two_version_fixtures(tmp_path):
    """D5: состояние после двух установок: app-v1 -> app-v2, откат на v1."""
    prefix = tmp_path / "conn"
    (prefix / "app-v0.1.0").mkdir(parents=True)
    (prefix / "app-v0.2.0").mkdir()
    (prefix / "app").symlink_to(prefix / "app-v0.2.0")
    (prefix / "app.prev").symlink_to(prefix / "app-v0.1.0")
    result = _run(
        INSTALL, ["--prefix", str(prefix), "--rollback"], _env(tmp_path)
    )
    assert result.returncode == 0, result.stderr
    assert (prefix / "app").resolve() == (prefix / "app-v0.1.0").resolve()


def test_install_rollback_refuses_when_previous_is_current(tmp_path):
    """D5: app.prev на ту же версию — честный отказ, а не «успешный» no-op."""
    prefix = tmp_path / "conn"
    (prefix / "app-v1").mkdir(parents=True)
    (prefix / "app").symlink_to(prefix / "app-v1")
    (prefix / "app.prev").symlink_to(prefix / "app-v1")
    result = _run(
        INSTALL, ["--prefix", str(prefix), "--rollback"], _env(tmp_path)
    )
    assert result.returncode != 0
    assert "некуда" in result.stderr


def test_reinstall_same_version_keeps_distinct_app_prev():
    """D5: переустановка той же версии не перезаписывает app.prev собой."""
    text = INSTALL.read_text(encoding="utf-8")
    assert '"$PREV_APP" != "$APP_DIR"' in text


# ------------------------------------------------- D6: --purge не удаляет HOME

def test_uninstall_refuses_home_with_dot(tmp_path):
    result = _run(
        UNINSTALL,
        ["--dry-run", "--purge", "--prefix", f"{tmp_path}/."],
        _env(tmp_path),
    )
    assert result.returncode != 0
    assert "отказ" in result.stderr.lower() or "HOME" in result.stderr


def test_uninstall_refuses_ancestor_of_home(tmp_path):
    result = _run(
        UNINSTALL,
        ["--dry-run", "--purge", "--prefix", str(tmp_path.parent)],
        _env(tmp_path),
    )
    assert result.returncode != 0
    assert "предок" in result.stderr or "HOME" in result.stderr


def test_uninstall_accepts_prefix_inside_home(tmp_path):
    home = tmp_path / "home"
    conn = home / ".dsh" / "conn"
    conn.mkdir(parents=True)
    (conn / ".installed-by-dsh-conn").write_text("dsh-conn\n", encoding="utf-8")
    result = _run(
        UNINSTALL,
        ["--dry-run", "--purge", "--prefix", str(conn)],
        _env(home),
    )
    assert result.returncode == 0, result.stderr


def test_uninstall_refuses_purge_of_dsh_dir(tmp_path):
    """N1: `$CONN_HOME/..` — чужой `~/.dsh`, а не установка коннектора."""
    home = tmp_path / "home"
    conn = home / ".dsh" / "conn"
    conn.mkdir(parents=True)
    (conn / ".installed-by-dsh-conn").write_text("dsh-conn\n", encoding="utf-8")
    result = _run(
        UNINSTALL,
        ["--dry-run", "--purge", "--prefix", str(conn / "..")],
        _env(home),
    )
    assert result.returncode != 0
    assert "разрешён только" in result.stderr


def test_uninstall_refuses_purge_without_installer_marker(tmp_path):
    home = tmp_path / "home"
    conn = home / ".dsh" / "conn"
    conn.mkdir(parents=True)
    result = _run(
        UNINSTALL,
        ["--dry-run", "--purge", "--prefix", str(conn)],
        _env(home),
    )
    assert result.returncode != 0
    assert "не помечен" in result.stderr


def test_uninstall_purge_removes_only_conn_home(tmp_path):
    """N1: маркер есть — удаляется ровно CONN_HOME, соседний ~/.dsh цел."""
    home = tmp_path / "home"
    conn = home / ".dsh" / "conn"
    conn.mkdir(parents=True)
    (conn / ".installed-by-dsh-conn").write_text("dsh-conn\n", encoding="utf-8")
    (conn / "master.key").write_text("k", encoding="utf-8")
    profiles = home / ".dsh" / "profiles"
    profiles.mkdir()
    (profiles / "keep").write_text("x", encoding="utf-8")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("launchctl", "dsh"):
        tool = bin_dir / name
        tool.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        tool.chmod(0o755)
    result = _run(
        UNINSTALL,
        ["--purge", "--prefix", str(conn)],
        _env(home, PATH=f"{bin_dir}:{os.environ['PATH']}"),
    )
    assert result.returncode == 0, result.stderr
    assert not conn.exists()
    assert (profiles / "keep").read_text(encoding="utf-8") == "x"


def test_uninstall_refuses_purge_of_unrelated_tmp_path(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    unrelated = tmp_path / "x"
    unrelated.mkdir()
    (unrelated / ".installed-by-dsh-conn").write_text("x\n", encoding="utf-8")
    result = _run(
        UNINSTALL,
        ["--dry-run", "--purge", "--prefix", str(unrelated)],
        _env(home),
    )
    assert result.returncode != 0
    assert "разрешён только" in result.stderr


def test_install_chmods_only_directories_it_creates():
    text = INSTALL.read_text(encoding="utf-8")
    for var in ("PREFIX", "LOG_DIR"):
        marker = f'if [[ ! -d "${var}" ]]'
        start = text.index(marker)
        block = text[start:text.index("\nfi\n", start) + 4]
        assert f'chmod 700 "${var}"' in block, var
        assert text.count(f'chmod 700 "${var}"') == 1, var
    assert 'chmod 755 "$LOG_DIR"' not in text


def test_docs_no_reveal_and_real_mcp_port():
    """N3: доки не обещают несуществующий --reveal и не дают порт 8011."""
    for path in (
        ROOT / "AGENTS.md",
        ROOT / "docs" / "ARCHITECTURE.md",
        ROOT / "SECURITY.md",
    ):
        text = path.read_text(encoding="utf-8")
        assert "--reveal" not in text, path
        assert "8011" not in text, path
        assert "api.token" not in text, path
    assert "dsh plugin --profile desktop add" in (ROOT / "AGENTS.md").read_text(encoding="utf-8")


# ------------------------------------------------- D7: токен не в argv

def test_verify_passes_token_on_stdin_not_argv(tmp_path):
    home = tmp_path / "home"
    conn = home / ".dsh" / "conn"
    conn.mkdir(parents=True)
    (conn / "api-token").write_text("tok-D7\n", encoding="utf-8")
    bin_dir = tmp_path / "fakebin"
    bin_dir.mkdir()
    argv_log = tmp_path / "curl.argv"
    stdin_log = tmp_path / "curl.stdin"
    curl = bin_dir / "curl"
    curl.write_text(
        f"""#!/bin/sh
printf '%s\\n' "$*" >> {argv_log}
cat >> {stdin_log}
case "$*" in *providers*) printf '{{"providers": []}}';; esac
""",
        encoding="utf-8",
    )
    curl.chmod(0o755)
    node = bin_dir / "node"
    node.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    node.chmod(0o755)
    env = _env(
        home,
        CONN_HOME=str(conn),
        CURL_ARGV=str(argv_log),
        CURL_STDIN=str(stdin_log),
        CURL_LOG=str(argv_log),
    )
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    result = subprocess.run(
        ["bash", str(ROOT / "scripts" / "verify.sh")],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert "tok-D7" not in argv_log.read_text(encoding="utf-8")
    assert "tok-D7" in stdin_log.read_text(encoding="utf-8")


def test_install_and_wrapper_use_curl_stdin_config():
    install = INSTALL.read_text(encoding="utf-8")
    wrapper = (ROOT / "scripts" / "launchd" / "conn-api-run.sh").read_text(encoding="utf-8")
    assert "-K -" in install
    assert "-K -" in wrapper
    assert '-H "x-conn-token:' not in install
    assert '-H "x-conn-token:' not in wrapper


# ------------------------------------------------- D9: node не обязателен

def test_verify_checks_node_only_when_present(tmp_path):
    """N3: поведение — без node в PATH verify всё равно проходит."""
    import http.server  # noqa: F401  (проверка не должна требовать сеть)
    import socket

    home = tmp_path / "home"
    conn = home / ".dsh" / "conn"
    conn.mkdir(parents=True)
    (conn / "api-token").write_text("tok-node\n", encoding="utf-8")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    (conn / "conn.json").write_text(f'{{"apiPort": {port}}}\n', encoding="utf-8")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    curl = bin_dir / "curl"
    curl.write_text(
        '#!/bin/sh\n'
        'for a in "$@"; do\n'
        '  case "$a" in\n'
        '    */health) exit 0 ;;\n'
        '    */providers) printf \'{"providers":[{"code":"x"}]}\' ;;\n'
        '  esac\n'
        'done\nexit 0\n',
        encoding="utf-8",
    )
    curl.chmod(0o755)
    path = f"{bin_dir}:/bin:/usr/bin"
    assert subprocess.run(["bash", "-c", "command -v node"], env={"PATH": path}).returncode != 0
    result = subprocess.run(
        ["bash", str(ROOT / "scripts" / "verify.sh")],
        cwd=ROOT,
        env={**_env(home), "PATH": path},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "node нет" in result.stderr or "node нет" in result.stdout


def test_service_wants_network_online():
    """N3: `Wants=` именно в [Unit]; перенос в [Service] systemd игнорирует."""
    import configparser

    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.read(ROOT / "server" / "conn-api.service", encoding="utf-8")
    assert parser.has_section("Unit")
    assert "network-online.target" in parser["Unit"].get("Wants", "")
    assert "network-online.target" in parser["Unit"].get("After", "")
    assert "network-online.target" not in parser["Service"].get("Wants", "")


def test_uninstall_normalizes_nonexistent_path_with_dotdot(tmp_path):
    # `$HOME/foo/..` = HOME, но foo не существует: строковая проверка пропускала.
    result = _run(
        UNINSTALL,
        ["--dry-run", "--purge", "--prefix", f"{tmp_path}/foo/.."],
        _env(tmp_path),
    )
    assert result.returncode != 0, result.stdout


def test_launchd_waits_for_bootout_before_bootstrap():
    text = INSTALL.read_text(encoding="utf-8")
    block = text[text.index("install_launchd() {"):]
    block = block[:block.index("\n}\n")]
    assert "wait_bootout" in block
    assert block.index("wait_bootout \"$API_LABEL\"") < block.index("launchctl bootstrap")
