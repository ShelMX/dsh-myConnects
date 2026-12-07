#!/usr/bin/env python3
"""Обменять OAuth-код Google на refresh-токен и положить его в реестр подключений.

Код одноразовый и живёт ~10 минут, поэтому запускать сразу после согласия:
    ./venv/bin/python exchange_google_code.py '4/0A...'
Секреты (client_secret, refresh_token) не печатаются — только их подсказки.
"""
import json
import sys
import urllib.error
import urllib.parse
import urllib.request

import connctl

REDIRECT = "http://127.0.0.1:8765/"


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: exchange_google_code.py <code> [label]")
        return 64
    code = sys.argv[1].strip()
    label = sys.argv[2] if len(sys.argv) > 2 else "гуглятинка"

    cur = connctl.db().cursor()
    cur.execute(
        "select id::text from conn.connections where provider = %s and label = %s",
        ("google-workspace", label),
    )
    row = cur.fetchone()
    if not row:
        print(f"нет подключения google-workspace с меткой {label!r}")
        return 1
    connection = row[0]
    values = connctl.secrets_of(cur, connection)

    body = urllib.parse.urlencode({
        "code": code,
        "client_id": values.get("GOOGLE_CLIENT_ID", ""),
        "client_secret": values.get("GOOGLE_CLIENT_SECRET", ""),
        "redirect_uri": REDIRECT,
        "grant_type": "authorization_code",
    }).encode()
    request = urllib.request.Request("https://oauth2.googleapis.com/token", data=body, method="POST")
    try:
        payload = json.load(urllib.request.urlopen(request, timeout=25))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        print(f"обмен не удался: HTTP {exc.code} {detail}")
        return 1

    refresh = payload.get("refresh_token") or ""
    if not refresh:
        print("Google не вернул refresh_token: повторите согласие с prompt=consent")
        return 1
    hint = connctl.save_secret(cur, connection, "GOOGLE_REFRESH_TOKEN", refresh)
    connctl.db().commit()
    print(f"refresh_token сохранён (…{hint}), scope: {payload.get('scope', '')[:90]}")

    ok, note, status = connctl.run_check(cur, connctl.resolve(cur, connection))
    connctl.db().commit()
    print(f"проверка: {'OK' if ok else 'FAIL'} — {note} (код {status})")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
