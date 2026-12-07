#!/usr/bin/env python3
"""connctl — реестр подключений к внешним сервисам на станции.

Секреты шифруются AES-256-GCM ключом из ~/.dsh/.credentials.yaml (refs.
CONNECTORS_MASTER_KEY) и лежат в базе только шифртекстом. Расшифровка — здесь,
в базе ключа нет.

    connctl.py providers
    connctl.py list [--all]
    connctl.py add brevo "Таймс: рассылка" --scope common --transport direct
    connctl.py secret <id|provider:label> BREVO_API_KEY --stdin
    connctl.py show <id|provider:label>
    connctl.py scope <id> personal --user owner
    connctl.py transport <id> vps
    connctl.py check <id|provider:label> [--all]
    connctl.py audit [-n 20]
    connctl.py rm <id>
"""

from __future__ import annotations

import argparse
import base64
import imaplib
import json
import time
import os
import re
import secrets as pysecrets
import smtplib
import socket
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import sys
from pathlib import Path

import psycopg2
import psycopg2.extras
import yaml
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

CREDS = Path.home() / ".dsh" / ".credentials.yaml"
SUPABASE_ENV = Path("/home/user/supabase-docker/supabase/docker/.env")
SOCKS = "127.0.0.1:1080"
CURL_TIMEOUT = 12
SMTP_TIMEOUT = 12

# Российские сервисы (MAX, Яндекс, ВК) подписываются корнем Минцифры, которого нет в
# системном хранилище Debian. Без него curl падает на проверке цепочки, и проверка
# токена выглядит как «сеть», а не как «401». Файл собирает deploy.sh: системный
# бандл + Russian Trusted Root CA.
CA_BUNDLE = Path(__file__).resolve().parent / "ca-bundle.pem"


# ---------------------------------------------------------------- ключ и шифр

def master_key() -> bytes:
    """Ключ из refs; при первом запуске создаётся и записывается туда же."""
    data = yaml.safe_load(CREDS.read_text(encoding="utf-8")) if CREDS.exists() else {}
    data = data or {}
    refs = data.setdefault("refs", {})
    key_b64 = refs.get("CONNECTORS_MASTER_KEY")
    if not key_b64:
        key_b64 = base64.b64encode(pysecrets.token_bytes(32)).decode()
        refs["CONNECTORS_MASTER_KEY"] = key_b64
        CREDS.parent.mkdir(parents=True, exist_ok=True)
        CREDS.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
        os.chmod(CREDS, 0o600)
    return base64.b64decode(key_b64)


def encrypt(plain: str) -> str:
    aes = AESGCM(master_key())
    nonce = pysecrets.token_bytes(12)
    ct = aes.encrypt(nonce, plain.encode(), None)
    return "v1:" + base64.b64encode(nonce + ct).decode()


def decrypt(blob: str) -> str:
    raw = base64.b64decode(blob.split(":", 1)[1])
    return AESGCM(master_key()).decrypt(raw[:12], raw[12:], None).decode()


def hint_of(value: str) -> str:
    if len(value) <= 6:
        return "…" + value[-2:]
    return f"…{value[-4:]}"


# --------------------------------------------------------------------- база

def dsn() -> str:
    if os.environ.get("CONN_DSN"):
        return os.environ["CONN_DSN"]
    password = None
    if SUPABASE_ENV.exists():
        for line in SUPABASE_ENV.read_text(encoding="utf-8").splitlines():
            if line.startswith("POSTGRES_PASSWORD="):
                password = line.split("=", 1)[1].strip()
    if not password:
        raise SystemExit(
            "нет пароля Postgres: задайте CONN_DSN или убедитесь, что "
            f"{SUPABASE_ENV} содержит POSTGRES_PASSWORD"
        )
    # 5433 — Supavisor: он требует арендатора в имени пользователя (`postgres.rtx`),
    # иначе отвечает «no tenant identifier provided» и это выглядит как падение базы.
    return f"postgresql://postgres.rtx:{password}@127.0.0.1:5433/postgres"  # secret-scan: ignore — пароль из CONN_DB_PASSWORD, здесь шаблон


def db():
    conn = psycopg2.connect(dsn())
    conn.autocommit = True
    return conn


def audit(cur, action: str, connection: str | None, detail: dict) -> None:
    cur.execute(
        "insert into conn.audit (actor, action, connection, detail) values (%s,%s,%s,%s)",
        (os.environ.get("CONN_ACTOR", "owner"), action, connection, json.dumps(detail, ensure_ascii=False)),
    )


def resolve(cur, ref: str) -> dict:
    """id / provider:label / просто provider (если подключение одно)."""
    cur.execute(
        "select c.id::text, c.provider, c.label, c.scope_kind, c.transport, c.settings, c.status "
        "from conn.connections c where c.id::text = %s or (c.provider || ':' || c.label) = %s",
        (ref, ref),
    )
    row = cur.fetchone()
    if row:
        return dict(zip(("id", "provider", "label", "scope", "transport", "settings", "status"), row))
    cur.execute(
        "select c.id::text, c.provider, c.label, c.scope_kind, c.transport, c.settings, c.status "
        "from conn.connections c where c.provider = %s order by c.created_at",
        (ref,),
    )
    rows = cur.fetchall()
    if len(rows) == 1:
        return dict(zip(("id", "provider", "label", "scope", "transport", "settings", "status"), rows[0]))
    if not rows:
        # Третья форма: одна метка без провайдера — «git», «brevo Times».
        cur.execute(
            "select c.id::text, c.provider, c.label, c.scope_kind, c.transport, c.settings, c.status "
            "from conn.connections c where c.label = %s order by c.created_at",
            (ref,),
        )
        by_label = cur.fetchall()
        if len(by_label) == 1:
            return dict(zip(("id", "provider", "label", "scope", "transport", "settings", "status"), by_label[0]))
        if len(by_label) > 1:
            raise SystemExit(f"метка {ref} есть у нескольких подключений — укажите <провайдер>:<метка>")
        raise SystemExit(f"подключение не найдено: {ref}")
    raise SystemExit(f"подключений несколько ({len(rows)}), уточните: {ref}:<label>")


def secrets_of(cur, connection: str) -> dict[str, str]:
    cur.execute("select name, cipher from conn.secrets where connection = %s", (connection,))
    return {name: decrypt(blob) for name, blob in cur.fetchall()}


# ------------------------------------------------------------------ проверки

CHECKS = {
    "brevo": {"url": "https://api.brevo.com/v3/account", "header": ("api-key", "BREVO_API_KEY")},
    "github": {"url": "https://api.github.com/user", "header": ("Authorization", "Bearer {TOKEN}")},
    "telegram-bots": {"url": "https://api.telegram.org/bot{TOKEN}/getMe"},
    "yandex-search": {"url": "https://api.wordstat.yandex.net/v1/topRequests", "header": ("Authorization", "Api-Key {API_KEY}")},
    # MAX Bot API: токен идёт в заголовке Authorization как есть, без префикса Bearer.
    "max-bots": {"url": "https://platform-api2.max.ru/me", "header": ("Authorization", "{BOT_TOKEN}")},
}


def save_secret(cur, connection: str, name: str, value: str) -> str:
    """Положить секрет в реестр (шифруется AES-256-GCM, наружу отдаётся только подсказка)."""
    blob = encrypt(value)
    cur.execute(
        "insert into conn.secrets (connection, name, cipher, hint) values (%s,%s,%s,%s) "
        "on conflict (connection, name) do update set cipher = excluded.cipher, hint = excluded.hint, rotated_at = now()",
        (connection, name, blob, hint_of(value)),
    )
    audit(cur, "secret.set", connection, {"name": name, "hint": hint_of(value), "via": "save_secret"})
    return hint_of(value)


def http_check(provider: str, conn: dict, values: dict[str, str]) -> tuple[bool, str, int | None]:
    spec = CHECKS.get(provider)
    if spec is None:
        return False, "проверка не настроена: у своей интеграции проверьте вручную", None
    # Плейсхолдер в шаблоне короче имени поля: {TOKEN} ← BOT_TOKEN, {API_KEY} ← API_KEY.
    subs = dict(values)
    for name, value in values.items():
        subs.setdefault(name.split("_")[-1], value)
    url = spec["url"]
    for name, value in subs.items():
        url = url.replace("{" + name + "}", value)
    if "{" in url:
        return False, "нет секрета для проверки", None
    cmd = ["curl", "-sS", "-o", "/dev/null", "-w", "%{http_code}", "-m", str(CURL_TIMEOUT)]
    if CA_BUNDLE.exists():
        cmd += ["--cacert", str(CA_BUNDLE)]
    if conn["transport"] == "vps":
        cmd += ["--socks5-hostname", SOCKS]
    header = spec.get("header")
    if header:
        name, template = header
        value = template.format(**subs)
        if "{" in value:
            return False, f"нет секрета {name}", None
        cmd += ["-H", f"{name}: {value}"]
    args = cmd + [url]
    proc = subprocess.run(args, capture_output=True, text=True)
    code_text = (proc.stdout or "").strip()
    if proc.returncode != 0:
        return False, f"сеть: {proc.stderr.strip()[:120]}", None
    code = int(code_text) if code_text.isdigit() else 0
    if 200 <= code < 300:
        return True, f"HTTP {code}", code
    if code in (401, 403):
        return False, f"HTTP {code}: ключ отвергнут или без прав", code
    return False, f"HTTP {code}", code


def port_check(conn: dict, values: dict[str, str]) -> tuple[bool, str, None]:
    host = values.get("SSH_HOST", "82.40.23.38")
    port = int(values.get("SSH_PORT", "2222"))
    try:
        with socket.create_connection((host, port), timeout=8):
            return True, f"TCP {host}:{port} открыт", None
    except OSError as exc:
        return False, f"TCP {host}:{port}: {exc}", None


def smtp_check(provider: str, values: dict[str, str]) -> tuple[bool, str, int | None]:
    """Проверяет не баннер, а вход: без AUTH сервер отвечает 220 и любой пароль «работает».
    Порт 465 — implicit TLS (SMTP_SSL), 587 — STARTTLS. Перепутать их значит получить
    «Connection unexpectedly closed» на рабочем пароле."""
    hosts = {"gmail": ("smtp.gmail.com", 465), "yandex-mail": ("smtp.yandex.ru", 465),
             "brevo": ("smtp-relay.brevo.com", 587)}
    host, port = hosts.get(provider, ("smtp.gmail.com", 465))
    login = (values.get("BREVO_LOGIN") or values.get("SMTP_LOGIN") or values.get("LOGIN")
             or values.get("GMAIL_LOGIN") or "")
    password = (values.get("BREVO_SMTP_KEY") or values.get("SMTP_PASSWORD") or values.get("APP_PASSWORD")
                or values.get("GMAIL_APP_PASSWORD") or "")
    if not login or not password:
        return False, "нет секретов: нужен логин и пароль приложения", None
    try:
        if port == 465:
            client = smtplib.SMTP_SSL(host, port, timeout=SMTP_TIMEOUT)
        else:
            client = smtplib.SMTP(host, port, timeout=SMTP_TIMEOUT)
            client.ehlo()
            client.starttls()
            client.ehlo()
        code, answer = client.login(login, password)
        client.quit()
        return bool(code == 235), f"SMTP AUTH принят на {host}:{port}: отправка возможна", code
    except smtplib.SMTPAuthenticationError as exc:
        return False, f"SMTP {host}:{port}: пароль отвергнут ({exc.smtp_code})", exc.smtp_code
    except (OSError, smtplib.SMTPException) as exc:
        return False, f"SMTP {host}:{port}: {type(exc).__name__}: {str(exc)[:90]}", None



def gmail_check(values: dict[str, str]) -> tuple[bool, str, int | None]:
    """Gmail без OAuth: пароль приложения проверяется входом в IMAP (993).
    SMTP с этого хоста Google закрывает на этапе AUTH, поэтому проверяем IMAP:
    он подтверждает те же креды и тот же аккаунт."""
    login = values.get("GMAIL_LOGIN") or values.get("LOGIN") or ""
    password = values.get("GMAIL_APP_PASSWORD") or values.get("APP_PASSWORD") or ""
    if not login or not password:
        return False, "нет секретов: GMAIL_LOGIN и GMAIL_APP_PASSWORD (пароль приложения)", None
    try:
        box = imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=SMTP_TIMEOUT)
    except (OSError, imaplib.IMAP4.error) as exc:
        return False, f"IMAP imap.gmail.com:993: {type(exc).__name__}: {str(exc)[:80]}", None
    try:
        box.login(login, password)
        box.logout()
        return True, f"IMAP вход принят для {login}: почта доступна", None
    except imaplib.IMAP4.error as exc:
        return False, f"пароль приложения отвергнут: {str(exc)[:80]}", None

def yandex_mail_check(values: dict[str, str]) -> tuple[bool, str, int | None]:
    """Яндекс.Почта по OAuth: приложение с правом mail:smtp логинится в SMTP через XOAUTH2.
    Пароль приложения — второй путь, он остаётся для совместимости со старыми записями."""
    token = values.get("OAUTH_TOKEN") or ""
    login = values.get("CLIENT_LOGIN") or values.get("LOGIN") or ""
    if token and login:
        cmd = ["curl", "-sS", "-o", "/dev/null", "-w", "%{http_code}", "-m", str(CURL_TIMEOUT),
               "-H", f"Authorization: OAuth {token}", "https://login.yandex.ru/info?format=json"]
        if CA_BUNDLE.exists():
            cmd += ["--cacert", str(CA_BUNDLE)]
        probe = subprocess.run(cmd, capture_output=True, text=True)
        if (probe.stdout or "").strip() not in ("200",):
            return False, f"OAuth-токен не принят Яндексом (HTTP {(probe.stdout or '').strip()})", None
        try:
            client = smtplib.SMTP_SSL("smtp.yandex.ru", 465, timeout=SMTP_TIMEOUT)
            payload = base64.b64encode(
                f"user={login}\x01auth=Bearer {token}\x01\x01".encode("utf-8")
            ).decode("ascii")
            code, answer = client.docmd("AUTH", f"XOAUTH2 {payload}")
            client.quit()
        except (OSError, smtplib.SMTPException) as exc:
            return False, f"SMTP smtp.yandex.ru:465: {type(exc).__name__}: {str(exc)[:80]}", None
        if code == 235:
            return True, f"SMTP XOAUTH2 принят для {login}: отправка возможна", code
        if code == 535:
            return False, ("OAuth-токен не принят почтой (535): у приложения нет права "
                           "mail:smtp или токен выпущен другим приложением"), code
        return False, f"SMTP XOAUTH2 ответил {code}", code
    if values.get("APP_PASSWORD") and login:
        return smtp_check("yandex-mail", values)
    return False, "нет секретов: OAUTH_TOKEN + CLIENT_LOGIN (или LOGIN + APP_PASSWORD)", None


def cloudflare_check(values: dict[str, str]) -> tuple[bool, str, int | None]:
    """Токен Cloudflare: /user/tokens/verify говорит, активен ли токен."""
    token = values.get("CF_API_TOKEN") or ""
    if not token:
        return False, "нет секрета: CF_API_TOKEN", None
    request = urllib.request.Request(
        "https://api.cloudflare.com/client/v4/user/tokens/verify",
        headers={"Authorization": f"Bearer {token}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=CURL_TIMEOUT) as answer:
            code = answer.status
            payload = json.loads(answer.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        code = exc.code
        try:
            payload = json.loads(exc.read().decode("utf-8") or "{}")
        except ValueError:
            payload = {}
    except (urllib.error.URLError, OSError) as exc:
        return False, f"api.cloudflare.com: {type(exc).__name__}: {str(exc)[:80]}", None
    if code == 200 and payload.get("success"):
        return True, "токен Cloudflare активен", 200
    errors = payload.get("errors") or []
    note = errors[0].get("message") if errors and isinstance(errors[0], dict) else "токен отвергнут"
    return False, f"токен Cloudflare отвергнут: {note}", code


def yandex_check(values: dict[str, str]) -> tuple[bool, str, int | None]:
    """Любой OAuth-токен Яндекса (почта, Директ, Путешествия, Маркет, Календарь) проверяется
    одним бесплатным запросом: login.yandex.ru/info отдаёт логин владельца токена."""
    token = values.get("OAUTH_TOKEN") or values.get("TOKEN") or ""
    if not token:
        return False, "нет секретов: OAUTH_TOKEN", None
    cmd = ["curl", "-sS", "-w", "\n%{http_code}", "-m", str(CURL_TIMEOUT)]
    if CA_BUNDLE.exists():
        cmd += ["--cacert", str(CA_BUNDLE)]
    cmd += ["-H", f"Authorization: OAuth {token}", "https://login.yandex.ru/info?format=json"]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        return False, f"сеть: {proc.stderr.strip()[:120]}", None
    body, _, code_text = (proc.stdout or "").rpartition("\n")
    code = int(code_text) if code_text.strip().isdigit() else 0
    if code == 200:
        try:
            login = json.loads(body or "{}").get("login") or "?"
        except ValueError:
            login = "?"
        return True, f"HTTP 200: токен действителен, логин {login}", code
    if code in (401, 403):
        return False, f"HTTP {code}: токен отвергнут", code
    return False, f"HTTP {code}", code


def yandex_search_check(values: dict[str, str]) -> tuple[bool, str, int | None]:
    """Yandex Cloud Search API v2: ключ сервисного аккаунта в заголовке Api-Key.
    Ошибка сертификата из старой проверки шла от api.wordstat.yandex.net, который
    требует OAuth-токен, а не Api-Key."""
    key = values.get("API_KEY") or ""
    folder = values.get("FOLDER_ID") or ""
    if not key or not folder:
        return False, "нет секретов: API_KEY и FOLDER_ID", None
    payload = json.dumps({"query": {"searchType": "SEARCH_TYPE_RU", "queryText": "test", "page": "0"}})
    cmd = ["curl", "-sS", "-o", "/dev/null", "-w", "%{http_code}", "-m", str(CURL_TIMEOUT),
           "-X", "POST", "-H", f"Authorization: Api-Key {key}", "-H", "content-type: application/json",
           "-d", payload, "https://searchapi.api.cloud.yandex.net/v2/web/search"]
    if CA_BUNDLE.exists():
        cmd += ["--cacert", str(CA_BUNDLE)]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        return False, f"сеть: {proc.stderr.strip()[:120]}", None
    code = int((proc.stdout or "0").strip() or 0)
    if 200 <= code < 300:
        return True, f"HTTP {code}: ключ принят, поиск доступен", code
    if code in (401, 403):
        return False, f"HTTP {code}: ключ отвергнут или у ключа нет роли search-api.editor", code
    return False, f"HTTP {code} (папка {folder[:6]}…)", code


def travelpayouts_check(values: dict[str, str]) -> tuple[bool, str, int | None]:
    token = values.get("TOKEN") or ""
    if not token:
        return False, "нет секретов: TOKEN", None
    cmd = ["curl", "-sS", "-o", "/dev/null", "-w", "%{http_code}", "-m", str(CURL_TIMEOUT),
           "-H", f"X-Access-Token: {token}",
           "https://api.travelpayouts.com/v1/city-directions?origin=MOW&currency=rub"]
    if CA_BUNDLE.exists():
        cmd += ["--cacert", str(CA_BUNDLE)]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        return False, f"сеть: {proc.stderr.strip()[:120]}", None
    code = int((proc.stdout or "0").strip() or 0)
    if code == 200:
        return True, "HTTP 200: токен принят, API отвечает", code
    if code in (401, 403):
        return False, f"HTTP {code}: токен отвергнут", code
    return False, f"HTTP {code}", code


def vk_check(values: dict[str, str]) -> tuple[bool, str, int | None]:
    token = values.get("ACCESS_TOKEN") or ""
    if not token:
        return False, "нет секретов: ACCESS_TOKEN", None
    cmd = ["curl", "-sS", "-m", str(CURL_TIMEOUT),
           "https://api.vk.com/method/users.get?access_token=" + token + "&v=5.199"]
    if CA_BUNDLE.exists():
        cmd += ["--cacert", str(CA_BUNDLE)]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        return False, f"сеть: {proc.stderr.strip()[:120]}", None
    try:
        payload = json.loads(proc.stdout or "{}")
    except ValueError:
        return False, "ответ не JSON", None
    if "response" in payload:
        return True, "токен принят, метод users.get вернул профиль", 200
    error = payload.get("error") or {}
    return False, f"VK error {error.get('error_code')}: {str(error.get('error_msg'))[:80]}", error.get("error_code")


def yandex_disk_check(values: dict[str, str]) -> tuple[bool, str, int | None]:
    token = values.get("OAUTH_TOKEN") or ""
    if not token:
        return False, "нет секретов: OAUTH_TOKEN", None
    cmd = ["curl", "-sS", "-o", "/dev/null", "-w", "%{http_code}", "-m", str(CURL_TIMEOUT),
           "-H", f"Authorization: OAuth {token}", "https://cloud-api.yandex.net/v1/disk/"]
    if CA_BUNDLE.exists():
        cmd += ["--cacert", str(CA_BUNDLE)]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        return False, f"сеть: {proc.stderr.strip()[:120]}", None
    code = int((proc.stdout or "0").strip() or 0)
    if code == 200:
        return True, "HTTP 200: доступ к Диску есть", code
    if code in (401, 403):
        return False, f"HTTP {code}: токен отвергнут или нет доступа к Диску", code
    return False, f"HTTP {code}", code


def brevo_check(values: dict[str, str]) -> tuple[bool, str, int | None]:
    """У Brevo два разных ключа: API-ключ (xkeysib…) и SMTP-ключ. Отправка работает по SMTP,
    поэтому сначала пробуем SMTP-пару, и только потом API-ключ как признак живого доступа."""
    if values.get("BREVO_SMTP_KEY") and values.get("BREVO_LOGIN"):
        return smtp_check("brevo", values)
    api = values.get("BREVO_API_KEY")
    if not api:
        return False, "нет секретов: BREVO_LOGIN + BREVO_SMTP_KEY (или BREVO_API_KEY)", None
    ok, note, code = http_check("brevo", {"transport": "direct"}, {"BREVO_API_KEY": api})
    if ok:
        return True, note, code
    return False, f"{note}; для отправки нужен SMTP-ключ: BREVO_LOGIN + BREVO_SMTP_KEY", code


def google_check(values: dict[str, str]) -> tuple[bool, str, int | None]:
    """Обмен refresh-токена на access-токен: единственный надёжный признак, что набор
    кредов рабочий. Сам refresh-токен никуда не печатается."""
    need = ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REFRESH_TOKEN")
    missing = [name for name in need if not values.get(name)]
    if missing:
        return False, f"нет секретов: {', '.join(missing)}", None
    data = urllib.parse.urlencode({
        "client_id": values["GOOGLE_CLIENT_ID"],
        "client_secret": values["GOOGLE_CLIENT_SECRET"],
        "refresh_token": values["GOOGLE_REFRESH_TOKEN"],
        "grant_type": "refresh_token",
    }).encode()
    req = urllib.request.Request("https://oauth2.googleapis.com/token", data=data, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=CURL_TIMEOUT) as answer:
            payload = json.loads(answer.read() or b"{}")
            return True, f"access-токен получен (expires_in {payload.get('expires_in')} s)", 200
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        try:
            reason = json.loads(body).get("error_description") or json.loads(body).get("error") or body
        except ValueError:
            reason = body
        return False, f"HTTP {exc.code}: {str(reason)[:120]}", exc.code
    except OSError as exc:
        return False, f"сеть: {exc}", None


def run_check(cur, conn: dict) -> tuple[bool, str, int | None]:
    provider = conn["provider"]
    values = secrets_of(cur, conn["id"])
    if provider == "vps":
        ok, note, _ = port_check(conn, values)
        return ok, note, None
    if provider == "gmail":
        if values.get("GOOGLE_REFRESH_TOKEN") or values.get("OAUTH_TOKEN"):
            return google_check(values)
        return gmail_check(values)
    if provider in ("google-workspace", "google-drive", "calendar"):
        return google_check(values)
    if provider == "brevo":
        return brevo_check(values)
    if provider == "cloudflare":
        return cloudflare_check(values)
    if provider == "yandex-mail":
        return yandex_mail_check(values)
    if provider == "yandex-search":
        return yandex_search_check(values)
    if provider in ("yandex-direct", "yandex-travel", "yandex-market", "yandex-calendar"):
        return yandex_check(values)
    if provider == "yandex-disk":
        return yandex_disk_check(values)
    if provider == "travelpayouts":
        return travelpayouts_check(values)
    if provider == "vk":
        return vk_check(values)
    return http_check(provider, conn, values)


# -------------------------------------------------------------------- вывод

def print_table(rows: list[tuple], headers: list[str]) -> None:
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(str(cell)))
    print("  ".join(h.ljust(widths[i]) for i, h in enumerate(headers)))
    print("  ".join("-" * w for w in widths))
    for row in rows:
        print("  ".join(str(cell).ljust(widths[i]) for i, cell in enumerate(row)))


# -------------------------------------------------------------------- команды

def cmd_providers(cur, args) -> int:
    """Каталог провайдеров: что это, сколько полей и где читать контракт с поддержкой."""
    cur.execute(
        "select code, title, category, transport, array_length(secret_fields,1), "
        "coalesce(docs_url,''), coalesce(support_note,'') "
        "from conn.providers order by category, code"
    )
    rows = []
    for code, title, category, transport, n, docs, note in cur.fetchall():
        rows.append((code, title, category, transport, n, docs, note[:60]))
    print_table(rows, ["код", "название", "категория", "транспорт", "полей", "документация", "поддержка"])
    if getattr(args, "long", False):
        cur.execute("select code, coalesce(support_url,'') from conn.providers order by category, code")
        for code, url in cur.fetchall():
            print(f"{code}: {url}")
    return 0


def cmd_ops(cur, args) -> int:
    """Операции провайдера: чем разрешено пользоваться, какой стороной и с каким лимитом."""
    where, params = "", []
    if getattr(args, "provider", None):
        where, params = "where provider_code = %s", [args.provider]
    cur.execute(
        "select provider_code, op_id, title, side, service_limit from conn.operations "
        f"{where} order by provider_code, side desc, op_id", params)
    rows = []
    for provider, op, title, side, limit in cur.fetchall():
        lim = limit or {}
        text = ", ".join(f"{k}={v}" for k, v in lim.items() if k != "checked") or "—"
        rows.append((provider, op, title, side, text))
    print_table(rows, ["провайдер", "операция", "название", "сторона", "лимит сервиса"])
    return 0


def cmd_list(cur, args) -> int:
    cur.execute(
        "select c.id::text, c.provider, c.label, c.scope_kind, c.transport, c.status, count(s.name) "
        "from conn.connections c left join conn.secrets s on s.connection = c.id "
        "group by c.id order by c.provider, c.label"
    )
    rows = [(r[0][:8], r[1], r[2], r[3], r[4], r[5], r[6]) for r in cur.fetchall()]
    if not rows:
        print("подключений нет: добавьте через add")
        return 0
    print_table(rows, ["id", "провайдер", "метка", "область", "транспорт", "статус", "секретов"])
    return 0


def cmd_add(cur, args) -> int:
    cur.execute("select transport, secret_fields from conn.providers where code = %s", (args.provider,))
    row = cur.fetchone()
    if not row:
        raise SystemExit(f"неизвестный провайдер: {args.provider}")
    default_transport, fields = row
    transport = args.transport or default_transport
    settings = {}
    for item in args.set or []:
        key, _, value = item.partition("=")
        settings[key] = value
    cur.execute(
        "insert into conn.connections (provider, label, scope_kind, owner_user, transport, settings) "
        "values (%s,%s,%s,%s,%s,%s) returning id::text",
        (args.provider, args.label, args.scope, args.owner, transport, json.dumps(settings, ensure_ascii=False)),
    )
    new_id = cur.fetchone()[0]
    if args.scope == "personal":
        cur.execute("insert into conn.access (connection, user_id) values (%s,%s) on conflict do nothing", (new_id, args.owner))
    audit(cur, "connection.add", new_id, {"provider": args.provider, "label": args.label, "fields": fields})
    print(f"добавлено: {new_id}  {args.provider}:{args.label}")
    print("поля секретов: " + ", ".join(fields or []))
    return 0


def cmd_secret(cur, args) -> int:
    conn = resolve(cur, args.ref)
    value = sys.stdin.readline().strip() if args.stdin else args.value
    if not value:
        raise SystemExit("пустое значение секрета")
    hint = save_secret(cur, conn["id"], args.name, value)
    print(f"секрет {args.name} сохранён для {conn['provider']}:{conn['label']} ({hint})")
    return 0


def cmd_show(cur, args) -> int:
    conn = resolve(cur, args.ref)
    cur.execute("select name, hint, created_at, rotated_at from conn.secrets where connection = %s order by name", (conn["id"],))
    rows = [(name, hint, str(created)[:16], str(rotated)[:16] if rotated else "—") for name, hint, created, rotated in cur.fetchall()]
    print(f"{conn['provider']}:{conn['label']}  id={conn['id']}")
    print(f"область: {conn['scope']}   транспорт: {conn['transport']}   статус: {conn['status']}")
    if rows:
        print_table(rows, ["секрет", "хвост", "создан", "обновлён"])
    else:
        print("секретов нет")
    cur.execute("select name from conn.providers p, unnest(p.secret_fields) name where p.code = %s", (conn["provider"],))
    print("ожидаются: " + ", ".join(r[0] for r in cur.fetchall()))
    return 0


def cmd_scope(cur, args) -> int:
    conn = resolve(cur, args.ref)
    cur.execute("update conn.connections set scope_kind = %s, updated_at = now() where id = %s", (args.kind, conn["id"]))
    if args.kind == "personal" and args.user:
        cur.execute("insert into conn.access (connection, user_id) values (%s,%s) on conflict do nothing", (conn["id"], args.user))
    if args.kind == "common":
        cur.execute("delete from conn.access where connection = %s", (conn["id"],))
    audit(cur, "connection.scope", conn["id"], {"kind": args.kind, "user": args.user})
    print(f"область: {args.kind}")
    return 0


def cmd_transport(cur, args) -> int:
    conn = resolve(cur, args.ref)
    cur.execute("update conn.connections set transport = %s, updated_at = now() where id = %s", (args.kind, conn["id"]))
    audit(cur, "connection.transport", conn["id"], {"transport": args.kind})
    print(f"транспорт: {args.kind}" + ("  (через SOCKS5 " + SOCKS + ")" if args.kind == "vps" else ""))
    return 0


def cmd_check(cur, args) -> int:
    refs = [args.ref] if args.ref else []
    if args.all:
        cur.execute("select id::text from conn.connections")
        refs = [r[0] for r in cur.fetchall()]
    if not refs:
        raise SystemExit("укажите id или --all")
    bad = 0
    for ref in refs:
        conn = resolve(cur, ref)
        ok, note, ms_code = run_check(cur, conn)
        cur.execute(
            "update conn.connections set status = %s, last_check_at = now(), last_check_note = %s, updated_at = now() where id = %s",
            ("ok" if ok else "fail", note, conn["id"]),
        )
        cur.execute("insert into conn.checks (connection, ok, note) values (%s,%s,%s)", (conn["id"], ok, note))
        audit(cur, "check", conn["id"], {"ok": ok, "note": note})
        mark = "OK  " if ok else "FAIL"
        print(f"{mark} {conn['provider']}:{conn['label']}  {note}")
        bad += 0 if ok else 1
    return 0 if bad == 0 else 1


def cmd_audit(cur, args) -> int:
    cur.execute("select at, actor, action, coalesce(connection::text,''), detail from conn.audit order by id desc limit %s", (args.n,))
    rows = [(str(at)[:19], actor, action, cid[:8], json.dumps(detail, ensure_ascii=False)[:60]) for at, actor, action, cid, detail in cur.fetchall()]
    print_table(rows, ["когда", "кто", "что", "коннект", "детали"])
    return 0


def cmd_rm(cur, args) -> int:
    conn = resolve(cur, args.ref)
    cur.execute("delete from conn.connections where id = %s", (conn["id"],))
    audit(cur, "connection.remove", None, {"label": f"{conn['provider']}:{conn['label']}", "id": conn["id"]})
    print(f"удалено: {conn['provider']}:{conn['label']}")
    return 0


def cmd_push(cur, args) -> int:
    """Отправить коммиты в GitHub, не показывая токен агенту.

    Токен живёт только в реестре: команда подставляет его в URL удалённого
    репозитория на время одного `git push`, затем возвращает чистый адрес.
    Так агент получает возможность, а не секрет.
    """
    conn = resolve(cur, args.connection)
    if conn["provider"] != "github":
        raise SystemExit(f"коннект {conn['label']} — провайдер {conn['provider']}, а нужен github")
    work = Path(args.dir).expanduser().resolve()
    if not (work / ".git").is_dir():
        raise SystemExit(f"{work} — не git-репозиторий")
    def git(*argv, env_extra=None):
        env = os.environ.copy()
        env["GIT_TERMINAL_PROMPT"] = "0"
        if env_extra:
            env.update(env_extra)
        return subprocess.run(["git", "-C", str(work), *argv], capture_output=True, text=True, env=env, timeout=300)

    branch = args.branch or git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip() or "main"
    if branch == "HEAD":
        raise SystemExit("не удалось определить ветку — задайте --branch")
    clean_remote = git("remote", "get-url", "origin").stdout.strip()
    m = re.search(r"github\.com[:/]+([^/]+)/([^/\s]+?)(?:\.git)?$", clean_remote or "")
    if not m:
        raise SystemExit(f"origin не похож на GitHub: {clean_remote or '—'}")
    repo = args.repo or f"{m.group(1)}/{m.group(2)}"
    token = secrets_of(cur, conn["id"]).get("TOKEN", "")
    if not token:
        raise SystemExit("в коннекте нет секрета TOKEN")
    url = f"https://x-access-token:{token}@github.com/{repo}.git"

    started = time.monotonic()
    try:
        git("remote", "set-url", "origin", url)
        res = git("push", "origin", f"HEAD:refs/heads/{branch}")
    finally:
        git("remote", "set-url", "origin", clean_remote or f"https://github.com/{repo}.git")
    ms = int((time.monotonic() - started) * 1000)
    ok = res.returncode == 0
    out = (res.stdout + res.stderr).replace(token, "***").strip()
    last = out.splitlines()[-1] if out else ""
    cur.execute(
        "insert into conn.calls (connection_id, provider_code, op_id, side, status, code, origin, actor, ms) "
        "values (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (conn["id"], "github", "push", "write", "ok" if ok else "error",
         None if ok else f"exit {res.returncode}", "cli", os.environ.get("USER", "?"), ms),
    )
    audit(cur, "push", conn["id"], {"repo": repo, "branch": branch, "ok": ok, "dir": str(work)})
    cur.connection.commit()
    print(f"{'OK  ' if ok else 'FAIL'} {repo} {branch}  {last}  {ms} ms")
    if not ok:
        print(out[-600:])
    return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(prog="connctl", description="реестр подключений к внешним сервисам")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("providers")
    p.add_argument("--long", action="store_true", help="печатать ссылки поддержки целиком")
    p.set_defaults(fn=cmd_providers)
    p = sub.add_parser("list"); p.set_defaults(fn=cmd_list)
    p = sub.add_parser("ops")
    p.add_argument("provider", nargs="?", help="код провайдера; без него — все")
    p.set_defaults(fn=cmd_ops)

    p = sub.add_parser("add")
    p.add_argument("provider")
    p.add_argument("label")
    p.add_argument("--scope", choices=("common", "personal"), default="common")
    p.add_argument("--owner", default="owner")
    p.add_argument("--transport", choices=("direct", "vps"))
    p.add_argument("--set", action="append", metavar="KEY=VALUE")
    p.set_defaults(fn=cmd_add)

    p = sub.add_parser("secret")
    p.add_argument("ref")
    p.add_argument("name")
    p.add_argument("--value")
    p.add_argument("--stdin", action="store_true")
    p.set_defaults(fn=cmd_secret)

    p = sub.add_parser("show"); p.add_argument("ref"); p.set_defaults(fn=cmd_show)

    p = sub.add_parser("scope")
    p.add_argument("ref")
    p.add_argument("kind", choices=("common", "personal"))
    p.add_argument("--user")
    p.set_defaults(fn=cmd_scope)

    p = sub.add_parser("transport")
    p.add_argument("ref")
    p.add_argument("kind", choices=("direct", "vps"))
    p.set_defaults(fn=cmd_transport)

    p = sub.add_parser("check")
    p.add_argument("ref", nargs="?")
    p.add_argument("--all", action="store_true")
    p.set_defaults(fn=cmd_check)

    p = sub.add_parser("push", help="отправить коммиты в GitHub через коннект")
    p.add_argument("--connection", default="git", help="метка или id коннекта github")
    p.add_argument("--dir", required=True, help="каталог git-репозитория")
    p.add_argument("--repo", help="owner/name, если origin не по GitHub-адресу")
    p.add_argument("--branch", help="ветка (по умолчанию текущая)")
    p.set_defaults(fn=cmd_push)

    p = sub.add_parser("audit"); p.add_argument("-n", type=int, default=20); p.set_defaults(fn=cmd_audit)

    p = sub.add_parser("rm"); p.add_argument("ref"); p.set_defaults(fn=cmd_rm)

    args = parser.parse_args()
    conn = db()
    with conn.cursor() as cur:
        return args.fn(cur, args)


if __name__ == "__main__":
    sys.exit(main())
