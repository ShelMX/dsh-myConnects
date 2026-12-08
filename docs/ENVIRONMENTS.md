# ENVIRONMENTS — коннектор на macOS и Linux

Одна раскладка на обеих ОС: код, venv, ключ, токен и склад живут в
`~/.dsh/conn` (переопределяется `CONN_HOME`). Менеджер служб различается:
macOS — LaunchAgent в GUI-сессии, Linux — `systemd --user`.

Этот документ — про **фазу A** (порт на macOS). Он не обещает работающий
коннектор без Postgres: склад `file` появится только на шаге C4, а схема БД —
на шаге C2/C3.

## 1. Пути

| Что | macOS (Darwin) | Linux |
|---|---|---|
| Код и venv | `~/.dsh/conn/app-v<версия>/`, симлинк `~/.dsh/conn/app`, venv `~/.dsh/conn/venv` | то же |
| Ключ и токен | `~/.dsh/conn/master.key`, `~/.dsh/conn/api-token` (0600) | то же |
| Конфиг портов/склада | `~/.dsh/conn/conn.json` (0600, создаётся один раз) | то же |
| Логи службы | `~/Library/Logs/dsh-conn/{api,mcp}.log` | `~/.dsh/conn/logs/{api,mcp}.log` |
| Автозапуск | `~/Library/LaunchAgents/ru.local.dsh-conn-{api,mcp}.plist` | `~/.config/systemd/user/dsh-conn.service` |
| Временный склад | `~/.dsh/conn/local.db` (только после C4) | то же |

`~/.dsh/conn` — новый дом для этого проекта; старые ключи из
`~/.dsh/.credentials.yaml` (`refs.CONNECTORS_MASTER_KEY`) читаются только как
совместимость при первом `connctl.py init`.

## 2. Порты

| Порт | Кто | Доступ |
|---|---|---|
| 8010 | `conn-api` (HTTP + панель) | только `127.0.0.1`; наружу — туннель |
| 8090 | `conn-mcp` (JSON-RPC) | только `127.0.0.1`; наружу — туннель |
| 5433 | Postgres через Supavisor (Supabase-стек) | `127.0.0.1` |
| 5432 | обычный Postgres, если Supavisor не используется | `127.0.0.1` |

Порты API и MCP задаются `CONN_API_PORT` / `CONN_MCP_PORT` и сохраняются в
`conn.json` при первой установке. Занимать их чужим процессом нельзя:
установщик проверяет порт и отказывает **до** копирования кода, а обёртка
LaunchAgent выходит с кодом 0, если `/health` уже отвечает (иначе
`KeepAlive.SuccessfulExit=false` устроил бы цикл рестартов каждые 10 с).

## 2.1. Зависимости

- Python 3.12+; `install.sh` создаёт `$PREFIX/venv` с `cryptography` и `PyYAML`.
- `psycopg2-binary` — только для `CONN_STORE=postgres`; без Postgres сервис
  запускается, но `/health` отдаёт 503 (см. §5).
- Docker и Postgres — только для склада `postgres` (Supabase-стек).
- Node — **не обязателен** для работы панели (plain ESM). `verify.sh` проверяет
  синтаксис `client.js` только если `node` найден; CI (A7) использует `node --test`.

## 3. Запуск

### macOS (LaunchAgent, GUI-сессия)

```bash
bash scripts/install.sh --dry-run              # план, ничего не меняет
bash scripts/install.sh --prefix ~/.dsh/conn   # реальная установка, нужен CONN_DSN
launchctl print gui/$(id -u)/ru.local.dsh-conn-api
launchctl print gui/$(id -u)/ru.local.dsh-conn-mcp
curl -s -H "x-conn-token: $(cat ~/.dsh/conn/api-token)" http://127.0.0.1:8010/health
```

Агенты поднимаются при входе пользователя в GUI. После перезагрузки без
логина в графическую сессию их нет — это ограничение LaunchAgent, а не
ошибка службы. `launchctl bootstrap/bootout` — только из `install.sh` и
`uninstall.sh`, вручную их не дёргать.

### Linux (systemd --user)

```bash
bash scripts/install.sh --prefix ~/.dsh/conn
systemctl --user status dsh-conn.service
systemctl --user restart dsh-conn.service
journalctl --user -u dsh-conn.service -n 50
```

На Linux установщик ставит только API-юнит. MCP-сервер запускается вручную
(`~/.dsh/conn/venv/bin/python ~/.dsh/conn/app/server/mcp_server.py`) — юнит для
него не входит в фазу A.

### Вручную, без менеджера служб

```bash
CONN_HOME=~/.dsh/conn ~/.dsh/conn/venv/bin/python ~/.dsh/conn/app/server/conn_api.py
CONN_HOME=~/.dsh/conn ~/.dsh/conn/venv/bin/python ~/.dsh/conn/app/server/mcp_server.py
```

## 4. Переменные

| Переменная | Где читается | По умолчанию | Назначение |
|---|---|---|---|
| `CONN_HOME` | `server/config.py` | `~/.dsh/conn` | корень: код, venv, ключ, токен, `conn.json` |
| `CONN_STORE` | `server/config.py` | `postgres` | `postgres`; `file` принимается, но не реализован до C4 |
| `CONN_DSN` | `server/config.py`, `connctl.py` | — | строка Postgres, только для `CONN_STORE=postgres` |
| `CONN_SUPABASE_ENV` | `server/config.py`, `connctl.py` | — | путь к `.env` Supabase-стека; из `POSTGRES_PASSWORD` собирается DSN на 5433 |
| `CONN_API_PORT` | `server/config.py` | `8010` | порт API |
| `CONN_MCP_PORT` | `server/config.py` | `8090` | порт MCP |
| `CONN_MCP_HIDE` | `server/mcp_server.py` | `max.send_message,max.send_media,max.get_updates` | инструменты, скрытые из MCP |
| `CONN_MASTER_KEY` | `server/connctl.py` | — | base64 32-байтного ключа AES-256-GCM (переменная, не файл) |
| `CONN_MASTER_KEY_FILE` | `server/config.py` | `~/.dsh/conn/master.key` | файл ключа; создаётся 0600, если нет |
| `CONN_CA_BUNDLE` | `server/config.py` | `<app>/server/ca-bundle.pem` | CA для исходящих проверок (Минцифры) |
| `CONN_SOCKS` | `server/config.py` | `127.0.0.1:1080` | SOCKS5 для проверок провайдеров |
| `CONN_ACTOR` | `server/connctl.py` | `owner` | автор записи в аудите |
| `CONN_SCHEMA_FILE` | нет | путь к `conn.sql`, который применяет `migrate` (по умолчанию `server/schema/conn.sql`) | тесты и упаковка |
| `HOME` | `server/config.py` | — | база для `~/.dsh` |
| `PATH` | plist/юнит | — | launchd не наследует PATH оболочки; в шаблоне задан явно |

`conn.json` (если существует) задаёт `apiPort`, `mcpPort`, `store`,
`masterKeyFile`, `caBundle`. Переменные окружения сильнее файла.

## 5. Что требует Postgres, а что нет

**Требует Postgres** (без него — ошибка `нет CONN_DSN` / `psycopg2`):

- `connctl.py init` — проверяет склад через `select 1`; без DSN отказывает,
  но ключ и токен успевает создать.
- `connctl.py migrate` — применяет `server/schema/conn.sql` (файла в репозитории
  ещё нет: это шаг C2/C3).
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
«склад file ещё не реализован (шаг C4)». Не обещайте пользователю работу без
склада.

## 5.1. Миграция станции (старый юнит из `main`)

До A2 сервис сам читал `$HOME/supabase-docker/supabase/docker/.env`.
Новый код сохраняет этот путь как легаси: если `CONN_DSN` и
`CONN_SUPABASE_ENV` не заданы, `connctl.dsn()` читает
`$HOME/supabase-docker/supabase/docker/.env` и пишет в stderr
`использую легаси-путь: …`.

Порядок обновления без ручной правки юнита:

1. `git pull --ff-only` — старый юнит продолжает работать: DSN находится через
   легаси-путь, `/health` снова проверяет склад (200 или 503, а не пустой ответ).
2. `./scripts/install.sh --prefix ~/.dsh/conn` — установщик находит легаси-файл,
   пишет `~/.dsh/conn/conn.env` (0600) с `CONN_SUPABASE_ENV=<путь>` и рендерит
   юнит/plist с `EnvironmentFile`/`CONN_ENV_FILE`. Юнит не перезаписывается,
   пока рендер и `/health` не проверены; при сбое возвращается прежний файл.
3. Если DSN задан вручную, экспортируйте `CONN_DSN` один раз при установке —
   он попадёт только в `conn.env` (0600), не в plist/юнит.

`conn.env` — единственный дом DSN для службы. Секретов в plist/юните нет.

## 6. Секреты

- Токен API — файл `~/.dsh/conn/api-token`, не значение в plist/юните.
- Ключ AES — `master.key` (0600) или `CONN_MASTER_KEY`; в plist/юните его нет.
- DSN — `CONN_DSN` в окружении или `CONN_SUPABASE_ENV`; в шаблоны не попадает.
- `8010`/`8090` слушают только localhost; доступ снаружи — SSH-туннель.
- Логи LaunchAgent не должны содержать токен: обёртка не печатает его.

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
