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

`invoke` returns `{ ok: false, error: { code: "approval_required",
approval: { token, origin, expires_at } } }`. The channel adapter that issued the
call shows the confirmation; `conn_approve(token)` resumes the same call. The
token is bound to the fingerprint of `(connection, operation, args, origin)` and
cannot be replayed elsewhere.

## MCP

`127.0.0.1:8011`, one bearer per client, allowlist of tools per client, every call
journaled. Tools: `conn_list`, `conn_describe`, `conn_call`, `conn_approve`,
`conn_job_status`, `conn_cancel`.

## What is deliberately absent

- No direct database access for agents: only `conn_api`.
- No provider SDKs: the adapters use plain HTTP and standard protocols, so a
  manifest change does not need a code change.
- No secrets in the panel: the client sends values once and never reads them back.
