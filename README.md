# dsh-myConnects

Один реестр для всех внешних сервисов, с которыми говорит агент DSH: чьё это
подключение, что ему разрешено, как часто и что произошло. Секреты остаются
зашифрованными на сервере владельца; агент просит возможность, а не ключ.

[![ci](https://github.com/ShelMX/dsh-myConnects/actions/workflows/ci.yml/badge.svg)](https://github.com/ShelMX/dsh-myConnects/actions/workflows/ci.yml)
[![release](https://img.shields.io/github/v/release/ShelMX/dsh-myConnects)](https://github.com/ShelMX/dsh-myConnects/releases)
[![license](https://img.shields.io/badge/license-MIT%20%2F%20CC%20BY%204.0-blue)](LICENSE)

Русский · [English](README.en.md) · [中文](README.zh.md)

## Оглавление

- [Статус и платформы](#статус-и-платформы)
- [Возможности](#возможности)
- [Схема](#схема)
- [Установка](#установка)
- [Настройка](#настройка)
- [Зависимости](#зависимости)
- [Безопасность](#безопасность)
- [Разработка](#разработка)
- [Выпуски](#выпуски)
- [Ограничения](#ограничения)
- [Лицензия](#лицензия)

## Статус и платформы

| Параметр | Значение |
|---|---|
| Состояние | принят владельцем, развивается |
| ОС | Ubuntu 22.04 / 24.04, macOS 13+ |
| DSH | ≥ 0.2.2-rc.5, профили web и desktop |
| Рантайм | Python 3.12+, Node не обязателен |
| Данные | PostgreSQL 15+ через [ShelMX/dsh-mySupabase](https://github.com/ShelMX/dsh-mySupabase) |
| Порты | `127.0.0.1:8010` (API и панель), `127.0.0.1:8090` (MCP) |

## Возможности

- **Реестр** — каталог провайдеров (Telegram, MAX, Gmail, Яндекс, Brevo,
  Cloudflare, Google Workspace, GitHub) с полями, режимом доступа и состоянием.
- **Возможность вместо секрета** — `connctl.py push --dir <репозиторий>`
  выполняет `git push` за агента: токен подставляется в адрес remote на время
  одного вызова, затем remote восстанавливается. Агент ключа не видит, вызов
  попадает в журнал.
- **Операции, а не свободные вызовы** — у каждого провайдера объявлено, что
  агенту можно: `read`, `write` или `irreversible`, параметры, лимит сервиса и
  дата его проверки. Сейчас объявлено 69 операций у 17 провайдеров; 18 с
  исполнителем публикуются как инструменты агента (13 в профиле по умолчанию
  после скрытия продуктовых).
- **Один путь вызова** — `invoke(conn_ref, op_id, args)` разрешает подключение,
  проверяет аргументы по объявленной схеме, применяет лимит, спрашивает
  согласование для необратимой операции, исполняет, нормализует результат и
  пишет одну строку в журнал.
- **Одна форма ошибки** — `{"ok": false, "status": "...", "code": "...",
  "error"/"text": "..."}`; у MCP-инструментов ещё `isError: true`. Статусы:
  `invalid_params`, `approval_required`, `approval_invalid`, `not_found`,
  `error` (с `code`: `service`, `not_implemented`, `exception`), `unavailable`.
  Ошибка провайдера с HTTP 200 (например, `success:false` у MAX) остаётся
  ошибкой.
- **Согласования в канале запроса** — необратимый вызов возвращает
  `approval_required` и id заявки; канал, который спросил, показывает кнопку и
  записывает решение через `POST /approvals/<id>`. Решение — не исполнение:
  повторный `invoke` с `approval` идёт только если заявка подтверждена, не
  истекла, не израсходована и привязана к тому же подключению, операции и
  каноническим параметрам.
- **Инструменты агента (MCP)** — `127.0.0.1:8090/mcp` говорит JSON-RPC
  (`initialize`, `tools/list`, `tools/call`). Каждая операция с исполнителем
  публикуется как `conn_<provider>_<op>`, управление реестром — `connections_*`.
  Полный список и правила имён — [`docs/MCP-TOOLS.md`](docs/MCP-TOOLS.md).
- **`POST /invoke`** — та же операция по HTTP для канала, который не говорит MCP.
- **`POST /approvals/<id>`** — решение по HTTP: `decision` (`approve`/`deny`) и
  `via` (чей голос). Идемпотентно; просроченная заявка отвечает `410`.
- **Панель «Подключения»** — каталог, список, редактор, проверки, журнал и
  согласования в боковой панели DSH.
- **Документация и поддержка у каждого провайдера** — `docs_url` (контракт API
  для агента), `support_url` (куда человеку писать) и `support_note` (как
  спрашивать словами); панель показывает обе ссылки.

## Схема

Поток одного вызова (схема Mermaid, GitHub рендерит её как картинку):

```mermaid
flowchart LR
  A[Агент DSH] -->|MCP tool / POST /invoke| B[conn-api]
  B --> C[реестр: подключение, операция, лимит]
  C -->|необратимая| D[заявка на согласование]
  D -->|решение человека| E[исполнение]
  C -->|read / write| E
  E --> F[провайдер: MAX, Telegram, Gmail, GitHub]
  E --> G[(conn.calls: одна строка)]
```

Скриншот панели не приложен: кадр содержит список живых подключений владельца,
а выдуманный кадр хуже его отсутствия.

## Установка

```bash
git clone https://github.com/ShelMX/dsh-myConnects.git
cd dsh-myConnects
./scripts/install.sh            # venv, зависимости, unit/LaunchAgent, ссылка панели
./scripts/verify.sh             # health, провайдеры, одна живая проверка
dsh plugin --profile web add ./panel/connectors-panel   # desktop: --profile desktop
```

Перезапуск хоста DSH — через его гейт; обновление страницы недостаточно для
маршрутов хоста. Полный протокол — [`AGENTS.md`](AGENTS.md), параметры —
[`docs/CONFIG.md`](docs/CONFIG.md).

## Настройка

| Параметр | По умолчанию | Смысл |
|---|---|---|
| `CONN_HOME` | `~/.dsh/conn` | код, venv, ключ, токен и `conn.json` |
| `CONN_DSN` | — | строка PostgreSQL; без неё собирается из `CONN_DB_*` |
| `CONN_DB_USER` | `postgres` | пользователь БД; для Supavisor — тенант, пример `postgres.tenant` |
| `CONN_API_PORT` | `8010` | порт HTTP API и панели |
| `CONN_MCP_PORT` | `8090` | порт MCP |
| `CONN_STORE` | `postgres` | склад; `file` принимается, но не реализован |
| `CONN_MCP_EXPOSE` | `default` | видимость инструментов: `default`, `safe`, `all`, `compat`, провайдер, `op:<provider>.<op>` |
| `CONN_RELAY_HOST` / `CONN_RELAY_USER` | — | релей для загрузок, которым провайдер отказывает с адреса сервера |

Полный список, `conn.json` и требования к складу — [`docs/CONFIG.md`](docs/CONFIG.md).

## Зависимости

| Имя | Зачем | Ссылка | Версия | Лицензия | Обязательность |
|---|---|---|---|---|---|
| `ShelMX/dsh-mySupabase` | Postgres, схема `conn.*`, миграции | [репозиторий](https://github.com/ShelMX/dsh-mySupabase) | — | MIT | обязательна для склада `postgres` |
| `psycopg2-binary` | драйвер PostgreSQL | [PyPI](https://pypi.org/project/psycopg2-binary/) | ≥ 2.9 | LGPL | при `CONN_STORE=postgres` |
| `cryptography` | AES-256-GCM для полей подключений | [PyPI](https://pypi.org/project/cryptography/) | ≥ 41 | Apache-2.0 / BSD | обязательна |
| `PyYAML` | чтение каталога провайдеров | [PyPI](https://pypi.org/project/PyYAML/) | ≥ 6.0 | MIT | обязательна |
| DSH | хост панели и MCP-клиент | [репозиторий](https://github.com/ShelMX/deepseek-harness) | ≥ 0.2.2-rc.5 | MIT | для панели |

## Безопасность

- Секреты лежат в базе только шифртекстом AES-256-GCM (`enc:v1:<key>:<iv>:<tag>:<data>`);
  ключ — файл `$CONN_HOME/master.key` (0600) вне репозитория.
- API и MCP слушают только `127.0.0.1`; внешний доступ настраивает владелец.
- MCP требует `x-conn-token` — тот же токен, что у `/invoke`, из
  `$CONN_HOME/api-token` (0600). Это один токен на установку, не bearer на
  каждого клиента; ротация — замена файла.
- Согласование — строка в БД, привязанная к подключению, операции и каноническим
  параметрам; живёт час и расходуется атомарно один раз.
- CLI печатает имена полей и состояние, но не значения секретов.
- Адрес релея и тенант БД — настройка владельца; без неё код отказывает, а не
  ходит на чужой адрес.
- CI прогоняет сканер секретов; совпадение валит сборку.
- Об уязвимости — по [`SECURITY.md`](SECURITY.md), не публичным issue.

## Разработка

```bash
python3 -m pytest tests -q                 # ожидается: всё зелёное
python3 scripts/scan_secrets.py .
python3 -m py_compile server/*.py scripts/*.py
node --test tests/*.test.mjs
bash -n scripts/*.sh scripts/launchd/*.sh
python3 scripts/check_docs_commands.py     # команды в README/AGENTS против CLI
```

Гейты перед выпуском — чек-лист «Стандарт оформления репозиториев» §9 (документ
воркспейса проекта) и [`AGENTS.md`](AGENTS.md).

## Выпуски

История — [`CHANGELOG.md`](CHANGELOG.md), публичные выпуски —
[Releases](https://github.com/ShelMX/dsh-myConnects/releases). Номер версии
живёт в манифесте, CHANGELOG и теге; в README он не дублируется.

## Ограничения

- Webhook-приём событий MAX/Telegram не реализован: нужен публичный HTTPS.
- `CONN_STORE=file` объявлен, но не реализован; нужен PostgreSQL.
- Проверено на Ubuntu 22.04/24.04 и macOS 13+; на Windows не проверялось.
- Инструмента «подтвердить за агента» нет: необратимую операцию подтверждает человек.
- Загрузка файлов MAX с адреса сервера может требовать настроенного релея.
- Панель требует хост DSH; отдельного веб-сервера у неё нет.

## Лицензия

MIT (код) / [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) (документация).
Полный текст — [`LICENSE`](LICENSE).
