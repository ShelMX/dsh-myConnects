# Changelog

Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
versioning: [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- `conn.operations` and the manifest of operations per provider: `read`, `write`
  or `irreversible`, a JSON-schema of parameters, and the service limit published
  in the provider documentation with the date it was checked (26 operations across
  10 providers).
- `conn.calls` — one journal row per call (status, code, request id, origin, ms).
- `connctl.py ops [provider]` and `GET /operations?provider=` list what a
  connection is allowed to do.
- The panel shows the operations of the selected provider with their side and
  published limit.

### Added
- `conn.providers.docs_url`, `support_url`, `support_note`: every provider names
  its API documentation and the way to reach technical support; the panel shows
  both links in the catalog and in the connection card.

## [0.1.0] — 2026-12-07

### Added
- `server/connctl.py`: provider catalogue, connections, grants, encrypted fields,
  per-provider checks (Telegram, MAX, Gmail IMAP, Yandex Mail, Brevo SMTP, GitHub,
  Cloudflare, Google token exchange), journal.
- `server/conn_api.py`: `/health`, `/providers`, `/connections`, `/connections/{ref}`,
  `/check`, `/logs`, `/catalog` on `127.0.0.1:8010` with a service token.
- `panel/connectors-panel`: DSH plugin «Подключения» — catalog, list, editor,
  «Проверить», «Проверить все», journal, filters.
- `manifests/manifest.example.json` and the provider catalogue shipped with the
  panel.
- `docs/ARCHITECTURE.md` and `docs/OPERATIONS.md`.
