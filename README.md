# dsh-myConnects

One registry for every external service a DSH agent talks to: who owns the
connection, what it may do, how often, and what happened. Secrets stay encrypted
on the owner's server; the agent asks for a capability, never for a key.

`ShelMX/dsh-myConnects` · MIT (code) / CC BY 4.0 (documentation)

## What it does

- **Registry** — a catalogue of providers (Telegram, MAX, Gmail, Yandex, Brevo,
  Cloudflare, Google Workspace, GitHub) with their fields, access mode and health.
- **Capability instead of a secret** — `connctl.py push --dir <repo>` performs a
  `git push` for an agent: the token is injected into the remote URL for the
  duration of one call and the remote is restored afterwards, so the agent never
  sees it. The call is journaled in `conn.calls` (`op_id=push`, `side=write`).
- **Operations, not free-form calls** — every provider declares what an agent may
  do: `read`, `write` or `irreversible`, the parameters, and the service limit with
  the date it was checked. 26 operations across 10 providers today; the card in the
  panel lists them with their side and limit.
- **Single invoke path** — `invoke(conn_ref, op_id, args)` resolves the
  connection, checks ownership, validates the operation against the provider
  manifest, applies both limits (service quota and connector quota), asks for
  approval when the operation is irreversible, executes, normalises the result and
  writes one journal row.
- **One error object** — `code`, `kind`, `retryable`, `message_agent`,
  `message_user`, `advice`, `request_id`; the agent reads a stable code instead of
  parsing provider text. A provider error delivered with HTTP 200 (MAX
  `success:false`) is still an error: the call returns `ok:false` with the
  provider code and message.
- **Approvals in the request channel** — an irreversible call returns
  `{"ok": false, "status": "approval_required", "approval": "<id>"}`; the channel
  that asked (DSH chat, MAX, Telegram, mail) shows the button and records the
  decision with `POST /approvals/<id>` (`decision`, `via`). The decision is not
  the execution: a repeated `invoke` with `approval` runs only after
  `status='approved'`.
- **Panel** — «Подключения» in the DSH sidebar: catalog, list, editor, checks,
  journal, approvals.
- **Documentation and support per provider** — every provider row carries
  `docs_url` (the API contract an agent reads), `support_url` (where a human asks
  for help) and `support_note` (how to ask, in words). The panel shows both links
  in the catalog and above the fields of a connection, so nobody has to guess
  which page describes a token or where to complain when it stops working.
- **MCP endpoint** — `127.0.0.1:8090/mcp`, потоковый JSON-RPC (`initialize`, `tools/list`,
  `tools/call`); инструменты — операции MAX (`max.send_message`, `max.edit_message`,
  `max.send_media`, `max.delete_message`, `max.get_updates`). Что скрыть от клиента,
  задаётся `CONN_MCP_HIDE`; по умолчанию скрыты отправка, вложения и апдейты.
- **`POST /invoke`** — та же операция по HTTP для канала, которому MCP не нужен.
- **`POST /approvals/<id>`** — решение согласования по HTTP: `decision`
  (`approve`/`deny`) и `via` (чей голос). Идемпотентно, просроченное — `410`.

## Requirements

- Linux (systemd --user) or macOS 13+ (LaunchAgent); Postgres lives in
  [ShelMX/dsh-mySupabase](https://github.com/ShelMX/dsh-mySupabase).
- Python 3.12 with `cryptography` and `psycopg2-binary`.
- DSH 0.2.2-rc.5 or newer for the panel.
- Two localhost ports: `8010` (HTTP API and panel) and `8090` (MCP).

## Quick start

```bash
git clone https://github.com/ShelMX/dsh-myConnects.git
cd dsh-myConnects
./scripts/install.sh            # venv, deps, unit/LaunchAgent, panel link
./scripts/verify.sh             # health, providers, one real check
```

## Install steps for an agent

1. **Check correspondence** — `curl -s -H "x-conn-token: $(cat ~/.dsh/conn/api-token)" 127.0.0.1:8010/health`;
   if it answers, the service is installed and a second copy must not be started.
2. **Prepare the store and key** — `connctl.py init` creates `CONN_HOME` (0700),
   `master.key` (0600) and `api-token` (0600), then checks the store with `select 1`
   and prints `store: pg ok`. `connctl.py migrate` applies `server/schema/conn.sql`
   idempotently; while that file is not in the repository the command refuses with
   a clear message instead of a traceback. The provider catalogue is filled by the
   schema step, not by `init`.
3. **Install the plugin** — `dsh plugin --profile <name> add ./panel/connectors-panel`
   then restart the web server; the sidebar gains «Подключения».
4. **Dependencies (optional)** — `cryptography` and `psycopg2-binary` are installed
   by `scripts/install.sh` into `$CONN_HOME/venv` (`~/.dsh/conn/venv` by
   default). `psycopg2-binary` is installed only for `CONN_STORE=postgres`.
5. **Configure** — check `~/.dsh/conn/conn.json` (ports, store) or set
   `CONN_API_PORT`/`CONN_STORE`; then verify with `./scripts/verify.sh`.

## Capabilities and limits

| Provider | What an agent can do | Cost |
|---|---|---|
| Telegram | send message, send document, get updates | free |
| MAX | send message, get `/me` | free |
| Gmail | read inbox, search, send (SMTP) | free (IMAP/SMTP) |
| Yandex Mail | read, search, send | free |
| Brevo | send transactional mail | free tier, then per 1000 |
| Yandex Direct / Wordstat | campaign stats, keyword volume | free |
| Cloudflare | DNS records, zone settings | free |
| GitHub | create repo, push, release | free |
| Google Workspace | Gmail, Drive, Calendar, Docs, Tasks | free quotas |

Every operation carries its own quota and a `cost` note; both are enforced.

## Security

- Secrets are AES-256-GCM at rest (`enc:v1:key:iv:tag:data`), key in a 0600 file
  outside the repository.
- The API binds to `127.0.0.1`; the panel speaks through the DSH host route.
- The MCP endpoint is never exposed publicly; each client has its own bearer.
- Approval tokens are signed, single-use, bound to the call fingerprint and the
  requesting channel, valid 10 minutes.
- CI refuses commits with secret literals.

## Layout

```
server/     connctl.py (registry CLI), conn_api.py (HTTP API), systemd unit
panel/      DSH plugin «Подключения»
manifests/  provider catalogue as data
docs/       architecture, operations, error codes
AGENTS.md   five-step install and upgrade protocol
```

## Releases

See [CHANGELOG.md](CHANGELOG.md). Tags `vMAJOR.MINOR.PATCH`; release notes name
the manifests and migrations they depend on.

## Related repositories

- [ShelMX/dsh-mySupabase](https://github.com/ShelMX/dsh-mySupabase) — the
  self-hosted Postgres stack, migrations `conn.*`/`ui.*` and the install scripts
  this service needs. Install it first.
- [ShelMX/dsh-myTimes](https://github.com/ShelMX/dsh-myTimes) — the daily digest
  plugin that consumes the Brevo and Gmail connections from this registry.

## Если проверка падает `curl: (60)`

MAX, VK и Яндекс подписаны корнем **Russian Trusted Root CA** (Минцифры), которого нет в
хранилище macOS. `install.sh` собирает свой бандл (`~/.dsh/conn/ca-bundle.pem`) и прописывает
его в `conn.json` → `caBundle`; подробности, проверки и порядок действий для сервера —
[docs/CA-RUSSIAN-ROOT.md](docs/CA-RUSSIAN-ROOT.md).

