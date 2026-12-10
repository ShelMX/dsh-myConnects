# CONFIG — параметры коннектора

**Статус:** действует
**Назначение:** все настройки службы, порты, пути и требования к складу в одном месте
**Обновлён:** 2026-12-10

Одна раскладка на обеих ОС: код, venv, ключ, токен и склад живут в `~/.dsh/conn`
(переопределяется `CONN_HOME`). Менеджер служб различается: macOS — LaunchAgent в
GUI-сессии, Linux — `systemd --user`.

## 1. Пути

| Что | macOS (Darwin) | Linux |
|---|---|---|
| Код и venv | `~/.dsh/conn/app-v<версия>/`, симлинк `~/.dsh/conn/app`, venv `~/.dsh/conn/venv` | то же |
| Ключ и токен | `~/.dsh/conn/master.key`, `~/.dsh/conn/api-token` (0600) | то же |
| Конфиг портов/склада | `~/.dsh/conn/conn.json` (0600, создаётся один раз) | то же |
| Логи службы | `~/Library/Logs/dsh-conn/{api,mcp}.log` | `~/.dsh/conn/logs/{api,mcp}.log` |
| Автозапуск | `~/Library/LaunchAgents/ru.local.dsh-conn-{api,mcp}.plist` | `~/.config/systemd/user/dsh-conn{,-mcp}.service` |
| Временный склад | `~/.dsh/conn/local.db` (только после C4) | то же |

`~/.dsh/conn` — дом этого проекта. Старый ключ из `~/.dsh/.credentials.yaml`
(`refs.CONNECTORS_MASTER_KEY`) читается только как совместимость при первом
`connctl.py init`.

## 2. Порты

| Порт | Кто | Доступ |
|---|---|---|
| 8010 | `conn-api` (HTTP + панель) | только `127.0.0.1` |
| 8090 | `conn-mcp` (JSON-RPC) | только `127.0.0.1` |
| 5433 | Postgres через Supavisor (стек Supabase) | `127.0.0.1` |
| 5432 | обычный Postgres, если Supavisor не используется | `127.0.0.1` |

Порты API и MCP задаются `CONN_API_PORT` / `CONN_MCP_PORT` и сохраняются в
`conn.json` при первой установке. Занимать их чужим процессом нельзя:
установщик проверяет порт и отказывает **до** копирования кода. Обёртка
LaunchAgent выходит с кодом 0, если `/health` уже отвечает (иначе
`KeepAlive.SuccessfulExit=false` устроил бы цикл рестартов каждые 10 с).

## 3. Переменные

Значение разрешается так: переменная окружения → `conn.json` → умолчание.

| Переменная | Где читается | По умолчанию | Назначение |
|---|---|---|---|
| `CONN_HOME` | `server/config.py` | `~/.dsh/conn` | корень: код, venv, ключ, токен, `conn.json` |
| `CONN_STORE` | `server/config.py` | `postgres` | `postgres`; `file` принимается, но не реализован до C4 |
| `CONN_DSN` | `server/connctl.py` | — | строка Postgres, только для `CONN_STORE=postgres` |
| `CONN_DB_HOST` | `server/connctl.py` | `127.0.0.1` | хост Postgres, когда DSN собирается из пароля |
| `CONN_DB_PORT` | `server/connctl.py` | `5432`; `5433` при тенанте | порт Postgres/Supavisor |
| `CONN_DB_USER` | `server/connctl.py` | `postgres` | пользователь; для Supavisor — тенант, пример `postgres.tenant` |
| `CONN_DB_PASSWORD` | `server/connctl.py` | — | пароль Postgres, если DSN собирается из частей |
| `CONN_SUPABASE_ENV` | `server/config.py` | — | путь к `.env` стека Supabase; из `POSTGRES_PASSWORD` собирается DSN |
| `CONN_MASTER_KEY` | `server/connctl.py` | — | base64 32-байтного ключа AES-256-GCM (переменная, не файл) |
| `CONN_MASTER_KEY_FILE` | `server/config.py` | `~/.dsh/conn/master.key` | файл ключа; создаётся 0600, если нет |
| `CONN_CA_BUNDLE` | `server/config.py` | `<app>/server/ca-bundle.pem` | CA для исходящих проверок (корень Минцифры) |
| `CONN_SOCKS` | `server/config.py` | `127.0.0.1:1080` | SOCKS5 для транспорта «релей» |
| `CONN_RELAY_HOST` | `server/config.py` | — | адрес релея для загрузок, которым провайдер отказывает с адреса сервера |
| `CONN_RELAY_USER` | `server/config.py` | — | пользователь релея |
| `CONN_RELAY_PORT` | `server/config.py` | `22` | порт SSH релея |
| `CONN_RELAY_KEY` | `server/config.py` | — | путь к ключу SSH релея |
| `CONN_RELAY_SCRIPT` | `server/config.py` | `~/max_upload.py` | скрипт релея, принимающий JSON-заголовок и тело загрузки |
| `CONN_SCHEMA_FILE` | `server/config.py` | `server/schema/conn.sql` | схема, которую применяет `migrate`; нужна тестам и упаковке |
| `CONN_API_PORT` | `server/config.py` | `8010` | порт API |
| `CONN_MCP_PORT` | `server/config.py` | `8090` | порт MCP |
| `CONN_MCP_HIDE` | `server/mcp_server.py` | `max.send_message,max.send_media,max.get_updates` | инструменты, скрытые из MCP; резолвится по старому/новому/`provider.op`/`provider:op` |
| `CONN_MCP_EXPOSE` | `server/mcp_server.py` | `default` | профиль видимости: `default`, `safe`, `all`, `compat`, код провайдера, `op:<provider>.<op>`; allowlist через запятую |
| `CONN_MCP_LEGACY` | `server/mcp_server.py` | `aliases` | старые имена — только alias для `tools/call`; `list`/`all` принимаются ради старых профилей, но `tools/list` не дублирует |
| `CONN_API_TOKEN` | DSH `mcp-manager` | — | шаблон `${credential:CONN_API_TOKEN}` для `x-conn-token`; значение — из `$CONN_HOME/api-token` |
| `CONN_ACTOR` | `server/connctl.py` | `owner` | автор записи в аудите |
| `HOME` | `server/config.py` | — | база для `~/.dsh` |
| `PATH` | plist/юнит | — | launchd не наследует PATH оболочки; в шаблоне задан явно |

`conn.json` (если существует) задаёт `apiPort`, `mcpPort`, `store`,
`masterKeyFile`, `caBundle`, `socks` и объект `relay` (`host`, `user`, `port`,
`key`, `script`). Переменные окружения сильнее файла.

Поиск DSN, когда `CONN_DSN` не задан: `CONN_DB_PASSWORD` → `CONN_SUPABASE_ENV` →
старый дом `.env` стека Supabase (`$HOME/supabase-docker/supabase/docker/.env`).
Если найден старый дом, `connctl` пишет в stderr `использую легаси-путь: …` и
продолжает: обновление не теряет склад.

## 4. Что требует Postgres, а что нет

**Требует Postgres** (без него — ошибка `нет CONN_DSN` / `psycopg2`):

- `connctl.py init` — проверяет склад через `select 1`; без DSN отказывает,
  но ключ и токен успевает создать.
- `connctl.py migrate` — применяет `server/schema/conn.sql`, затем
  идемпотентные миграции `server/sql/*.sql` (origin `mcp`/`tool`, approval
  `consumed_at`); повторный запуск безопасен.
- `connctl.py providers/add/secret/show/check/audit` и HTTP-маршруты
  `/providers`, `/connections`, `/checks`.

**Не требует Postgres для запуска:**

- `conn-api` и `conn-mcp` **запускаются**, но это не значит «работают»:
- `GET /health` у API проверяет склад (`select 1`) и без живой базы отдаёт
  **503** с телом `{"ok": false, "store": "down"}`; 200 означает, что склад
  действительно ответил. `conn-mcp` на `/health` проверяет только процесс;
- панель (ESM-модуль) загружается и рисует пилюлю — данные из склада не придут.

`CONN_STORE=file` и `~/.dsh/conn/local.db` — **не работают** до шага C4:
установщик отказывает одной строкой, `connctl.py init` — сообщением
«склад file ещё не реализован (шаг C4)». Работа без склада не обещается.

## 5. Зависимости

- Python 3.12+; `install.sh` создаёт `$PREFIX/venv` с `cryptography` и `PyYAML`.
- `psycopg2-binary` — только для `CONN_STORE=postgres`; без Postgres сервис
  запускается, но `/health` отдаёт 503 (см. §4).
- Docker и Postgres — только для склада `postgres`.
- Node — **не обязателен** для работы панели (plain ESM). `verify.sh` проверяет
  синтаксис `client.js` только если `node` найден; CI использует `node --test`.

## 6. Секреты

- Токен API — файл `~/.dsh/conn/api-token`, не значение в plist/юните.
- Ключ AES — `master.key` (0600) или `CONN_MASTER_KEY`; в plist/юните его нет.
- DSN — `CONN_DSN`, `CONN_DB_PASSWORD` или `CONN_SUPABASE_ENV`; в шаблоны не попадает.
- `8010`/`8090` слушают только `localhost`; доступ снаружи — SSH-туннель,
  который настраивает владелец.
- Логи службы не должны содержать токен: обёртка его не печатает.

## 7. Проверки

```bash
python3 scripts/scan_secrets.py .
python3 -m py_compile server/*.py
bash -n scripts/*.sh scripts/launchd/*.sh
plutil -lint server/launchd/*.plist.in     # только macOS
python3 -m pytest tests -q
```

`plutil -lint` проверяет шаблоны до подстановки: плейсхолдеры `@…@` — обычные
строки, XML остаётся валидным.
