"""Корневые сертификаты: файл в репозитории и шаг установки.

Повод: 2026-12-08 проверка MAX на macOS падала `curl: (60) unable to get local
issuer certificate` — platform-api2.max.ru подписан корнем Минцифры, которого нет
в хранилище macOS. Ошибка выглядела как сеть, а не как сертификат.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CERT = REPO / "server" / "certs" / "russian-trusted-root.pem"
INSTALL = REPO / "scripts" / "install.sh"


def test_certificate_is_a_single_pem_block():
    text = CERT.read_text(encoding="utf-8")
    assert text.count("-----BEGIN CERTIFICATE-----") == 1
    assert text.count("-----END CERTIFICATE-----") == 1


def test_certificate_parses_and_is_a_ca():
    """Проверка без cryptography: openssl есть в системе и на раннере CI."""
    out = subprocess.run(
        ["openssl", "x509", "-in", str(CERT), "-noout", "-subject", "-text"],
        capture_output=True,
        text=True,
    )
    assert out.returncode == 0, out.stderr
    assert "Russian Trusted Root CA" in out.stdout
    assert re.search(r"CA:TRUE", out.stdout), "корневой сертификат обязан быть CA:TRUE"


def test_installer_builds_bundle_and_registers_it():
    text = INSTALL.read_text(encoding="utf-8")
    assert "install_ca_bundle()" in text
    assert 'ca-bundle.pem' in text
    assert "caBundle" in text, "путь бандла должен попадать в conn.json"
    assert re.search(r"^install_ca_bundle$", text, re.M), "шаг должен вызываться при установке"
    # Каталог сертификатов в собранном приложении — server/certs, а не certs:
    # ошибка в этом пути уже стоила часа диагностики (бандл собирался без корня).
    assert '"$APP_DIR"/server/certs/*.pem' in text


def test_system_bundle_path_is_chosen_per_os():
    text = INSTALL.read_text(encoding="utf-8")
    assert "/etc/ssl/cert.pem" in text  # macOS
    assert "/etc/ssl/certs/ca-certificates.crt" in text  # Debian/Ubuntu
