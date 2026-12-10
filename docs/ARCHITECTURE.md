# Architecture

Three layers, one call path.

```
manifest (data)  →  connection (owner + fields)  →  invoke(conn_ref, op_id, args)
```

## 1. Provider manifest

A provider is data, not code: `code`, `title`, `kind` (`channel`, `mail`, `api`,
`cloud`), `transport` (`direct`, `vps`), `fields[]` with `secret` and `required`
flags, and `operations[]`. An operation declares `id`, `side` (`read`, `write`,
`irreversible`), `params` schema and — when the service publishes limits —
`service_limit` with the moment it was checked.

The catalogue lives in `manifests/` and is seeded into `conn.providers`.

## 2. Connection

`conn.connections` holds `provider_code`, `owner_subject`, `access`
(`personal` | `common`), `transport`, `label`, verification state and the
encrypted fields (`conn.connection_fields`). `conn.grants` says which subject may
call or approve a common connection.

Ownership rules: a personal connection is callable only by its owner; a common
read operation is callable by any member; a common irreversible operation needs
approval from the owner or a member with `can_approve`; a guest sees only what was
granted.

## 3. Invoke

Order is fixed, because every step is a place where an audit trail or an
authorisation decision must exist:

1. resolve the reference to a connection;
2. check ownership and grants;
3. validate parameters against the operation manifest;
4. apply limits — the stricter of service quota and connector quota;
5. ask for approval when `side = irreversible`;
6. execute through the provider adapter;
7. normalise the result into `Result`;
8. write one row into `conn.journal`.

Failures return one object, never an exception with provider text:

```json
{
  "ok": false,
  "error": {
    "code": "auth",
    "kind": "credential",
    "retryable": false,
    "message_agent": "Google refresh token rejected: invalid_grant",
    "message_user": "Google отклонил токен — нужно выдать новый",
    "advice": "connctl.py secret google:main GOOGLE_REFRESH_TOKEN --stdin",
    "request_id": "req_01H..."
  }
}
```

Codes: `auth`, `forbidden`, `not_found`, `validation`, `rate_limited`, `budget`,
`upstream`, `network`, `approval_required`, `internal`.

## Approvals

`invoke` returns `{ "ok": false, "status": "approval_required", "approval": "<uuid>",
"expires": "<timestamp>", "op": "<op>", "side": "irreversible" }` and writes one
`conn.approvals` row (`pending`) plus one `conn.calls` row (`approval_required`).
The channel that issued the call shows the request; a human decides through
`POST /approvals/<id>` (`decision`, `via`) or `connctl.py approve <id>`. There is
no agent-facing “approve” tool: the agent must not approve for itself.

The approval is a database row, not a signed token. Execution checks one atomic
statement:

```
status = 'approved'
and consumed_at is null
and expires_at > now()
and connection_id / provider_code / op_id / params match the request
```

`params` is the canonical snapshot after defaults and integer coercion **without**
the JSON Schema keywords (`type`, `properties`, `required`). The winning call sets
`consumed_at = now()` before the executor runs; a second parallel call waits on the
row lock and then fails. A failed executor still consumes the approval. Mismatch,
expiry, denial and reuse return `status: "approval_invalid"` with a reason.
`origin` is audit metadata (`tool`, `mcp`, `max`, `cli`, `chat`, `telegram`), not
authorization.

## MCP

`127.0.0.1:8090/mcp`, JSON-RPC 2.0 over HTTP (`initialize`, `tools/list`,
`tools/call`). The catalogue is built at process start from `conn.operations`,
`conn.providers.capabilities` and `connctl.EXECUTORS`:

- one tool per **executable** operation, raw name `conn_<provider>_<op>` (only
  `[a-z0-9_]`); registry management is `connections_*`;
- `inputSchema` is the declared operation schema merged with the parameters the
  executor actually reads (`connctl.EXECUTOR_PARAMS`: `attachments`, `reply_to`,
  `notify`, `paths`, `message`, …), plus `connection` and, for irreversible
  operations, `approval`; `additionalProperties: false` turns an extra argument
  into `invalid_params` before the executor;
- visibility: `CONN_MCP_EXPOSE` (`default`/`safe`/`all`/provider/`op:...`) and
  `CONN_MCP_HIDE`; operations without an executor are never published;
- old raw names (`connections.list`, `max.edit_message`, …) are aliases for
  `tools/call` only; `tools/list` always returns the canonical names, including
  when an old profile still carries `CONN_MCP_LEGACY=list|all`;
- every request carries `x-conn-token` (the same token as `/invoke`, from
  `$CONN_HOME/api-token`); missing or wrong token is `401`. `GET /health` is an
  unauthenticated liveness probe and returns only the visible tool count;
- `x-conn-origin` sets the journal `origin`; the value is validated by a whitelist
  and falls back to `mcp` with a `bad_origin` log line.

Restarting the connector closes the MCP transport; the DSH client reconnects and
re-reads `tools/list`, so a new operation appears without reinstalling the DSH
plugin. `notifications/tools/list_changed` is not implemented in 0.12.0: the
server is a plain POST handler without SSE, and a restart is the documented
refresh path. Tool list, schemas and the naming contract are in
`docs/MCP-TOOLS.md`; the agent calls these tools instead of `connctl.py` in bash.

The connector does **not** implement `conn_approve`, `conn_job_status` or
`conn_cancel`. Approval stays a human decision; the four `max_*` tools of the MAX
plugin are context adapters and remain outside this catalogue.

## What is deliberately absent

- No direct database access for agents: only `conn_api`.
- No provider SDKs: the adapters use plain HTTP and standard protocols, so a
  manifest change does not need a code change.
- No secrets in the panel: the client sends values once and never reads them back.
