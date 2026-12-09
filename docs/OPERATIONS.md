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

## Approvals

An irreversible call returns `{"ok": false, "status": "approval_required",
"approval": "<id>"}`. The channel that asked shows the button; the decision is
recorded through the same token as `/invoke`:

```bash
printf 'header = "x-conn-token: %s"\n' "$(cat ~/.dsh/conn/api-token)" \
  | curl -sS -K - -X POST "127.0.0.1:8010/approvals/<id>" \
      -H 'Content-Type: application/json' \
      -d '{"decision": "approve", "via": "max"}'
# {"ok": true, "id": "<id>", "status": "approved", "decided_via": "max"}
```

`decision` is `approve` or `deny`; `via` names the voice (`max`, `cli`, `api` by
default). Repeating the same decision is idempotent (`ok:false`, `note:"уже
решено"`); an opposite decision does not overwrite the first one; an expired
pending approval answers `410` with `status:"expired"`. Deciding does not execute
the operation — the channel retries `/invoke` with the same `approval`, and only
`status='approved'` passes.

## MAX callback answers

`max.answer_callback` sends `callback_id` as a query parameter
(`POST /answers?callback_id=<id>`), and the body carries only `message`,
`notify` and `format`. The old code put the id into the JSON body, so MAX
answered `400 proto.payload: Missing required parameter: callback_id` on every
button press and the loading spinner never stopped. The `notification` toast
field is not in the current MAX documentation and is not sent; an empty or
non-string id is rejected before any HTTP call.

## MAX result codes

MAX may answer **HTTP 200 with `success:false`** and a `code`/`message` in the
body (`chat.denied`, `proto.payload`, limits). That is a failure, not a success:
every `max.*` operation returns `ok:false` with the MAX code and message, e.g.
`max 200: chat.denied — Invalid chatId: 0`. A 2xx response without a `success`
field stays a success — `get_updates`, `get_me` and the other read methods do not
send it. `get_updates` on `success:false` reports the error instead of
«0 событий».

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
