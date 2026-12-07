# Operations

## Health

```bash
curl -s 127.0.0.1:8010/health          # {"ok": true, "db": "ok", "version": "0.1.0"}
curl -s -H "Authorization: Bearer $(cat ~/.dsh/conn/api.token)" 127.0.0.1:8010/providers | head -c 200
```

## Daily

- `connctl.py logs --limit 50` — what the agents called and what failed.
- `connctl.py stats` — failures per provider for the last 24 hours.
- A connection whose check failed twice in a row is reported by the panel badge
  and by the `memory-owed`-style notice in chat.

## Rotating a credential

```bash
python3 server/connctl.py set brevo:main BREVO_API_KEY
python3 server/connctl.py check brevo:main
```

The old value is replaced; the journal records the change without the value.

## Backup

- Database: `pg_dump` from `ShelMX/dsh-mySupabase`.
- Master key: `~/.dsh/conn/master.key` — without it the ciphertext is unreadable;
  keep it in the password manager, not next to the dump.
