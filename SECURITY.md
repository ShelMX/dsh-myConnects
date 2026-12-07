# Security policy

## Reporting

Open a private security advisory on GitHub. Do not open a public issue.

## Secret handling

- Field values are encrypted with AES-256-GCM before they reach Postgres:
  `enc:v1:<key id>:<iv>:<tag>:<data>`; the master key lives in
  `~/.dsh/conn/master.key`, mode `0600`, never in git and never in the database.
- The registry CLI prints field names and state; plaintext requires `--reveal`,
  which the agent must not use and which is logged.
- The API requires `Bearer <CONN_API_TOKEN>` from `~/.dsh/conn/api.token`.
- Approval tokens: HMAC-SHA256 over `(connection, operation, args fingerprint,
  origin, exp)`, single use, 10 minutes.
- CI runs `scripts/scan_secrets.py`; a match fails the build.

## Exposure

- `conn-api` listens on `127.0.0.1:8010` only; MCP on `127.0.0.1:8011`.
- The panel reaches the API through the DSH host route, not directly from the
  browser.
- No inbound port is opened on the public interface by this repository.
