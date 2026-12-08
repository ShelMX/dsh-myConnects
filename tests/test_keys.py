"""A2 §4.5: порядок ключа мастера и права файлов.

Ключ: `CONN_MASTER_KEY` → `master.key` → старые `refs` (только чтение) → новый файл.
"""

from __future__ import annotations

import base64
import os

import pytest

import connctl


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CONN_HOME", raising=False)
    monkeypatch.delenv("CONN_MASTER_KEY", raising=False)
    monkeypatch.delenv("CONN_MASTER_KEY_FILE", raising=False)
    return home


def _key_file(home):
    return home / ".dsh" / "conn" / "master.key"


def test_key_is_created_0600_in_0700_dir(home):
    key = connctl.master_key()
    path = _key_file(home)
    assert path.exists()
    assert len(key) == 32
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    assert oct(path.parent.stat().st_mode & 0o777) == "0o700"


def test_key_is_stable_between_calls(home):
    first = connctl.master_key()
    second = connctl.master_key()
    assert first == second


def test_env_key_wins_and_no_file_is_created(home, monkeypatch):
    env_key = bytes(range(32))
    monkeypatch.setenv("CONN_MASTER_KEY", base64.b64encode(env_key).decode())
    assert connctl.master_key() == env_key
    assert not _key_file(home).exists()


def test_key_file_env_override(home, monkeypatch, tmp_path):
    path = tmp_path / "keys" / "master.key"
    monkeypatch.setenv("CONN_MASTER_KEY_FILE", str(path))
    connctl.master_key()
    assert path.exists()
    assert oct(path.stat().st_mode & 0o777) == "0o600"


def test_bad_env_key_is_one_line(home, monkeypatch):
    monkeypatch.setenv("CONN_MASTER_KEY", "не base64")
    with pytest.raises(SystemExit) as exc:
        connctl.master_key()
    assert "CONN_MASTER_KEY" in str(exc.value)
    assert "Traceback" not in str(exc.value)


def test_legacy_key_is_read_and_copied_not_rewritten(home):
    legacy_key = bytes(range(32))
    legacy = home / ".dsh" / ".credentials.yaml"
    legacy.parent.mkdir(parents=True)
    legacy.write_text(
        "refs:\n"
        f"  CONNECTORS_MASTER_KEY: {base64.b64encode(legacy_key).decode()}\n"
        "  OTHER_REF: keep-me\n",
        encoding="utf-8",
    )
    before = legacy.read_text(encoding="utf-8")
    before_stat = legacy.stat().st_mtime_ns

    assert connctl.master_key() == legacy_key
    assert legacy.read_text(encoding="utf-8") == before
    assert legacy.stat().st_mtime_ns == before_stat
    assert _key_file(home).read_text(encoding="utf-8").strip() == base64.b64encode(legacy_key).decode()


def test_legacy_without_key_falls_through_to_new_file(home):
    legacy = home / ".dsh" / ".credentials.yaml"
    legacy.parent.mkdir(parents=True)
    legacy.write_text("refs:\n  OTHER_REF: x\n", encoding="utf-8")
    key = connctl.master_key()
    assert len(key) == 32
    assert _key_file(home).exists()
