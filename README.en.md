# dsh-myConnects

One registry for every external service a DSH agent talks to: who owns the
connection, what it may do, how often, and what happened. Secrets stay encrypted
on the owner's server; the agent asks for a capability, never for a key.

[![ci](https://github.com/ShelMX/dsh-myConnects/actions/workflows/ci.yml/badge.svg)](https://github.com/ShelMX/dsh-myConnects/actions/workflows/ci.yml)
[![release](https://img.shields.io/github/v/release/ShelMX/dsh-myConnects)](https://github.com/ShelMX/dsh-myConnects/releases)
[![license](https://img.shields.io/badge/license-MIT%20%2F%20CC%20BY%204.0-blue)](LICENSE)

[Русский](README.md) · English · [中文](README.zh.md)

## Contents

- [Status and platforms](#status-and-platforms)
- [Features](#features)
- [Diagram](#diagram)
- [Installation](#installation)
- [Configuration](#configuration)
- [Dependencies](#dependencies)
- [Security](#security)
- [Development](#development)
- [Releases](#releases)
- [Limitations](#limitations)
- [License](#license)

## Status and platforms

| Parameter | Value |
|---|---|
| State | accepted by the owner, under development |
| OS | Ubuntu 22.04 / 24.04, macOS 13+ |
| DSH | ≥ 0.2.2-rc.5, web and desktop profiles |
| Runtime | Python 3.12+, Node not required |
| Data | PostgreSQL 15+ via [ShelMX/dsh-mySupabase](https://github.com/ShelMX/dsh-mySupabase) |
| Ports | `127.0.0.1:8010` (API and panel), `127.0.0.1:8090` (MCP) |

## Features

- **Registry** — a catalogue of providers (Telegram, MAX, Gmail, Yandex, Brevo,
  Cloudflare, Google Workspace, GitHub) with their fields, access mode and health.
- **Capability instead of a secret** — `connctl.py push --dir <repo>` performs a
  `git push` for an agent: the token is injected into the remote URL for the
  duration of one call and the remote is restored afterwards. The agent never sees
  it, and the call is journaled.
- **Operations, not free-form calls** — every provider declares what an agent may
  do: `read`, `write` or `irreversible`, the parameters, and the service limit with
  the date it was checked. 69 operations across 17 providers are declared today;
  the 18 that have an executor are published as agent tools (13 in the default
  profile after the product hide list).
- **Single invoke path** — `invoke(conn_ref, op_id, args)` resolves the
  connection, validates the arguments against the declared schema, applies the
  service limit, asks for approval when the operation is irreversible, executes,
  normalises the result and writes one journal row.
- **One error shape** — `{"ok": false, "status": "...", "code": "...",
  "error"/"text": "..."}`; MCP tools also set `isError: true`. Statuses:
  `invalid_params`, `approval_required`, `approval_invalid`, `not_found`,
  `error` (with `code`: `service`, `not_implemented`, `exception`) and
  `unavailable`. A provider error delivered with HTTP 200 (MAX `success:false`)
  is still an error.
- **Approvals in the request channel** — an irreversible call returns
  `approval_required` and an approval id; the channel that asked shows the button
  and records the decision with `POST /approvals/<id>`. The decision is not the
  execution: a repeated `invoke` with `approval` runs only when the row is
  approved, unexpired, unused and bound to the same connection, operation and
  canonical parameters.
- **Agent tools (MCP)** — `127.0.0.1:8090/mcp` speaks JSON-RPC (`initialize`,
  `tools/list`, `tools/call`). Every operation with an executor is published as
  `conn_<provider>_<op>`; registry management is `connections_*`. The full list
  and naming rules are in [`docs/MCP-TOOLS.md`](docs/MCP-TOOLS.md).
- **`POST /invoke`** — the same operation over HTTP for a channel that does not
  speak MCP.
- **`POST /approvals/<id>`** — decision over HTTP: `decision` (`approve`/`deny`)
  and `via` (whose voice). Idempotent; an expired request answers `410`.
- **Panel "Подключения"** — catalogue, list, editor, checks, journal and
  approvals in the DSH sidebar.
- **Documentation and support per provider** — `docs_url` (the API contract an
  agent reads), `support_url` (where a human asks for help) and `support_note`
  (how to ask, in words); the panel shows both links.

## Diagram

The flow of one call (Mermaid diagram, rendered by GitHub as an image):

```mermaid
flowchart LR
  A[DSH agent] -->|MCP tool / POST /invoke| B[conn-api]
  B --> C[registry: connection, operation, limit]
  C -->|irreversible| D[approval request]
  D -->|human decision| E[execution]
  C -->|read / write| E
  E --> F[provider: MAX, Telegram, Gmail, GitHub]
  E --> G[(conn.calls: one row)]
```

No panel screenshot is attached: a frame would show the owner's live connections,
and a fabricated frame is worse than none.

## Installation

```bash
git clone https://github.com/ShelMX/dsh-myConnects.git
cd dsh-myConnects
./scripts/install.sh            # venv, dependencies, unit/LaunchAgent, panel link
./scripts/verify.sh             # health, providers, one live check
dsh plugin --profile web add ./panel/connectors-panel   # desktop: --profile desktop
```

Restart the DSH host through its gate; a page refresh is not enough for host
routes. The full protocol is in [`AGENTS.md`](AGENTS.md), parameters in
[`docs/CONFIG.md`](docs/CONFIG.md).

## Configuration

| Parameter | Default | Meaning |
|---|---|---|
| `CONN_HOME` | `~/.dsh/conn` | code, venv, key, token and `conn.json` |
| `CONN_DSN` | — | PostgreSQL connection string; without it built from `CONN_DB_*` |
| `CONN_DB_USER` | `postgres` | database user; for Supavisor the tenant, example `postgres.tenant` |
| `CONN_API_PORT` | `8010` | HTTP API and panel port |
| `CONN_MCP_PORT` | `8090` | MCP port |
| `CONN_STORE` | `postgres` | store; `file` is accepted but not implemented |
| `CONN_MCP_EXPOSE` | `default` | tool visibility: `default`, `safe`, `all`, `compat`, provider, `op:<provider>.<op>` |
| `CONN_RELAY_HOST` / `CONN_RELAY_USER` | — | relay for uploads the provider refuses from the server address |

The full list, `conn.json` and store requirements are in
[`docs/CONFIG.md`](docs/CONFIG.md).

## Dependencies

| Name | Why | Link | Version | License | Required |
|---|---|---|---|---|---|
| `ShelMX/dsh-mySupabase` | Postgres, `conn.*` schema, migrations | [repository](https://github.com/ShelMX/dsh-mySupabase) | — | MIT | for the `postgres` store |
| `psycopg2-binary` | PostgreSQL driver | [PyPI](https://pypi.org/project/psycopg2-binary/) | ≥ 2.9 | LGPL | with `CONN_STORE=postgres` |
| `cryptography` | AES-256-GCM for connection fields | [PyPI](https://pypi.org/project/cryptography/) | ≥ 41 | Apache-2.0 / BSD | required |
| `PyYAML` | reads the provider catalogue | [PyPI](https://pypi.org/project/PyYAML/) | ≥ 6.0 | MIT | required |
| DSH | panel host and MCP client | [repository](https://github.com/ShelMX/deepseek-harness) | ≥ 0.2.2-rc.5 | MIT | for the panel |

## Security

- Secrets are stored encrypted with AES-256-GCM
  (`enc:v1:<key>:<iv>:<tag>:<data>`); the key is `$CONN_HOME/master.key` (0600),
  outside the repository.
- The API and MCP listen on `127.0.0.1` only; external access is configured by the
  owner.
- MCP requires `x-conn-token` — the same token as `/invoke`, from
  `$CONN_HOME/api-token` (0600). It is one token per installation, not a per-client
  bearer; rotate it by replacing the file.
- An approval is a database row bound to the connection, operation and canonical
  parameters; it lives for one hour and is consumed atomically exactly once.
- The CLI prints field names and state, never secret values.
- The relay address and the database tenant are owner settings; without them the
  code refuses instead of contacting someone else's host.
- CI runs the secret scanner; a match fails the build.
- Report a vulnerability through [`SECURITY.md`](SECURITY.md), not a public issue.

## Development

```bash
python3 -m pytest tests -q                 # expected: all green
python3 scripts/scan_secrets.py .
python3 -m py_compile server/*.py scripts/*.py
node --test tests/*.test.mjs
bash -n scripts/*.sh scripts/launchd/*.sh
python3 scripts/check_docs_commands.py     # README/AGENTS commands against the CLI
```

Release gates are the "Repository formatting standard" §9 checklist (a workspace
document of the project) and [`AGENTS.md`](AGENTS.md).

## Releases

History is in [`CHANGELOG.md`](CHANGELOG.md), public releases in
[Releases](https://github.com/ShelMX/dsh-myConnects/releases). The version number
lives in the manifest, CHANGELOG and tag; it is not duplicated in this README.

## Limitations

- No webhook receiver for MAX/Telegram events: it needs public HTTPS.
- `CONN_STORE=file` is declared but not implemented; PostgreSQL is required.
- Verified on Ubuntu 22.04/24.04 and macOS 13+; not verified on Windows.
- There is no "approve on behalf of the agent" tool: a human approves an
  irreversible operation.
- MAX file uploads from the server address may require a configured relay.
- The panel needs a DSH host; it has no standalone web server.

## License

MIT (code) / [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) (docs).
Full text — [`LICENSE`](LICENSE).
