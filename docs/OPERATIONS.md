# Operations

## Health

```bash
TOKEN=$(cat ~/.dsh/conn/api-token)
curl -s -H "x-conn-token: $TOKEN" 127.0.0.1:8010/health            # {"ok": true}
curl -s -H "x-conn-token: $TOKEN" 127.0.0.1:8010/providers | head -c 200
```

## Daily

- `connctl.py audit -n 50` — what the agents called and what changed.
- `connctl.py check <ref>` — re-check one connection; failures are reported by the
  panel badge and by the chat notice.
- A connection whose check failed twice in a row is reported by the panel badge
  and by the `memory-owed`-style notice in chat.

## Rotating a credential

```bash
python3 server/connctl.py secret brevo:main BREVO_API_KEY
python3 server/connctl.py check brevo:main
```

The old value is replaced; the journal records the change without the value.

## Backup

- Database: `pg_dump` from `ShelMX/dsh-mySupabase`.
- Master key: `~/.dsh/conn/master.key` — without it the ciphertext is unreadable;
  keep it in the password manager, not next to the dump.
