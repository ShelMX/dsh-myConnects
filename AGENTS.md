# AGENTS.md — dsh-myConnects

Protocol for an agent that installs, upgrades or repairs the connector service.
Read [README.md](README.md) and `docs/ARCHITECTURE.md` before changing anything.

## Step 1. Check correspondence

```bash
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8010/health
docker ps --filter name=supabase-db --format '{{.Names}} {{.Status}}'
python3 server/connctl.py providers | head -5
```

- `200` from `/health` means the service already runs: reuse it, do not start a
  second instance on the same port.
- No `supabase-db` means the database is missing: install `ShelMX/dsh-mySupabase`
  first, then come back.
- A non-empty provider list means migrations were applied; an empty list with a
  healthy service means `connctl.py init` was not run.

## Step 2. Port the code (optional)

```bash
python3 server/connctl.py export > /tmp/conn.json     # refs + field names, no values
python3 server/connctl.py import --file /tmp/conn.json
```

Import adds only refs that do not exist; it never overwrites a secret.

## Step 3. Install the panel

```bash
dsh plugin --profile web add ./panel/connectors-panel
```

The plugin registers `sidebar.footer.action` (registry page) and a composer pill
that opens the compact view. Restart the web server through its gate; a page
refresh is not enough for host-side routes.

## Step 4. Dependencies (optional)

`scripts/install.sh` creates `server/venv` with `cryptography` and
`psycopg[binary]`. Node is not needed: the panel is plain ESM.

## Step 5. Configure and verify

```bash
python3 server/connctl.py init            # key file + provider catalogue
./scripts/verify.sh                       # health, providers, one live check
```

Expected: `health ok`, `providers >= 10`, `checks: <provider> ok`.

## Upgrading

1. `git pull --ff-only`
2. `python3 server/connctl.py migrate` (applies the SQL the release names)
3. `systemctl --user restart dsh-conn`
4. `./scripts/verify.sh`
5. Roll back with `git checkout <previous tag>` and the same two commands.

## Boundaries

- Never print a secret: `connctl.py show` prints field names and state, values only
  with `--reveal` which the agent must not use.
- Never edit `conn.connections` rows by hand; the ciphertext format is versioned.
- Never expose `8010`/`8011` outside localhost; tunnels are the only door.
- Do not restart the DSH desktop application to fix the panel; restart the web
  server that hosts it.
