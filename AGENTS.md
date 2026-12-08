# AGENTS.md — dsh-myConnects

Protocol for an agent that installs, upgrades or repairs the connector service.
Read [README.md](README.md) and `docs/ARCHITECTURE.md` before changing anything.

## Step 1. Check correspondence

```bash
curl -s -o /dev/null -w '%{http_code}\n' -H "x-conn-token: $(cat ~/.dsh/conn/api-token)" http://127.0.0.1:8010/health
docker ps --filter name=supabase-db --format '{{.Names}} {{.Status}}'
python3 server/connctl.py providers | head -5
```

- `200` from `/health` means the service already runs: reuse it, do not start a
  second instance on the same port.
- No `supabase-db` means the database is missing: install `ShelMX/dsh-mySupabase`
  first, then come back.
- A non-empty provider list means the catalogue is seeded; an empty list with a
  healthy service means the schema step (`migrate`) has not been run yet.
  `200` from `/health` means API answered `select 1`; `503 {"store":"down"}`
  means the process is alive but the store is not. `connctl.py init` repeats the check.

## Step 2. Store and key

```bash
python3 server/connctl.py init       # CONN_HOME, master.key, api-token, `select 1`
python3 server/connctl.py migrate    # applies server/schema/conn.sql idempotently
```

`init` creates the artifacts before it touches the store, so a missing DSN still
leaves a valid key and token. While `server/schema/conn.sql` is absent from the
repository, `migrate` refuses with a clear message (no traceback) — that file is
part of the schema step, not of this one.

## Step 3. Install the panel

```bash
dsh plugin --profile desktop add ./panel/connectors-panel   # Linux: --profile web
```

The plugin registers `sidebar.footer.action` (registry page) and a composer pill
that opens the compact view. Restart the web server through its gate; a page
refresh is not enough for host-side routes.

## Step 4. Dependencies (optional)

`scripts/install.sh` creates `$CONN_HOME/venv` (default `~/.dsh/conn/venv`)
with `cryptography`, `PyYAML`, and `psycopg2-binary` only for Postgres. Node is not needed: the panel is plain ESM.

## Step 5. Configure and verify

```bash
python3 server/connctl.py init            # key, token, store check (`store: pg ok`)
./scripts/verify.sh                       # health, providers, one live check
```

Expected: `health ok`, provider count printed (the catalogue is filled by
`migrate`; zero until that step lands), `checks: <provider> ok` when a connection exists.

## Upgrading

1. `git pull --ff-only`
2. `python3 server/connctl.py migrate` (applies the SQL the release names)
3. restart: `systemctl --user restart dsh-conn` (Linux) or
   `launchctl kickstart -k gui/$(id -u)/ru.local.dsh-conn-api` (macOS)
4. `./scripts/verify.sh`
5. Roll back with `git checkout <previous tag>` and the same two commands.

## Boundaries

- Never print a secret: `connctl.py show` prints field names and state; plaintext
  values are not printed by the CLI at all.
- Never edit `conn.connections` rows by hand; the ciphertext format is versioned.
- Never expose `8010`/`8090` outside localhost; tunnels are the only door.
- Do not restart the DSH desktop application to fix the panel; restart the web
  server that hosts it.
