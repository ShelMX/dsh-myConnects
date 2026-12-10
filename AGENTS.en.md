# Agent guide: dsh-myConnects

Product: a registry of connections to external services for a DSH agent.
Environment: Ubuntu 22.04/24.04 or macOS 13+, DSH web or desktop, Python 3.12+.
The step order is the "Repository formatting standard" §6 (a workspace document of
the project). A step is skipped only with the note "not applicable, because …".

Thread mentor: not applicable, because the product does not create its own thread;
it works as a service and a panel inside an existing DSH thread.

## 1. Check correspondence

| What | Command | Expected |
|---|---|---|
| OS | `lsb_release -ds` (Linux) or `sw_vers -productVersion` (macOS) | Ubuntu 22.04/24.04 or macOS 13+ |
| DSH | `dsh --version` | ≥ 0.2.2-rc.5 |
| Python | `python3 -V` | 3.12+ |
| Service installed | `curl -s -o /dev/null -w '%{http_code}\n' -H "x-conn-token: $(cat ~/.dsh/conn/api-token)" http://127.0.0.1:8010/health` | `200`, or connection refused (then install) |
| API port free | `ss -ltnp \| grep 8010` (Linux) or `lsof -nP -iTCP:8010 -sTCP:LISTEN` | empty or our process |
| MCP port free | `ss -ltnp \| grep 8090` or `lsof -nP -iTCP:8090 -sTCP:LISTEN` | empty or our process |
| Store | `python3 server/connctl.py providers` | provider list; empty — schema not applied |

Any item fails → **stop**, name the item and what was expected. If `/health`
already answers `200`, the service is installed: do not start a second instance on
the same port.

## 2. Porting

- Another OS: Linux installs `~/.config/systemd/user/dsh-conn{,-mcp}.service`,
  macOS — `~/Library/LaunchAgents/ru.local.dsh-conn-{api,mcp}.plist`. Both are
  installed by `scripts/install.sh`; no separate file needs editing.
- Another DSH flavour: the profile name in `dsh plugin --profile <web|desktop> add …`;
  panel routes live on the DSH host, so the client plugin is picked up by a host
  restart, not by a page reload.
- Verified: Ubuntu 22.04/24.04 and macOS 13+. Not verified: Windows, other macOS
  versions — treat as unknown.

## 3. Installation

```bash
git clone https://github.com/ShelMX/dsh-myConnects.git
cd dsh-myConnects
python3 server/connctl.py init          # ~/.dsh/conn, master.key, api-token, select 1
python3 server/connctl.py migrate       # server/schema/conn.sql + server/sql/*.sql
./scripts/install.sh                    # venv, dependencies, unit/LaunchAgent
./scripts/verify.sh                     # health, providers, one live check
dsh plugin --profile web add ./panel/connectors-panel
```

For the desktop profile the last command is
`dsh plugin --profile desktop add ./panel/connectors-panel`. Restart the DSH
host only through its gate `bash scripts/restart_gate.sh` (in the project
workspace); a page reload does not replace it.

Check: `./scripts/verify.sh` prints `health ok`, the provider count and one check
result; the DSH sidebar gains "Подключения".

## 4. Dependencies

`scripts/install.sh` creates `$CONN_HOME/venv` (default `~/.dsh/conn/venv`) with
`cryptography` and `PyYAML`, and `psycopg2-binary` only for
`CONN_STORE=postgres`. Node is not needed: the panel is plain ESM.

Check after installation:

```bash
"$CONN_HOME/venv/bin/python" -c 'import cryptography, yaml; print("deps ok")'
"$CONN_HOME/venv/bin/python" -c 'import psycopg2; print("pg ok")'   # postgres only
```

## 5. Configuration

1. Values are entered in `~/.dsh/conn/conn.json` (ports, store, `caBundle`, `relay`)
   or through `CONN_*` variables; secrets go through `connctl.py secret`, not a
   file. The full list is in `docs/CONFIG.md`.
2. Success check: `./scripts/verify.sh` → `health ok`, `checks: … ok` when a
   connection exists; `python3 server/connctl.py show <ref>` prints field names and
   state, not values.
3. Configuration rollback: restore the previous `conn.json` from a copy and restart
   the service; remove a connection with `python3 server/connctl.py rm <ref>`.

## 6. Upgrade and rollback

- Upgrade: `git pull --ff-only`; `python3 server/connctl.py migrate` (schema and
  idempotent migrations, including `origin`/`consumed_at`); restart both services —
  `systemctl --user restart dsh-conn.service dsh-conn-mcp.service` (Linux) or
  `launchctl kickstart -k gui/$(id -u)/ru.local.dsh-conn-api` and `…-mcp` (macOS);
  then `./scripts/verify.sh`.
- Rollback: `git checkout <previous tag>`, the same `migrate` and restart, then
  `./scripts/verify.sh`. Migrations only extend the schema; a code rollback does not
  delete data.

## 7. Behaviour rules

- Do not read or print secrets: the human enters values; the CLI shows field names
  and state.
- In an agent thread call the operation **as a tool**, not `connctl.py` in bash; the
  CLI is for installation, migrations and human approval.
- Never approve an irreversible operation "for the owner": after
  `approval_required`, show the id and wait for the human decision.
- Do not enable `CONN_MCP_EXPOSE=all` without need and do not expose `8010`/`8090`:
  external access is configured by the owner.
- Restart DSH only through the gate `scripts/restart_gate.sh`; a gate refusal is
  investigated, not bypassed.
- Upgrade order: `migrate`, restart the connector (both services), then DSH.
- Never edit the live profile `~/.dsh/profiles/**` by hand.
- **Edits from one working day ship as one release.** The number is raised once
  after the owner accepts the work; "fixed a text" and "moved a file" produce a line
  in `[Unreleased]`, not a new release.

## 8. What must not be changed

- The live DSH profile, other people's files and other people's connections.
- The database schema without a migration: changes only through `server/sql/*.sql`.
- Public contracts: operation and tool names, the response shape, error codes.
- The task wording, so that it matches the code.
- Secrets and their values; `master.key` is never copied into the repository or chat.

Verified: Ubuntu 24.04 and macOS 13+, 2026-12-10 — the check and installation
commands were run on working machines. A from-scratch install on a clean machine was
not run in this release: treat that item as unconfirmed until a separate run.
