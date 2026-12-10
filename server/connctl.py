#!/usr/bin/env python3
"""connctl — реестр подключений к внешним сервисам.

Секреты шифруются AES-256-GCM ключом из `$CONN_HOME/master.key` (или
`CONN_MASTER_KEY`) и лежат в базе только шифртекстом. Расшифровка — здесь,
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
import os
import re
import secrets as pysecrets
import shlex
import smtplib
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import uuid
import urllib.parse
import urllib.request
from pathlib import Path

import config
from __version__ import __version__

# Необязательные зависимости (psycopg2, cryptography, PyYAML) импортируются
# внутри функций: `connctl --help` и `import connctl` работают на машине без них,
# а вызов подсказывает одну строку «нужен X» вместо стека.

CURL_TIMEOUT = 12
SMTP_TIMEOUT = 12

# Российские сервисы (MAX, Яндекс, ВК) подписываются корнем Минцифры, которого нет в
# системном хранилище Debian. Без него curl падает на проверке цепочки, и проверка
# токена выглядит как «сеть», а не как «401». Файл собирает deploy.sh: системный
# бандл + Russian Trusted Root CA; путь задаёт `config.ca_bundle()`.


# ---------------------------------------------------------------- ключ и шифр

def _aesgcm():
    """AES-GCM из `cryptography`; без пакета — одна строка, не стек."""
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ModuleNotFoundError:
        raise SystemExit("нужен cryptography — установите cryptography (шифрование секретов)")
    return AESGCM


def master_key() -> bytes:
    """Ключ: CONN_MASTER_KEY → master.key → старые refs → новый master.key.

    Старый `~/.dsh/.credentials.yaml` читается, но не переписывается (§4.5): ключ
    копируется в `$CONN_HOME/master.key`, и дальше источник — только новый файл.
    """
    env = os.environ.get("CONN_MASTER_KEY")
    if env:
        try:
            return base64.b64decode(env)
        except ValueError:
            raise SystemExit("CONN_MASTER_KEY не base64 — нужен 32-байтный ключ в base64")

    path = config.master_key_file()
    if path.exists():
        raw = path.read_text(encoding="utf-8").strip()
        if raw:
            try:
                return base64.b64decode(raw)
            except ValueError:
                raise SystemExit(f"сломан ключ {path}: ожидался base64")

    legacy = _legacy_master_key()
    if legacy is not None:
        _write_key_file(path, legacy)
        return legacy

    key = pysecrets.token_bytes(32)
    _write_key_file(path, key)
    return key


def _legacy_master_key() -> bytes | None:
    """Старый дом ключа: `~/.dsh/.credentials.yaml:refs.CONNECTORS_MASTER_KEY`."""
    path = config.legacy_credentials_file()
    if not path.exists():
        return None
    try:
        import yaml
    except ModuleNotFoundError:
        raise SystemExit("нужен PyYAML — установите PyYAML (чтение старого ~/.dsh/.credentials.yaml)")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    key_b64 = (data.get("refs") or {}).get("CONNECTORS_MASTER_KEY")
    if not key_b64:
        return None
    try:
        return base64.b64decode(key_b64)
    except ValueError:
        raise SystemExit(f"сломан ключ в {path}: refs.CONNECTORS_MASTER_KEY не base64")


def _write_key_file(path: Path, key: bytes) -> None:
    """Пишет ключ ровно с правами 0600 (файл создаётся уже с ними, не после chmod)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(base64.b64encode(key).decode() + "\n")
    os.chmod(path, 0o600)


def write_api_token() -> Path:
    """Токен панели: создаёт `$CONN_HOME/api-token` (0600), существующий не трогает.

    Один источник и для `init`, и для `conn_api.py`: иначе токен панели и токен,
    который напечатал `init`, расходятся.
    """
    path = config.token_file()
    if path.exists():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(pysecrets.token_urlsafe(32))
    os.chmod(path, 0o600)
    return path


def encrypt(plain: str) -> str:
    aes = _aesgcm()(master_key())
    nonce = pysecrets.token_bytes(12)
    ct = aes.encrypt(nonce, plain.encode(), None)
    return "v1:" + base64.b64encode(nonce + ct).decode()


def decrypt(blob: str) -> str:
    raw = base64.b64decode(blob.split(":", 1)[1])
    return _aesgcm()(master_key()).decrypt(raw[:12], raw[12:], None).decode()


def hint_of(value: str) -> str:
    if len(value) <= 6:
        return "…" + value[-2:]
    return f"…{value[-4:]}"


# --------------------------------------------------------------------- база

def dsn() -> str:
    if os.environ.get("CONN_DSN"):
        return os.environ["CONN_DSN"]
    password = os.environ.get("CONN_DB_PASSWORD")
    env_path = config.supabase_env()
    legacy = False
    if env_path is None:
        env_path = config.legacy_supabase_env()
        legacy = env_path is not None
        if legacy:
            print(f"использую легаси-путь: {env_path}", file=sys.stderr)
    if env_path is not None:
        if not env_path.exists():
            raise SystemExit(f"CONN_SUPABASE_ENV указывает на несуществующий файл {env_path}")
        if not password:
            for line in env_path.read_text(encoding="utf-8").splitlines():
                if line.startswith("POSTGRES_PASSWORD="):
                    password = line.split("=", 1)[1].strip()
    if not password:
        raise SystemExit(
            "нет CONN_DSN: задайте CONN_DSN (postgresql://…) или CONN_SUPABASE_ENV "
            "(файл .env Supabase-стека с POSTGRES_PASSWORD)"
        )
    # Supavisor (порт 5433) требует тенанта в имени пользователя. Имя тенанта —
    # настройка `CONN_DB_USER` (пример `postgres.tenant`), не часть продукта:
    # без неё берётся обычный `postgres` и порт 5432.
    user = os.environ.get("CONN_DB_USER") or "postgres"
    port = os.environ.get("CONN_DB_PORT") or ("5433" if user != "postgres" else "5432")
    host = os.environ.get("CONN_DB_HOST") or "127.0.0.1"
    return f"postgresql://{user}:{password}@{host}:{port}/postgres"  # secret-scan: ignore — пароль из CONN_DB_PASSWORD, здесь шаблон


def db():
    # Сначала проверяем настройку, потом зависимость: без CONN_DSN полезнее
    # сказать «нет DSN», чем «нет psycopg2» — чинить всё равно DSN.
    conninfo = dsn()
    try:
        import psycopg2
    except ModuleNotFoundError:
        raise SystemExit("нужен psycopg2 — установите psycopg2-binary (склад postgres)")
    try:
        conn = psycopg2.connect(conninfo)
    except psycopg2.Error as exc:
        raise SystemExit(f"склад pg недоступен: {str(exc).strip().splitlines()[0]}")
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
    """Секреты коннекта плюс его настройки: чат по умолчанию нужен расписанию."""
    cur.execute("select name, cipher from conn.secrets where connection = %s", (connection,))
    out = {name: decrypt(blob) for name, blob in cur.fetchall()}
    cur.execute("select settings from conn.connections where id = %s", (connection,))
    row = cur.fetchone()
    settings = (row[0] if row and row[0] else {}) or {}
    if settings.get("default_chat_id"):
        out["DEFAULT_CHAT_ID"] = str(settings["default_chat_id"])
    return out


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
    if config.ca_bundle().exists():
        cmd += ["--cacert", str(config.ca_bundle())]
    if conn["transport"] == "vps":
        cmd += ["--socks5-hostname", config.socks()]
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
    """Проверка TCP-порта подключения. Адрес и порт — поля подключения
    (`SSH_HOST`, `SSH_PORT`), значений по умолчанию нет: сервер у каждого свой."""
    host = (values.get("SSH_HOST") or "").strip()
    port_text = (values.get("SSH_PORT") or "22").strip()
    if not host:
        return False, "нет SSH_HOST: адрес сервера задаётся в полях подключения", None
    try:
        port = int(port_text)
    except ValueError:
        return False, f"SSH_PORT не число: {port_text!r}", None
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
        if config.ca_bundle().exists():
            cmd += ["--cacert", str(config.ca_bundle())]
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
    if config.ca_bundle().exists():
        cmd += ["--cacert", str(config.ca_bundle())]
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
    if config.ca_bundle().exists():
        cmd += ["--cacert", str(config.ca_bundle())]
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
    if config.ca_bundle().exists():
        cmd += ["--cacert", str(config.ca_bundle())]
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
    if config.ca_bundle().exists():
        cmd += ["--cacert", str(config.ca_bundle())]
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
    if config.ca_bundle().exists():
        cmd += ["--cacert", str(config.ca_bundle())]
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
    if getattr(args, "json", False):
        payload = [{"provider": r[0], "op": r[1], "title": r[2], "side": r[3],
                    "limit": r[4]} for r in cur.fetchall()]
        print(json.dumps({"operations": payload}, ensure_ascii=False, indent=2))
        return 0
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
    fetched = cur.fetchall()
    if getattr(args, "json", False):
        print(json.dumps({"connections": [
            {"id": r[0], "provider": r[1], "label": r[2], "scope": r[3],
             "transport": r[4], "status": r[5], "secrets": r[6]} for r in fetched]},
            ensure_ascii=False, indent=2))
        return 0
    rows = [(r[0][:8], r[1], r[2], r[3], r[4], r[5], r[6]) for r in fetched]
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
    # Тот же бот мог быть заведён раньше: сверяйте get_me, а не имя переменной.
    cur.execute(
        "select label from conn.connections where provider = %s and id <> %s order by label",
        (args.provider, new_id),
    )
    others = [str(row[0]) for row in cur.fetchall()]
    if others:
        print("уже есть этот провайдер: " + ", ".join(others))
        print("сверьте, что это другой бот: connctl invoke <метка> get_me")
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
    secret_rows = cur.fetchall()
    if getattr(args, "json", False):
        cur.execute("select op_id, side, title from conn.operations where provider_code = %s order by side desc, op_id",
                    (conn["provider"],))
        print(json.dumps({"connection": {"id": conn["id"], "provider": conn["provider"], "label": conn["label"],
                                        "scope": conn["scope"], "transport": conn["transport"],
                                        "status": conn["status"]},
                          "secrets": [r[0] for r in secret_rows],
                          "operations": [{"op": r[0], "side": r[1], "title": r[2]} for r in cur.fetchall()]},
                         ensure_ascii=False, indent=2))
        return 0
    rows = [(name, hint, str(created)[:16], str(rotated)[:16] if rotated else "—") for name, hint, created, rotated in secret_rows]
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
    print(f"транспорт: {args.kind}" + ("  (через SOCKS " + config.socks() + ")" if args.kind == "vps" else ""))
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


def cmd_report(cur, args) -> int:
    """Матрица обкатки: что объявлено, что уже вызывалось и с каким исходом."""
    cur.execute(
        """
        select p.code, p.title,
               count(o.op_id) as ops,
               count(*) filter (where o.side = 'read') as rd,
               count(*) filter (where o.side = 'write') as wr,
               count(*) filter (where o.side = 'irreversible') as irr,
               (select status from conn.calls c where c.provider_code = p.code order by c.id desc limit 1) as last_status,
               (select count(*) from conn.calls c where c.provider_code = p.code and c.status = 'ok') as ok_calls,
               (select count(*) from conn.calls c where c.provider_code = p.code) as calls
        from conn.providers p
        left join conn.operations o on o.provider_code = p.code
        group by p.code, p.title
        order by ops desc, p.code
        """
    )
    rows = []
    for code, title, ops, rd, wr, irr, last_status, ok_calls, calls in cur.fetchall():
        if ops == 0:
            state = "—"
        elif calls == 0:
            state = f"не обкатан ({ops})"
        else:
            state = f"{ok_calls}/{calls} вызовов ok"
        rows.append((code, title[:26], f"{ops} ({rd}ч/{wr}п/{irr}н)", state, last_status or ""))
    print_table(rows, ["провайдер", "название", "операций ч/п/н", "обкатка", "последний статус"])
    print("\nч = read, п = write, н = irreversible. Следующий шаг обкатки — вызвать по одной")
    print("операции каждого типа: connctl.py invoke <коннект> <операция> --param ... --origin chat")
    return 0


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


# ------------------------------------------------------------------ вызовы

def ssl_context(cafile: str | None = None):
    """Контекст с корневым сертификатом Минцифры: platform-api2.max.ru без него не проверяется."""
    path = cafile or str(config.ca_bundle())
    if os.path.exists(path):
        return ssl.create_default_context(cafile=path)
    return ssl.create_default_context()


def http_json(method: str, url: str, headers: dict, body: dict | None = None, timeout: int = 30,
              context=None):
    """Один HTTP-вызов с JSON. Возвращает (код, разобранный ответ, секунды)."""
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method)
    for k, v in headers.items():
        req.add_header(k, v)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    started = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=context) as r:
            raw = r.read().decode("utf-8", "replace")
            code = r.status
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        code = exc.code
    ms = int((time.monotonic() - started) * 1000)
    try:
        parsed = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        parsed = {"raw": raw[:2000]}
    return code, parsed, ms


def git_push_for_token(token: str, work: Path, branch: str | None, repo: str | None) -> tuple[bool, str]:
    """git push с токеном внутри одного вызова; origin возвращается на чистый адрес."""
    def git(*argv):
        env = os.environ.copy()
        env["GIT_TERMINAL_PROMPT"] = "0"
        return subprocess.run(["git", "-C", str(work), *argv], capture_output=True, text=True, env=env, timeout=300)

    branch = branch or git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip() or "main"
    if branch == "HEAD":
        raise SystemExit("не удалось определить ветку — задайте branch")
    clean_remote = git("remote", "get-url", "origin").stdout.strip()
    m = re.search(r"github\.com[:/]+([^/]+)/([^/\s]+?)(?:\.git)?$", clean_remote or "")
    if not (repo or m):
        raise SystemExit(f"origin не похож на GitHub: {clean_remote or '—'}")
    target = repo or f"{m.group(1)}/{m.group(2)}"
    # Свежий репозиторий часто без origin: `set-url` тогда падает и push уходит
    # в никуда за 12 мс. Заводим origin сами, если его нет.
    if not clean_remote:
        git("remote", "add", "origin", f"https://github.com/{target}.git")
        clean_remote = f"https://github.com/{target}.git"
    res = None
    tag_note = ""
    try:
        git("remote", "set-url", "origin", f"https://x-access-token:{token}@github.com/{target}.git")
        res = git("push", "origin", f"HEAD:refs/heads/{branch}")
        # Теги проталкиваем, пока токен ещё в origin: обычный push ветки их не
        # несёт, а релиз на GitHub без тега не создать.
        if res.returncode == 0 and git("tag", "--list").stdout.strip():
            tag_res = git("push", "origin", "--tags")
            if tag_res.returncode != 0:
                tag_note = " | tags: " + (tag_res.stderr or tag_res.stdout or "").strip()[:120]
    finally:
        git("remote", "set-url", "origin", clean_remote or f"https://github.com/{target}.git")
    out = ((res.stdout + res.stderr).replace(token, "***").strip() if res else "")
    ok = bool(res) and res.returncode == 0
    return ok, f"{target} {branch}: {out.splitlines()[-1] if out else ''}{tag_note}"


# Исполнители: ключ (провайдер, операция). Возвращают (ok, текст ответа).
def run_github_push(secrets, params):
    work = Path(str(params.get("dir", ""))).expanduser()
    if not (work / ".git").is_dir():
        raise SystemExit(f"{work} — не git-репозиторий (параметр dir)")
    return git_push_for_token(secrets["TOKEN"], work, params.get("branch"), params.get("repo"))


def run_telegram_send(secrets, params):
    chat = params.get("chat_id")
    text = params.get("text")
    if not chat or not text:
        raise SystemExit("нужны параметры chat_id и text")
    body = {"chat_id": chat, "text": text}
    if params.get("parse_mode"):
        body["parse_mode"] = params["parse_mode"]
    code, data, _ = http_json("POST", f"https://api.telegram.org/bot{secrets['TOKEN']}/sendMessage", {}, body)
    ok = code == 200 and data.get("ok") is True
    return ok, f"telegram {code}: {json.dumps(data, ensure_ascii=False)[:300]}"


def run_brevo_send(secrets, params):
    sender = params.get("sender") or secrets.get("BREVO_SENDER_EMAIL")
    to = params.get("to")
    subject = params.get("subject")
    html = params.get("html") or params.get("text")
    if not (sender and to and subject and html):
        raise SystemExit("нужны параметры: to, subject и html или text (sender — из коннекта)")
    body = {"sender": {"email": sender}, "to": [{"email": to}], "subject": subject}
    body["htmlContent" if params.get("html") else "textContent"] = html
    code, data, _ = http_json("POST", "https://api.brevo.com/v3/smtp/email",
                              {"api-key": secrets["BREVO_API_KEY"]}, body)
    ok = 200 <= code < 300
    return ok, f"brevo {code}: {json.dumps(data, ensure_ascii=False)[:300]}"


def gh_headers(secrets):
    return {"Authorization": f"Bearer {secrets['TOKEN']}", "Accept": "application/vnd.github+json",
            "User-Agent": "dsh-myConnects"}


def run_github_list_repos(secrets, params):
    q = urllib.parse.urlencode({"per_page": params.get("per_page", 30), "sort": "updated"})
    code, data, _ = http_json("GET", f"https://api.github.com/user/repos?{q}", gh_headers(secrets))
    names = [r.get("full_name") for r in data] if isinstance(data, list) else []
    return 200 <= code < 300, f"github {code}: {', '.join(names[:10]) or json.dumps(data, ensure_ascii=False)[:200]}"


def run_github_create_repo(secrets, params):
    name = params.get("name")
    if not name:
        raise SystemExit("нужен параметр name")
    body = {"name": name, "private": bool(params.get("private", False))}
    if params.get("description"):
        body["description"] = params["description"]
    code, data, _ = http_json("POST", "https://api.github.com/user/repos", gh_headers(secrets), body)
    return 200 <= code < 300, f"github {code}: {data.get('full_name') or json.dumps(data, ensure_ascii=False)[:200]}"


def run_github_create_release(secrets, params):
    repo, tag = params.get("repo"), params.get("tag")
    if not (repo and tag):
        raise SystemExit("нужны параметры repo и tag")
    body = {"tag_name": tag, "name": params.get("name") or tag, "body": params.get("body") or ""}
    code, data, _ = http_json("POST", f"https://api.github.com/repos/{repo}/releases", gh_headers(secrets), body)
    return 200 <= code < 300, f"github {code}: {data.get('html_url') or json.dumps(data, ensure_ascii=False)[:200]}"


MAX_BASE_PRIMARY = "https://platform-api2.max.ru"
MAX_BASE_FALLBACK = "https://platform-api.max.ru"


def max_call(token: str, method: str, path: str, query: dict | None = None,
             body: dict | None = None, timeout: int = 30):
    """MAX Bot API: новый хост с сертификатом Минцифры, при его отсутствии — старый."""
    q = ("?" + urllib.parse.urlencode(query)) if query else ""
    headers = {"Authorization": token}
    try:
        return (*http_json(method, MAX_BASE_PRIMARY + path + q, headers, body, timeout,
                           context=ssl_context()), MAX_BASE_PRIMARY)
    except (urllib.error.URLError, ssl.SSLError) as exc:
        if "CERTIFICATE" not in str(exc).upper():
            raise
        return (*http_json(method, MAX_BASE_FALLBACK + path + q, headers, body, timeout,
                           context=ssl.create_default_context()), MAX_BASE_FALLBACK)


def max_ok(code: int, data) -> tuple[bool, str]:
    """MAX умеет отдавать ошибку с HTTP 200: `success=false` + `code`/`message`.

    Возвращает `(ok, text)`: `text` — причина отказа, пустая строка при успехе.
    Отсутствие поля `success` в 2xx-ответе — успех (`get_updates`, `get_me` и
    прочие методы его не несут). Иначе плагин рапортовал «удалено», хотя MAX
    ответил `{"success": false, "code": "chat.denied"}`.
    """
    failed_status = not (200 <= code < 300)
    failed_body = isinstance(data, dict) and data.get("success") is False
    if not (failed_status or failed_body):
        return True, ""
    reason = message = ""
    if isinstance(data, dict):
        reason = str(data.get("code") or "").strip()
        message = str(data.get("message") or "").strip()
    text = f"max {code}"
    if reason:
        text += f": {reason}"
    if message:
        text += f" — {message}"
    if not reason and not message:
        text += f": {json.dumps(data, ensure_ascii=False)[:200]}"
    return False, text[:300]


def run_max_get_me(secrets, params):
    code, data, _, base = max_call(secrets["BOT_TOKEN"], "GET", "/me")
    ok, error = max_ok(code, data)
    return ok, error or f"max {code} ({base}): {json.dumps(data, ensure_ascii=False)[:300]}"


def run_max_get_updates(secrets, params):
    q = {"timeout": int(params.get("timeout", 5)), "limit": int(params.get("limit", 10))}
    if params.get("marker") is not None:
        q["marker"] = int(params["marker"])
    if params.get("types"):
        q["types"] = params["types"]
    code, data, _, _ = max_call(secrets["BOT_TOKEN"], "GET", "/updates", q)
    ok, error = max_ok(code, data)
    if not ok:
        return False, error
    updates = data.get("updates", []) if isinstance(data, dict) else []
    kinds = [u.get("update_type") for u in updates]
    marker = data.get("marker") if isinstance(data, dict) else None
    return True, f"max {code}: {len(updates)} событий {kinds} marker={marker}", {"updates": updates, "marker": marker}


def run_max_get_messages(secrets, params):
    q = {"chat_id": int(params["chat_id"]), "count": int(params.get("count", 10))}
    code, data, _, _ = max_call(secrets["BOT_TOKEN"], "GET", "/messages", q)
    ok, error = max_ok(code, data)
    if not ok:
        return False, error
    msgs = data.get("messages", []) if isinstance(data, dict) else []
    return True, f"max {code}: {len(msgs)} сообщений"


def run_max_get_chat(secrets, params):
    code, data, _, _ = max_call(secrets["BOT_TOKEN"], "GET", f"/chats/{int(params['chat_id'])}")
    ok, error = max_ok(code, data)
    return ok, error or f"max {code}: {json.dumps(data, ensure_ascii=False)[:300]}"


def run_max_get_members(secrets, params):
    code, data, _, _ = max_call(secrets["BOT_TOKEN"], "GET",
                                f"/chats/{int(params['chat_id'])}/members",
                                {"count": int(params.get("count", 50))})
    ok, error = max_ok(code, data)
    if not ok:
        return False, error
    members = data.get("members", []) if isinstance(data, dict) else []
    names = [m.get("name") or m.get("username") for m in members]
    return True, f"max {code}: {len(members)} участников {names[:5]}"


def run_max_send_message(secrets, params):
    chat, text = params.get("chat_id"), params.get("text")
    if not text:
        raise SystemExit("нужен параметр text")
    if not chat:
        chat = secrets.get("DEFAULT_CHAT_ID")
    if not chat:
        raise SystemExit("нужен chat_id: в коннекте нет settings.default_chat_id")
    body = {"text": text}
    if params.get("format"):
        body["format"] = params["format"]
    if params.get("reply_to"):
        body["link"] = {"type": "reply", "mid": str(params["reply_to"])}
    if params.get("notify") is not None:
        body["notify"] = bool(params["notify"])
    if params.get("attachments"):
        att = params["attachments"]
        if isinstance(att, str):
            att = json.loads(att)
        if not isinstance(att, list):
            raise SystemExit("attachments — массив вложений MAX (inline_keyboard, image, …)")
        body["attachments"] = att
    code, data, _, _ = max_call(secrets["BOT_TOKEN"], "POST", "/messages", {"chat_id": int(chat)}, body)
    ok, error = max_ok(code, data)
    return ok, error or f"max {code}: {json.dumps(data, ensure_ascii=False)[:300]}"


def run_max_edit_message(secrets, params):
    # Правит текст своего сообщения: квитанция превращается в статус и в ответ.
    body = {"text": str(params["text"])}
    if params.get("format"):
        body["format"] = str(params["format"])
    # Пустой список снимает инлайн-клавиатуру: кнопки остаются только у сообщения очереди.
    if params.get("attachments") is not None:
        raw = params["attachments"]
        body["attachments"] = raw if isinstance(raw, list) else json.loads(str(raw) or "[]")
    code, data, _, _ = max_call(secrets["BOT_TOKEN"], "PUT", "/messages",
                                {"message_id": str(params["message_id"])}, body)
    ok, error = max_ok(code, data)
    return ok, error or f"max {code}: {json.dumps(data, ensure_ascii=False)[:200]}"


def run_max_answer_callback(secrets, params):
    """Гасит «часики» у инлайн-кнопки.

    `POST /answers` принимает `callback_id` только query-параметром, а в теле —
    `message` (NewMessageBody), `notify` и `format`. Раньше id уходил в тело, и
    MAX на каждом нажатии отвечал `400 proto.payload: Missing required parameter:
    callback_id`. Поля `notification` в текущей документации нет: тост в тело не
    отправляем, иначе снова 400; пустое тело — валидный ответ на callback.
    """
    if "callback_id" not in params:
        raise SystemExit("нужен callback_id — строка из updates[i].callback.callback_id")
    cid = params["callback_id"]
    if not isinstance(cid, str):
        raise SystemExit("callback_id должен быть строкой, как в updates[i].callback.callback_id")
    cid = cid.strip()
    if not cid:
        raise SystemExit("callback_id пустой — MAX не вызываем")
    body = {}
    message = params.get("message")
    if message is not None:
        if isinstance(message, str):
            try:
                message = json.loads(message)
            except json.JSONDecodeError:
                raise SystemExit("message — объект NewMessageBody или его JSON")
        if not isinstance(message, dict):
            raise SystemExit("message — объект NewMessageBody или его JSON")
        body["message"] = message
    if params.get("notify") is not None:
        body["notify"] = bool(params["notify"])
    if params.get("format"):
        body["format"] = str(params["format"])
    # notification (тост) документацией не предусмотрен — намеренно не отправляем.
    code, data, _, _ = max_call(secrets["BOT_TOKEN"], "POST", "/answers",
                                {"callback_id": cid}, body)
    ok, error = max_ok(code, data)
    return ok, error or f"max {code}: {json.dumps(data, ensure_ascii=False)[:200]}"


def run_max_set_commands(secrets, params):
    """Объявить команды бота: MAX показывает их подсказкой при вводе «/».

    Формат (docs): {"commands": [{"name": "compress", "description": "…"}]},
    до 32 команд, name 1..64 символа, description 1..128.
    """
    commands = params.get("commands") or []
    if isinstance(commands, str):
        commands = json.loads(commands)
    if not isinstance(commands, list):
        raise SystemExit("commands — массив вида [{name, description}]")
    if len(commands) > 32:
        raise SystemExit(f"MAX принимает до 32 команд, пришло {len(commands)}")
    cleaned = []
    for item in commands:
        if not isinstance(item, dict):
            raise SystemExit("каждая команда — объект {name, description}")
        name = str(item.get("name", "")).strip().lstrip("/")
        if not 1 <= len(name) <= 64:
            raise SystemExit(f"имя команды должно быть 1..64 символа: {name!r}")
        desc = str(item.get("description", ""))
        if len(desc) > 128:
            raise SystemExit(f"описание команды {name}: до 128 символов")
        cleaned.append({"name": name, **({"description": desc} if desc else {})})
    code, data, _, _ = max_call(secrets["BOT_TOKEN"], "PATCH", "/me/commands", {}, {"commands": cleaned})
    ok, error = max_ok(code, data)
    return ok, error or f"max {code}: {json.dumps(data, ensure_ascii=False)[:300]}"


MAX_KIND_BY_EXT = {
    ".png": "image", ".jpg": "image", ".jpeg": "image", ".webp": "image", ".gif": "image",
    ".mp4": "video", ".mov": "video", ".webm": "video", ".mkv": "video",
    ".mp3": "audio", ".m4a": "audio", ".ogg": "audio", ".wav": "audio",
}


def media_kind(path, wanted="auto"):
    """Частные случаи MAX: image / video / audio, всё остальное — file."""
    if wanted and wanted != "auto":
        return wanted
    return MAX_KIND_BY_EXT.get(os.path.splitext(path)[1].lower(), "file")


def _maq_multipart(upload_url, path):
    boundary = "----dsh" + pysecrets.token_hex(8)
    payload = open(path, "rb").read()
    head = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"data\"; "
            f"filename=\"{os.path.basename(path)}\"\r\nContent-Type: application/octet-stream\r\n\r\n").encode()
    raw = head + payload + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(upload_url, data=raw, method="POST")
    req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
    with urllib.request.urlopen(req, timeout=300, context=ssl.create_default_context()) as r:
        return _as_json(r.read().decode("utf-8", "replace"))


def _upload_via_relay(upload_url, path, kind):
    """Загрузка файла/видео/звука через релей.

    MAX отклоняет такие загрузки с адреса сервера, поэтому отправляем их через
    узел-посредник. Адрес, пользователь и ключ релея — настройка
    (`CONN_RELAY_HOST`/`CONN_RELAY_USER`/`CONN_RELAY_KEY`), а не часть продукта;
    без неё — отказ с текстом, а не тихая попытка на чужой адрес.
    """
    relay = config.relay()
    if relay is None:
        raise SystemExit(
            "для этой загрузки нужен релей: задайте CONN_RELAY_HOST и CONN_RELAY_USER "
            "(ключ — CONN_RELAY_KEY, порт — CONN_RELAY_PORT); адреса по умолчанию нет"
        )
    data = open(path, "rb").read()
    unit = "" if kind == "file" else "bytes "
    head = {
        "url": upload_url,
        "headers": {
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
            "Referer": "https://web.max.ru/",
            "Origin": "https://web.max.ru",
            "Content-Type": "application/octet-stream",
            "Content-Range": f"{unit}0-{len(data) - 1}/{len(data)}",
            "Content-Disposition": f"attachment; filename={urllib.parse.quote(os.path.basename(path))}",
        },
    }
    target = f"{relay['user']}@{relay['host']}"
    cmd = ["ssh"]
    if relay["key"]:
        cmd += ["-i", str(Path(relay["key"]).expanduser())]
    cmd += ["-p", relay["port"], "-o", "BatchMode=yes",
            "-o", "StrictHostKeyChecking=accept-new", "-o", "ConnectTimeout=10",
            target, f"python3 {relay['script']}"]
    payload = (json.dumps(head) + "\n").encode() + data
    done = subprocess.run(cmd, input=payload, capture_output=True, timeout=330)
    body = done.stdout.decode("utf-8", "replace").strip()
    if done.returncode != 0 or not body:
        raise SystemExit(f"релей: {done.stderr.decode('utf-8', 'replace')[:160]}")
    answer = _as_json(body)
    if answer.get("error"):
        raise SystemExit(f"релей: {str(answer['error'])[:160]}")
    return answer


def _max_raw(upload_url, path, kind):
    """Файлы, видео и звук MAX принимает сырыми байтами с Content-Range.

    Юнит по документации разный: у файла `0-<end>/<size>`, у видео и звука `bytes 0-<end>/<size>`.
    С адреса сервера MAX отвечает 415 на такие загрузки — тогда идём через релей.
    """
    data = open(path, "rb").read()
    unit = "" if kind == "file" else "bytes "
    req = urllib.request.Request(upload_url, data=data, method="POST")
    req.add_header("Content-Type", "application/octet-stream")
    req.add_header("User-Agent", "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36")
    req.add_header("Referer", "https://web.max.ru/")
    req.add_header("Origin", "https://web.max.ru")
    req.add_header("Content-Range", f"{unit}0-{len(data) - 1}/{len(data)}")
    req.add_header("Content-Disposition", f"attachment; filename={urllib.parse.quote(os.path.basename(path))}")
    try:
        with urllib.request.urlopen(req, timeout=300, context=ssl.create_default_context()) as r:
            body = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        if error.code != 415:
            raise
        body = ""
    if not body:
        return _upload_via_relay(upload_url, path, kind)
    return _as_json(body) if body.strip().startswith("{") else {}


def _max_upload(secrets, kind, paths):
    """Загружает файлы и возвращает attachments для одного сообщения."""
    attachments = []
    for path in paths:
        real_kind = media_kind(path, kind)
        if real_kind in ("audio", "video"):
            real_kind = "file"  # эти загрузки MAX принимает только как файл с адреса сервера
        code, data, _, _ = max_call(secrets["BOT_TOKEN"], "POST", "/uploads", {"type": real_kind})
        upload = data.get("url") if isinstance(data, dict) else None
        ok, error = max_ok(code, data)
        if not (ok and upload):
            raise SystemExit(error or f"max {code}: не получил upload-ссылку {json.dumps(data, ensure_ascii=False)[:160]}")
        uploaded = _maq_multipart(upload, path) if real_kind == "image" else _max_raw(upload, path, real_kind)
        if real_kind == "image" and isinstance(uploaded.get("photos"), dict):
            attachments.append({"type": "image", "payload": {"photos": uploaded["photos"]}})
        elif isinstance(uploaded.get("token"), str):
            attachments.append({"type": real_kind, "payload": {"token": uploaded["token"]}})
        else:
            raise SystemExit(f"непонятный ответ загрузки: {json.dumps(uploaded, ensure_ascii=False)[:160]}")
    return attachments


def run_max_send_media(secrets, params):
    # Файлы или картинки одним сообщением: paths=[...], type=auto|image|video|audio|file.
    chat = params.get("chat_id")
    kind = params.get("type") or "auto"
    raw = params.get("paths") or params.get("path")
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            paths = parsed if isinstance(parsed, list) else [raw]
        except ValueError:
            paths = [part for part in raw.split(",") if part.strip()]
    else:
        paths = list(raw or [])
    if not (chat and paths):
        raise SystemExit("нужны параметры chat_id и paths")
    missing = [item for item in paths if not os.path.exists(item)]
    if missing:
        raise SystemExit(f"файл не найден: {missing[0]}")
    attachments = _max_upload(secrets, kind, paths)
    msg = {"text": params.get("caption") or "", "attachments": attachments}
    # MAX обрабатывает файл асинхронно: сразу после загрузки отвечает attachment.not.ready.
    for attempt in range(4):
        code, data, _, _ = max_call(secrets["BOT_TOKEN"], "POST", "/messages", {"chat_id": int(chat)}, msg)
        if code == 200 or attempt == 3:
            break
        if "not.ready" in json.dumps(data, ensure_ascii=False) or "not.processed" in json.dumps(data, ensure_ascii=False):
            time.sleep(1.5 * (2 ** attempt))
            continue
        break
    ok, error = max_ok(code, data)
    return ok, error or f"max {code}: {json.dumps(data, ensure_ascii=False)[:200]}"


ACTION_CODES = {"typing_on": "typingon", "typing_off": "typingoff", "uploading_photo": "upload_photo"}


def run_max_send_action(secrets, params):
    code, data, _, _ = max_call(secrets["BOT_TOKEN"], "POST",
                                f"/chats/{int(params['chat_id'])}/actions", None,
                                {"action": ACTION_CODES.get(params.get("action") or "typing_on", "typingon")})
    ok, error = max_ok(code, data)
    return ok, error or f"max {code}: {json.dumps(data, ensure_ascii=False)[:200]}"


def run_max_delete_message(secrets, params):
    code, data, _, _ = max_call(secrets["BOT_TOKEN"], "DELETE", "/messages",
                                {"message_id": str(params["message_id"])})
    ok, error = max_ok(code, data)
    return ok, error or f"max {code}: {json.dumps(data, ensure_ascii=False)[:200]}"


def run_max_set_commands(secrets, params):
    commands = params.get("commands") or []
    if isinstance(commands, str):
        commands = json.loads(commands)
    code, data, _, _ = max_call(secrets["BOT_TOKEN"], "PATCH", "/me/commands", None, {"commands": commands})
    ok, error = max_ok(code, data)
    return ok, error or f"max {code}: {json.dumps(data, ensure_ascii=False)[:200]}"


def _as_json(raw: str):
    try:
        return json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        return {"raw": raw[:2000]}


EXECUTORS = {
    ("github", "push"): run_github_push,
    ("github", "list_repos"): run_github_list_repos,
    ("github", "create_repo"): run_github_create_repo,
    ("github", "create_release"): run_github_create_release,
    ("telegram-bots", "send_message"): run_telegram_send,
    ("max-bots", "send_message"): run_max_send_message,
    ("max-bots", "edit_message"): run_max_edit_message,
    ("max-bots", "answer_callback"): run_max_answer_callback,
    ("max-bots", "set_commands"): run_max_set_commands,
    ("max-bots", "get_me"): run_max_get_me,
    ("max-bots", "get_updates"): run_max_get_updates,
    ("max-bots", "get_messages"): run_max_get_messages,
    ("max-bots", "get_chat"): run_max_get_chat,
    ("max-bots", "get_chat_members"): run_max_get_members,
    ("max-bots", "send_media"): run_max_send_media,
    ("max-bots", "send_action"): run_max_send_action,
    ("max-bots", "delete_message"): run_max_delete_message,
    ("max-bots", "set_commands"): run_max_set_commands,
    ("brevo", "send_email"): run_brevo_send,
}


# Фактический набор параметров исполнителей. Реестр `conn.operations.params`
# описывает контракт провайдера, но `run_*` принимают больше (например,
# `attachments` у MAX: `[]` снимает инлайн-клавиатуру). Генератор MCP-схемы
# обязан включать этот набор, иначе строгая проверка аргументов отрезает
# легальный вызов. Значения — фрагменты JSON Schema; реестр остаётся базой,
# фрагмент уточняет/дополняет её.
_NUMBER_OR_STRING = {"type": ["integer", "string"]}
EXECUTOR_PARAMS: dict[tuple[str, str], dict] = {
    ("max-bots", "send_message"): {
        "chat_id": _NUMBER_OR_STRING,
        "text": {"type": "string"},
        "format": {"type": "string"},
        "reply_to": {"type": "string"},
        "notify": {"type": "boolean"},
        "attachments": {"type": ["array", "string"],
                        "description": "массив вложений MAX или JSON-строка; [] снимает инлайн-клавиатуру"},
    },
    ("max-bots", "edit_message"): {
        "message_id": {"type": "string"},
        "text": {"type": "string"},
        "format": {"type": "string"},
        "attachments": {"type": ["array", "string"],
                        "description": "массив вложений MAX или JSON-строка; [] снимает инлайн-клавиатуру"},
    },
    ("max-bots", "send_media"): {
        "chat_id": _NUMBER_OR_STRING,
        "paths": {"type": ["array", "string"],
                  "description": "пути к файлам: массив или JSON-строка"},
        "path": {"type": "string"},
        "type": {"type": "string"},
        "caption": {"type": "string"},
    },
    ("max-bots", "set_commands"): {
        "commands": {"type": ["array", "string"],
                     "description": "массив команд [{name, description}] или JSON-строка"},
    },
    ("max-bots", "answer_callback"): {
        "callback_id": {"type": "string"},
        "message": {"type": ["object", "string"],
                    "description": "объект NewMessageBody или его JSON-строка"},
        "notify": {"type": "boolean"},
        "format": {"type": "string"},
    },
    ("max-bots", "get_updates"): {
        "marker": _NUMBER_OR_STRING,
        "timeout": _NUMBER_OR_STRING,
        "limit": _NUMBER_OR_STRING,
        "types": {"type": "string"},
    },
    ("max-bots", "get_messages"): {
        "chat_id": _NUMBER_OR_STRING,
        "count": _NUMBER_OR_STRING,
        "from": _NUMBER_OR_STRING,
        "to": _NUMBER_OR_STRING,
    },
    ("max-bots", "get_chat"): {"chat_id": _NUMBER_OR_STRING},
    ("max-bots", "get_chat_members"): {
        "chat_id": _NUMBER_OR_STRING,
        "count": _NUMBER_OR_STRING,
    },
    ("max-bots", "send_action"): {
        "chat_id": _NUMBER_OR_STRING,
        "action": {"type": "string"},
    },
    ("max-bots", "delete_message"): {"message_id": {"type": "string"}},
    ("max-bots", "get_me"): {},
    ("github", "push"): {
        "dir": {"type": "string", "description": "локальный git-репозиторий"},
        "branch": {"type": "string"},
        "repo": {"type": "string"},
    },
    ("github", "list_repos"): {"per_page": _NUMBER_OR_STRING},
    ("github", "create_repo"): {
        "name": {"type": "string"},
        "private": {"type": "boolean"},
        "description": {"type": "string"},
    },
    ("github", "create_release"): {
        "repo": {"type": "string"},
        "tag": {"type": "string"},
        "name": {"type": "string"},
        "body": {"type": "string"},
    },
    ("telegram-bots", "send_message"): {
        "chat_id": {"type": "string"},
        "text": {"type": "string"},
        "parse_mode": {"type": "string", "description": "HTML или Markdown"},
    },
    ("brevo", "send_email"): {
        "sender": {"type": "string", "description": "email отправителя; иначе из коннекта"},
        "to": {"type": "string"},
        "subject": {"type": "string"},
        "html": {"type": "string"},
        "text": {"type": "string"},
    },
}


def executor_params(provider_code: str, op_id: str) -> dict:
    """Фрагменты схемы, которые принимает исполнитель сверх реестра."""
    return {name: dict(spec) for name, spec in (EXECUTOR_PARAMS.get((provider_code, op_id)) or {}).items()}


# Где исполнитель принимает один из нескольких параметров, реестр не должен
# требовать конкретный. Иначе `send_media` с `paths` падает на «missing path», а
# `send_email` с `text` — на «missing html», хотя исполнитель это принимает.
EXECUTOR_REQUIRED: dict[tuple[str, str], list[str]] = {
    ("max-bots", "send_media"): ["chat_id"],          # paths или path
    ("brevo", "send_email"): ["to", "subject"],       # html или text
}


def executor_required(provider_code: str, op_id: str) -> list[str] | None:
    value = EXECUTOR_REQUIRED.get((provider_code, op_id))
    return list(value) if value is not None else None


def implemented_operations() -> set[tuple[str, str]]:
    """Пары `(провайдер, операция)`, для которых есть исполнитель.

    Каталог MCP-инструментов публикует только их: инструмент, который всегда
    падает с «исполнитель не реализован», хуже отсутствующего.
    """
    return set(EXECUTORS)


def tool_slug(value: str) -> str:
    """`op_id` → часть имени инструмента: только `[a-z0-9_]`, без крайних `_`."""
    text = re.sub(r"[^a-z0-9]+", "_", str(value).lower())
    return text.strip("_")


def provider_prefix(code: str, capabilities: dict | None = None) -> str:
    """Стабильный префикс провайдера: `capabilities.mcp.prefix`, иначе `code`.

    Алиас — данные, а не отдельная ветка кода: `{"mcp": {"prefix": "max"}}`
    убирает служебное `bots` из имени, не переименовывая провайдера.
    """
    mcp = capabilities.get("mcp") if isinstance(capabilities, dict) else None
    prefix = mcp.get("prefix") if isinstance(mcp, dict) else None
    if isinstance(prefix, str) and prefix.strip():
        return tool_slug(prefix)
    return tool_slug(code)


def tool_name(provider_code: str, op_id: str, capabilities: dict | None = None) -> str:
    """Сырое имя MCP-инструмента операции: `conn_<provider_prefix>_<op_slug>`."""
    return f"conn_{provider_prefix(provider_code, capabilities)}_{tool_slug(op_id)}"


def limit_of(cur, op: dict) -> tuple[bool, str]:
    """Не исчерпан ли опубликованный лимит сервиса за текущее окно."""
    lim = (op.get("service_limit") or {})
    requests = lim.get("requests")
    per = lim.get("per")
    if not requests or per not in ("second", "minute", "hour", "day"):
        return True, ""
    window = {"second": "1 second", "minute": "1 minute", "hour": "1 hour", "day": "1 day"}[per]
    cur.execute(
        f"select count(*) from conn.calls where connection_id = %s and op_id = %s "
        f"and created_at > now() - interval '{window}' and status = 'ok'",
        (op["connection_id"], op["op_id"]),
    )
    used = cur.fetchone()[0]
    if used >= requests:
        return False, f"лимит {requests}/{per} исчерпан ({used})"
    return True, f"{used + 1}/{requests} за {per}"


def _prepare(cur, connection: str, op_code: str, params: dict, origin: str) -> tuple[dict, dict]:
    """Коннект и объявление операции; параметры приводятся к схеме."""
    conn = resolve(cur, connection)
    cur.execute(
        "select provider_code, op_id, title, side, params, service_limit from conn.operations "
        "where provider_code = %s and op_id = %s", (conn["provider"], op_code))
    row = cur.fetchone()
    if not row:
        raise SystemExit(f"у {conn['provider']} нет операции {op_code} — см. connctl.py ops {conn['provider']}")
    op = dict(zip(("provider_code", "op_id", "title", "side", "params", "service_limit"), row))
    op["connection_id"] = conn["id"]
    # G3: `params` — это JSON Schema операции, а не значения. Схему в параметры
    # исполнителя и в снимок согласования подмешивать нельзя: оттуда брался
    # только `default`, если он объявлен у параметра.
    schema = op.get("params") or {}
    merged = {}
    for key, spec in (schema.get("properties") or {}).items():
        if isinstance(spec, dict) and "default" in spec:
            merged[key] = spec["default"]
    for key, value in (params or {}).items():
        merged[key] = value
    for key, spec in (schema.get("properties") or {}).items():
        if isinstance(spec, dict) and spec.get("type") == "integer" and key in merged and isinstance(merged[key], str):
            try:
                merged[key] = int(merged[key])
            except ValueError:
                pass
    return conn, op, merged


def _approval_invalid(approval: str, reason: str) -> dict:
    """Отказ гейта согласования: понятная причина, а не «не подтверждено» на всё."""
    return {"ok": False, "status": "approval_invalid", "error": f"согласование {approval} {reason}"}


def _approval_reason(cur, approval: str) -> str:
    """Почему заявку нельзя исполнить — по строке `conn.approvals`."""
    cur.execute(
        "select status, expires_at <= now(), consumed_at is not null "
        "from conn.approvals where id = %s", (approval,))
    row = cur.fetchone()
    if not row:
        return "не найдено"
    status, expired, consumed = row
    if status == "denied":
        return "не подтверждено (отклонено)"
    if consumed:
        return "не подтверждено: уже использовано"
    if expired or status == "expired":
        return "не подтверждено: истекло"
    if status != "approved":
        return f"не подтверждено (status={status})"
    return "не подтверждено: выдано для другой операции или параметров"


def consume_approval(cur, approval: str | None, conn: dict, op: dict, params: dict) -> dict | None:
    """Проверить и атомарно израсходовать согласование. `None` — можно исполнять.

    Один `update ... where ... returning` — и проверка, и расход: два параллельных
    вызова не могут оба увидеть `consumed_at is null`, потому что второй ждёт
    блокировку строки и после первого уже не проходит условие. Сверяются
    подключение, провайдер, операция и канонические параметры; `expires_at`
    проверяется там же, поэтому просроченная заявка не исполняется.
    """
    if not approval:
        return _approval_invalid("—", "не указано")
    try:
        uuid.UUID(str(approval))
    except (ValueError, AttributeError, TypeError):
        return _approval_invalid(str(approval), "не найдено")
    payload = json.dumps(params or {}, ensure_ascii=False, sort_keys=True)
    cur.execute(
        "update conn.approvals set consumed_at = now() "
        "where id = %s and status = 'approved' and consumed_at is null "
        "and expires_at > now() and connection_id = %s and provider_code = %s "
        "and op_id = %s and params = %s::jsonb returning id",
        (str(approval), conn["id"], conn["provider"], op["op_id"], payload))
    if cur.fetchone():
        return None
    return _approval_invalid(str(approval), _approval_reason(cur, str(approval)))


def _run_op(cur, conn: dict, op: dict, params: dict, origin: str, approval: str | None) -> dict:
    """Один вызов операции: согласование, лимит, исполнитель, аудит. Результат — словарь."""
    if op["side"] == "irreversible" and not approval:
        cur.execute(
            "insert into conn.approvals (connection_id, provider_code, op_id, side, params, origin) "
            "values (%s,%s,%s,%s,%s,%s) returning id::text, expires_at",
            (conn["id"], conn["provider"], op["op_id"], op["side"], json.dumps(params, ensure_ascii=False), origin))
        approval_id, expires = cur.fetchone()
        cur.execute(
            "insert into conn.calls (connection_id, provider_code, op_id, side, status, code, origin, actor, approval_id) "
            "values (%s,%s,%s,%s,'approval_required','pending',%s,%s,%s)",
            (conn["id"], conn["provider"], op["op_id"], op["side"], origin, os.environ.get("USER", "?"), approval_id))
        cur.connection.commit()
        return {"ok": False, "status": "approval_required", "approval": approval_id, "origin": origin,
                "expires": str(expires), "op": op["op_id"], "side": op["side"],
                "confirm": f"connctl.py approve {approval_id}"}

    if op["side"] == "irreversible":
        # G2: заявка привязана к подключению/провайдеру/операции/параметрам,
        # имеет срок и расходуется ровно один раз (атомарно, до исполнителя).
        refusal = consume_approval(cur, approval, conn, op, params)
        if refusal:
            return refusal

    fits, note = limit_of(cur, op)
    if not fits:
        cur.execute(
            "insert into conn.calls (connection_id, provider_code, op_id, side, status, code, origin, actor) "
            "values (%s,%s,%s,%s,'denied','limit',%s,%s)",
            (conn["id"], conn["provider"], op["op_id"], op["side"], origin, os.environ.get("USER", "?")))
        cur.connection.commit()
        return {"ok": False, "error": f"лимит сервиса исчерпан: {note}"}

    executor = EXECUTORS.get((conn["provider"], op["op_id"]))
    if executor is None:
        return {"ok": False, "error": f"исполнитель для {conn['provider']}.{op['op_id']} ещё не реализован"}
    secrets = secrets_of(cur, conn["id"])
    started = time.monotonic()
    raw = None
    try:
        result = executor(secrets, params)
        if isinstance(result, tuple) and len(result) == 3:
            ok, text, raw = result
        else:
            ok, text = result
        status, code = ("ok", None) if ok else ("error", "service")
    except SystemExit as exc:
        ok, text, status, code = False, str(exc), "error", "params"
    except Exception as exc:  # сеть, DNS, таймаут — ошибка вызова, а не программы
        ok, text, status, code = False, f"{type(exc).__name__}: {exc}", "error", "exception"
    ms = int((time.monotonic() - started) * 1000)
    cur.execute(
        "insert into conn.calls (connection_id, provider_code, op_id, side, status, code, origin, actor, ms, approval_id) "
        "values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (conn["id"], conn["provider"], op["op_id"], op["side"], status, code, origin,
         os.environ.get("USER", "?"), ms, approval))
    if approval:
        # Решение (кто и когда) уже записано тем, кто подтвердил; исполнение
        # дописывает только результат. Раньше здесь перезаписывались
        # decided_at/decided_via, и голос из HTTP-канала терялся.
        cur.execute(
            "update conn.approvals set result=%s, decided_at=coalesce(decided_at, now()), "
            "decided_via=coalesce(decided_via, %s) where id=%s",
            (json.dumps({"ok": ok, "text": str(text)[:400]}, ensure_ascii=False), origin, approval))
        cur.execute("update conn.calls set status=%s where approval_id=%s and status='approval_required'",
                    (status, approval))
    audit(cur, "invoke", conn["id"], {"op": op["op_id"], "side": op["side"], "ok": ok, "origin": origin, "ms": ms})
    cur.connection.commit()
    out = {"ok": ok, "text": str(text), "op": op["op_id"], "side": op["side"], "ms": ms}
    if raw is not None:
        out["raw"] = raw
    return out


def invoke_op(cur, connection: str, op_code: str, params: dict, origin: str = "max",
              approval: str | None = None) -> dict:
    """Вызов операции из HTTP-канала (conn_api): тот же путь, что у CLI, но без печати."""
    try:
        conn, op, merged = _prepare(cur, connection, op_code, params, origin)
    except SystemExit as exc:
        message = str(exc)
        if "не найдено" in message:
            status = "not_found"
        elif "несколько" in message or "уточните" in message:
            status = "invalid_params"
        else:
            status = "error"
        return {"ok": False, "status": status, "error": message}
    return _run_op(cur, conn, op, merged, origin, approval)


def cmd_invoke(cur, args) -> int:
    """Выполнить объявленную операцию из терминала. Необратимые — только после согласования."""
    params = {}
    for item in args.param or []:
        if "=" not in item:
            raise SystemExit(f"параметр без '=': {item}")
        key, value = item.split("=", 1)
        params[key] = value
    out = invoke_op(cur, args.connection, args.op, params, args.origin or "cli", args.approval)
    if out.get("status") == "approval_required":
        print(json.dumps(out, ensure_ascii=False))
        return 2
    ms = out.get("ms")
    print(f"{'OK  ' if out.get('ok') else 'FAIL'} {out.get('op') or args.op}  {ms if ms is not None else ''} ms".rstrip())
    print(out.get("text") or out.get("error") or "")
    return 0 if out.get("ok") else 1


APPROVAL_DECISIONS = {"approve": "approved", "deny": "denied"}


def decide_approval(cur, approval: str, decision: str, via: str = "api") -> dict:
    """Записать решение согласования из доверенного клиента (HTTP-путь).

    Модель: решается только `pending`; голос фиксируется один раз (`decided_at`,
    `decided_via`) и не перезаписывается; просроченное `pending` переводится в
    `expired` и не исполняется. Это запись решения, а не разрешение на вызов:
    `_run_op` по-прежнему требует `status='approved'`, поэтому здесь нельзя
    «одобрить на повторе».

    Возвращает `{"found", "status", "changed"}`; HTTP-коды и тексты — у conn_api.
    """
    new = APPROVAL_DECISIONS[decision]
    cur.execute(
        "select status, expires_at < now(), provider_code, op_id, connection_id::text "
        "from conn.approvals where id = %s", (approval,))
    row = cur.fetchone()
    if not row:
        return {"found": False}
    status, past, provider, op_id, connection = row
    if status == "pending" and past:
        cur.execute("update conn.approvals set status='expired' where id=%s and status='pending'", (approval,))
        changed = cur.rowcount == 1
        if changed:
            audit(cur, "approval.expired", connection, {"approval": approval, "via": "expiry"})
        cur.connection.commit()
        return {"found": True, "status": "expired", "changed": changed}
    if status != "pending":
        return {"found": True, "status": status, "changed": False}
    cur.execute(
        "update conn.approvals set status=%s, decided_at=now(), decided_via=%s "
        "where id=%s and status='pending'", (new, via, approval))
    changed = cur.rowcount == 1
    if not changed:  # параллельное решение успело раньше — читаем, что записалось
        cur.execute("select status from conn.approvals where id = %s", (approval,))
        status = cur.fetchone()[0]
        return {"found": True, "status": status, "changed": False}
    audit(cur, f"approval.{new}", connection,
          {"approval": approval, "op": f"{provider}.{op_id}", "via": via})
    if new == "denied":
        # Заявка в журнале закрывается отказом — иначе она навсегда осталась бы
        # «approval_required», хотя решение уже принято.
        cur.execute(
            "update conn.calls set status='denied' where approval_id=%s "
            "and status='approval_required'", (approval,))
    cur.connection.commit()
    return {"found": True, "status": new, "changed": True}


def cmd_approve(cur, args) -> int:
    """Подтвердить или отклонить согласование — из того канала, где ждёт человек."""
    cur.execute("select status, op_id, provider_code, origin from conn.approvals where id = %s", (args.id,))
    row = cur.fetchone()
    if not row:
        raise SystemExit(f"согласование не найдено: {args.id}")
    status, op_id, provider, origin = row
    if status != "pending":
        raise SystemExit(f"согласование уже {status}")
    new = "denied" if args.deny else "approved"
    cur.execute("update conn.approvals set status=%s, decided_at=now(), decided_via=%s where id=%s", (new, origin, args.id))
    cur.connection.commit()
    print(f"{new.upper()} {provider}.{op_id}  {args.id}")
    if new == "approved":
        print(f"выполнить: connctl.py invoke {provider}:... {op_id} --approval {args.id}")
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
    token = secrets_of(cur, conn["id"]).get("TOKEN", "")
    if not token:
        raise SystemExit("в коннекте нет секрета TOKEN")

    started = time.monotonic()
    ok, text = git_push_for_token(token, work, args.branch, args.repo)
    ms = int((time.monotonic() - started) * 1000)
    cur.execute(
        "insert into conn.calls (connection_id, provider_code, op_id, side, status, code, origin, actor, ms) "
        "values (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (conn["id"], "github", "push", "write", "ok" if ok else "error",
         None if ok else (text.split(":", 1)[-1].strip()[:160] or "error"), "cli", os.environ.get("USER", "?"), ms),
    )
    audit(cur, "push", conn["id"], {"ok": ok, "dir": str(work)})
    cur.connection.commit()
    print(f"{'OK  ' if ok else 'FAIL'} {text}  {ms} ms")
    return 0 if ok else 1


def cmd_release(cur, args) -> int:
    """Создать (или обновить) релиз на GitHub, не показывая токен агенту.

    Токен берётся из реестра на один HTTP-вызов. Повторный запуск с тем же тегом
    обновляет описание, а не падает: релиз — это обещание, его правят, а не плодят.
    """
    conn = resolve(cur, args.connection)
    if conn["provider"] != "github":
        raise SystemExit(f"коннект {conn['label']} — провайдер {conn['provider']}, а нужен github")
    repo = (args.repo or "").strip()
    if not repo:
        remote = subprocess.run(["git", "-C", str(Path(args.dir).expanduser()), "remote", "get-url", "origin"],
                                capture_output=True, text=True).stdout.strip()
        m = re.search(r"github\.com[:/]+([^/]+)/([^/\s]+?)(?:\.git)?$", remote or "")
        if not m:
            raise SystemExit("нужен --repo owner/name: origin не по GitHub-адресу")
        repo = f"{m.group(1)}/{m.group(2)}"
    token = secrets_of(cur, conn["id"]).get("TOKEN", "")
    if not token:
        raise SystemExit("в коннекте нет секрета TOKEN")
    body = args.notes or ""
    if args.notes_file:
        body = Path(args.notes_file).expanduser().read_text(encoding="utf-8")
    payload = {"tag_name": args.tag, "name": args.name or args.tag, "body": body,
               "draft": False, "prerelease": False}

    def call(method: str, url: str, data: dict | None):
        raw = json.dumps(data).encode() if data is not None else None
        req = urllib.request.Request(url, data=raw, method=method, headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
            "User-Agent": "dsh-connections",
        })
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status, json.loads(resp.read().decode() or "{}")
        except urllib.error.HTTPError as error:
            text = error.read().decode(errors="replace")
            try:
                return error.code, json.loads(text)
            except ValueError:
                return error.code, {"message": text[:300]}

    started = time.monotonic()
    status, data = call("POST", f"https://api.github.com/repos/{repo}/releases", payload)
    if status == 422 and "already_exists" in json.dumps(data):
        status_get, existing = call("GET", f"https://api.github.com/repos/{repo}/releases/tags/{args.tag}", None)
        if status_get == 200 and existing.get("id"):
            status, data = call("PATCH", f"https://api.github.com/repos/{repo}/releases/{existing['id']}", payload)
    ms = int((time.monotonic() - started) * 1000)
    ok = status in (200, 201)
    cur.execute(
        "insert into conn.calls (connection_id, provider_code, op_id, side, status, code, origin, actor, ms) "
        "values (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (conn["id"], "github", "release", "write", "ok" if ok else "error",
         None if ok else str(status), "cli", os.environ.get("USER", "?"), ms),
    )
    audit(cur, "release", conn["id"], {"ok": ok, "tag": args.tag, "repo": repo})
    cur.connection.commit()
    if ok:
        print(f"OK   {repo} {args.tag} -> {data.get('html_url','')}  {ms} ms")
        return 0
    print(f"FAIL {status} {json.dumps(data, ensure_ascii=False)[:300]}  {ms} ms")
    return 1


# ------------------------------------------------------------- установка

def split_sql(text: str) -> list[str]:
    """Режет SQL на операторы по `;`, не трогая литералы, комментарии и `$$`-тела.

    Схема появится в репозитории позже (C6); `text.split(';')` сломал бы функции
    `language plpgsql`, поэтому разбор идёт посимвольно с учётом кавычек.
    """
    statements: list[str] = []
    buf: list[str] = []
    quote: str | None = None  # "'", '"' или dollar-тег вроде "$$"
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if quote is not None:
            if quote.startswith("$"):
                if text.startswith(quote, i):
                    buf.append(quote)
                    i += len(quote)
                    quote = None
                    continue
                buf.append(ch)
                i += 1
                continue
            buf.append(ch)
            if ch == quote:
                if i + 1 < n and text[i + 1] == quote:  # '' и "" — экранированная кавычка
                    buf.append(quote)
                    i += 2
                    continue
                quote = None
            i += 1
            continue
        if text.startswith("--", i):
            end = text.find("\n", i)
            if end == -1:
                buf.append(text[i:])
                i = n
            else:
                buf.append(text[i:end + 1])
                i = end + 1
            continue
        if text.startswith("/*", i):
            end = text.find("*/", i + 2)
            if end == -1:
                buf.append(text[i:])
                i = n
            else:
                buf.append(text[i:end + 2])
                i = end + 2
            continue
        if ch in ("'", '"'):
            quote = ch
            buf.append(ch)
            i += 1
            continue
        if ch == "$":
            match = re.match(r"\$[A-Za-z_][A-Za-z0-9_]*\$|\$\$", text[i:])
            if match:
                quote = match.group(0)
                buf.append(quote)
                i += len(quote)
                continue
        if ch == ";":
            statement = "".join(buf).strip()
            if statement:
                statements.append(statement)
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        statements.append(tail)
    return statements


def cmd_init(args) -> int:
    """Создаёт `CONN_HOME`, ключ и токен, затем проверяет склад (`select 1`).

    Порядок намеренный: если склад недоступен, артефакты уже на месте — человеку
    не нужно чинить DSN, чтобы получить ключ. Каталог провайдеров здесь не
    заполняется: это шаг C6, а не установка.
    """
    home = config.home()
    try:
        home.mkdir(parents=True, exist_ok=True)
        os.chmod(home, 0o700)
    except OSError as exc:
        raise SystemExit(f"не удалось подготовить {home}: {exc}")

    master_key()
    token_path = write_api_token()
    print(f"CONN_HOME: {home}")
    print(f"ключ: {config.master_key_file()}")
    print(f"токен: {token_path}")

    if config.store() == "file":
        raise SystemExit(
            "склад file ещё не реализован (шаг C4) — init пока проверяет только postgres; "
            "артефакты ключа и токена уже созданы"
        )

    conn = db()
    try:
        cur = conn.cursor()
        try:
            cur.execute("select 1")
            cur.fetchone()
        finally:
            cur.close()
    finally:
        conn.close()
    # Владелец нужен раньше первого подключения: conn.connections.owner_user —
    # внешний ключ на conn.users, и `add` падает на чистой базе (C-1).
    conn = db()
    try:
        cur = conn.cursor()
        try:
            cur.execute(
                "insert into conn.users (id, title, kind) values (%s, %s, 'owner') "
                "on conflict (id) do nothing",
                (os.environ.get("CONN_ACTOR", "owner"), "Владелец"),
            )
            cur.connection.commit()
        finally:
            cur.close()
    finally:
        conn.close()
    print("store: pg ok")
    print("каталог провайдеров не заполняется здесь: это шаг C6")
    return 0


def _schema_and_migrations(schema: Path) -> list[Path]:
    """Схема + идемпотентные миграции для уже существующих БД.

    `server/sql/0xx_*.sql` лежат рядом со `schema/`, применяются по имени и
    только если каталог существует: путь `CONN_SCHEMA_FILE` в тестах может
    указывать в одиночный файл, и тогда миграций просто нет.
    """
    paths = [schema]
    migrations = schema.parent.parent / "sql"
    if migrations.is_dir():
        paths.extend(sorted(migrations.glob("*.sql")))
    return paths


def cmd_migrate(args) -> int:
    """Идемпотентно применяет `server/schema/conn.sql` и `server/sql/*.sql`."""
    schema = config.schema_file()
    if not schema.exists():
        raise SystemExit(
            f"нет схемы {schema}: migrate применяет `server/schema/conn.sql`; "
            "в репозитории этого файла пока нет (шаг C6) — положите его и повторите"
        )
    texts: list[tuple[Path, str]] = []
    for path in _schema_and_migrations(schema):
        try:
            texts.append((path, path.read_text(encoding="utf-8")))
        except OSError as exc:
            raise SystemExit(f"не читается схема {path}: {exc}")
    statements: list[str] = []
    for _path, text in texts:
        statements.extend(split_sql(text))
    if not statements:
        raise SystemExit(f"схема {schema} пуста — применять нечего")

    conn = db()
    try:
        cur = conn.cursor()
        try:
            for statement in statements:
                cur.execute(statement)
        finally:
            cur.close()
    finally:
        conn.close()
    print(f"migrate: применено операторов {len(statements)} из {schema} и {len(texts) - 1} миграций")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="connctl", description="реестр подключений к внешним сервисам")
    parser.add_argument("--version", action="version", version=f"dsh-myConnects {__version__}")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser(
        "init",
        help="создать CONN_HOME, ключ, токен и проверить склад",
        description="Создаёт CONN_HOME (0700), master.key (0600) и api-token (0600), "
                    "затем проверяет склад запросом select 1 (нужен CONN_DSN).",
    )
    p.set_defaults(fn=cmd_init, needs_db=False)
    p = sub.add_parser(
        "migrate",
        help="применить server/schema/conn.sql (идемпотентно)",
        description="Идемпотентно применяет server/schema/conn.sql; без файла схемы "
                    "отказывает одной строкой, без стека.",
    )
    p.set_defaults(fn=cmd_migrate, needs_db=False)

    p = sub.add_parser("providers")
    p.add_argument("--long", action="store_true", help="печатать ссылки поддержки целиком")
    p.set_defaults(fn=cmd_providers)
    p = sub.add_parser("list")
    p.add_argument("--json", action="store_true", help="машинный вывод для агента")
    p.set_defaults(fn=cmd_list)
    p = sub.add_parser("ops")
    p.add_argument("provider", nargs="?", help="код провайдера; без него — все")
    p.add_argument("--json", action="store_true", help="машинный вывод для агента")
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

    p = sub.add_parser("show")
    p.add_argument("ref")
    p.add_argument("--json", action="store_true", help="машинный вывод для агента")
    p.set_defaults(fn=cmd_show)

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

    p = sub.add_parser("release", help="создать или обновить релиз GitHub через коннект")
    p.add_argument("--connection", default="git", help="метка или id коннекта github")
    p.add_argument("--tag", required=True, help="тег, который уже отправлен в GitHub")
    p.add_argument("--name", help="заголовок релиза (по умолчанию = тег)")
    p.add_argument("--notes", help="текст описания")
    p.add_argument("--notes-file", help="файл с описанием (перекрывает --notes)")
    p.add_argument("--repo", help="owner/name")
    p.add_argument("--dir", default=".", help="репозиторий, из которого взять origin")
    p.set_defaults(fn=cmd_release)

    p = sub.add_parser("invoke", help="выполнить объявленную операцию")
    p.add_argument("connection")
    p.add_argument("op")
    p.add_argument("--param", action="append", metavar="KEY=VALUE")
    p.add_argument("--origin", choices=("chat", "telegram", "max", "cli"),
                   help="канал, откуда пришёл запрос; туда уйдёт согласование")
    p.add_argument("--approval", help="id уже подтверждённого согласования")
    p.set_defaults(fn=cmd_invoke)

    p = sub.add_parser("approve", help="подтвердить согласование")
    p.add_argument("id")
    p.add_argument("--deny", action="store_true")
    p.set_defaults(fn=cmd_approve)

    p = sub.add_parser("report", help="матрица обкатки: операции и исходы вызовов")
    p.set_defaults(fn=cmd_report)

    p = sub.add_parser("audit"); p.add_argument("-n", type=int, default=20); p.set_defaults(fn=cmd_audit)

    p = sub.add_parser("rm"); p.add_argument("ref"); p.set_defaults(fn=cmd_rm)

    args = parser.parse_args()
    if not getattr(args, "needs_db", True):
        return args.fn(args)
    if args.cmd == "secret":
        # Секрет шифруется: без cryptography сообщение обязано называть его, а не
        # склад — DoD A3 проверяет именно эту строку.
        _aesgcm()
    conn = db()
    with conn.cursor() as cur:
        return args.fn(cur, args)


if __name__ == "__main__":
    sys.exit(main())
