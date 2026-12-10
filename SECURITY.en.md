# Security policy

## Reporting

Open a private security advisory on GitHub. Do not open a public issue about a
vulnerability: it discloses the problem before the fix.

## What counts as a secret

- provider tokens and keys (`BOT_TOKEN`, API keys, app passwords);
- connection strings with a login and password, private SSH keys;
- connection field values: they are encrypted with AES-256-GCM
  (`enc:v1:<key>:<iv>:<tag>:<data>`); the key is `$CONN_HOME/master.key` (0600),
  outside the repository and outside the database;
- `$CONN_HOME/api-token` — the HTTP API and MCP token.

## What we promise

- Secrets do not leave the owner's machine; they are absent from the repository and
  the logs. The CLI prints field names and state, and never prints values.
- `conn-api` listens on `127.0.0.1:8010` only, MCP on `127.0.0.1:8090` only; no port
  is opened to the outside. The panel reaches the API through the DSH host route.
- An MCP request without `x-conn-token` receives `401`; the token comparison is
  constant-time.
- An irreversible-operation approval is a database row bound to the connection,
  operation and canonical parameters. It lives for one hour and is consumed
  atomically exactly once; the decision is recorded through `POST /approvals/<id>`
  and does not execute the operation itself.
- The relay address and the database tenant are owner settings (`CONN_RELAY_*`,
  `CONN_DB_USER`); without them the code refuses instead of contacting someone
  else's host.
- CI runs `scripts/repo_secret_scan.py` and `scripts/scan_secrets.py`; a match fails
  the build. A found secret ships as the next patch, named in the first line of the
  release.

## What is not a vulnerability

- Local access to `master.key` or `api-token` by the same user with `0600`
  permissions: it is their machine and their keys.
- Forging `x-conn-origin` from a local client: it is journal metadata, not
  authorization.
- The service refusing to work without PostgreSQL: the store is required and
  `GET /health` honestly answers `503 {"store":"down"}`.
- A provider error delivered with HTTP 200 (`success:false`): it is a handled
  operation error, not a vulnerability.
