# MCP-инструменты коннектора

**Статус:** действует с 0.12.0 (R9T5)
**Обновлён:** 2026-12-09
**Связано:** `README.md`, `docs/ARCHITECTURE.md`, `docs/OPERATIONS.md`, `server/mcp_server.py`, `server/connctl.py`

Источник истины — реестр `conn.operations` и `connctl.EXECUTORS`, а не этот файл:
таблица ниже — снимок живого реестра на 2026-12-09. Полный список всегда отдаёт
`tools/list`.

## 1. Правило одного шва

Агент вызывает **операцию коннектора инструментом**, а не `connctl.py` в bash.
Инструмент не получает секрет: коннектор сам читает ключ, исполняет операцию и
пишет `conn.calls`. `connctl.py` остаётся для установки, миграции и
подтверждения человеком.

Опубликованы только операции, у которых есть исполнитель в
`connctl.EXECUTORS`. Объявленная операция без исполнителя не публикуется:
инструмент, который всегда падает, хуже отсутствующего.

## 2. Именование

```
conn_<provider_prefix>_<op_slug>

provider_prefix = capabilities.mcp.prefix, если задан, иначе код провайдера
op_slug         = op_id в нижнем регистре; всё вне [a-z0-9] → "_";
                  повторные "_" сжаты; крайние "_" срезаны
```

Примеры: `conn_max_bots_send_message`, `conn_github_list_repos`,
`conn_google_drive_files_create`, `conn_telegram_bots_send_message`.

Правила:

- только `[a-z0-9_]` — DSH не заменяет символы и не добавляет хеш;
- сырое имя не длиннее 40 символов (`mcp__connectors__` + имя < 64); слишком
  длинная операция не публикуется, пока не задан короткий
  `capabilities.mcp.prefix`;
- коллизия имён (например `files.create` и `files_create`) — дефект реестра:
  **обе** операции не публикуются, в лог сервера идёт `tool_name_collision`;
- управление реестром — `connections_list`, `connections_get`,
  `connections_save`, `connections_check`, `connections_delete` (без `conn_`);
- старые имена (`connections.list`, `max.edit_message`, …) остаются **только
  alias** для `tools/call`; `tools/list` всегда отдаёт канон. Флаг
  `CONN_MCP_LEGACY=list|all` принимается ради старых профилей, но список больше
  не дублирует: DSH превратил бы `max.send_message` в `max_send_message_<12hex>`,
  и такой инструмент в контексте только мешает.

## 3. Инструменты по умолчанию (18)

Пять management-инструментов и 13 операций; необратимые отмечены.

| Инструмент | Провайдер | Сторона | Обязательные |
|---|---|---|---|
| `conn_github_create_repo` | github | write | `name` |
| `conn_github_list_repos` | github | read | — |
| `conn_github_push` | github | write | `repo` |
| `conn_max_bots_answer_callback` | max-bots | write | `callback_id` |
| `conn_max_bots_delete_message` | max-bots | irreversible | `message_id` |
| `conn_max_bots_edit_message` | max-bots | write | `message_id`, `text` |
| `conn_max_bots_get_chat` | max-bots | read | `chat_id` |
| `conn_max_bots_get_chat_members` | max-bots | read | `chat_id` |
| `conn_max_bots_get_me` | max-bots | read | — |
| `conn_max_bots_get_messages` | max-bots | read | — |
| `conn_max_bots_send_action` | max-bots | write | `chat_id` |
| `conn_max_bots_set_commands` | max-bots | write | `commands` |
| `conn_telegram_bots_send_message` | telegram-bots | write | `chat_id`, `text` |
| `connections_list` | реестр | — | — |
| `connections_get` | реестр | — | `connection` |
| `connections_save` | реестр | — | `connection` |
| `connections_check` | реестр | — | `connection` |
| `connections_delete` | реестр | — | `connection` |

`conn_max_bots_send_message`, `conn_max_bots_send_media` и
`conn_max_bots_get_updates` есть в реестре, но скрыты по умолчанию: доставкой в
MAX занимается бот, а не агент. Это правило продукта, а не забытая настройка.

## 4. Схема аргументов

Схема — копия `conn.operations.params` (JSON Schema операции) плюс:

- `connection` — `id`, `provider:label`, метка или код провайдера, если
  подключение одно; необязателен. Если не передан, сервер подставляет код
  провайдера и требует ровно одно подключение; ноль — `not_found`, несколько —
  `invalid_params` со списком;
- `approval` — только у `irreversible`; id строки `conn.approvals`.

Правила:

- схема — **объединение** `conn.operations.params` и фактических параметров
  исполнителя (`connctl.EXECUTOR_PARAMS`): `run_max_*` принимают больше, чем
  объявлено в реестре (`attachments` у `edit_message`, `reply_to`/`notify` у
  `send_message`, `paths` у `send_media`, `message` у `answer_callback` и т.д.).
  Если исполнитель принимает параметр, он обязан быть в схеме;
- `required` копируется из реестра; где исполнитель принимает один из
  нескольких вариантов, требование снимается (`send_media` — `paths` или `path`,
  `send_email` — `html` или `text`); `connection`/`approval` в `required` не
  входят;
- `additionalProperties: false` на верхнем уровне: лишний параметр —
  `invalid_params` с полным `allowed`, исполнитель не вызывается;
- вложенные `object`/`array` передаются объектом/массивом; JSON-строка с
  объектом/массивом тоже принимается и разбирается (обратная совместимость с
  клиентами, которые сериализовали значение), а строка неверного типа — ошибка;
  `attachments` у MAX — массив или JSON-строка, `notify` — boolean,
  `reply_to` — string; `integer` принимает `"5"`, `boolean` строку `"true"` не
  принимает;
- `maximum` из реестра проверяется на сервере — ошибка одинакова для любого
  MCP-клиента;
- пустая схема `{}` нормализуется в
  `{"type":"object","properties":{}}`; битая схема не публикуется
  (`bad_operation_schema`), остальные инструменты работают.

## 5. Что возвращается

```json
{
  "ok": true,
  "provider": "max-bots",
  "op": "get_me",
  "side": "read",
  "ms": 123,
  "text": "человекочитаемый результат",
  "data": {"...": "сырой ответ для read"},
  "truncated": false
}
```

MCP-результат: `content[0].text` (JSON конверта), `structuredContent` (тот же
конверт), `isError = !ok`. `text` и `data` ограничены 16 КиБ; при обрезке
`truncated: true`. `data` отдаётся для `read`; для `write`/`irreversible` — нет,
чтобы не вынести лишнее.

## 6. Ошибки и согласование

| Ситуация | `status` | `isError` |
|---|---|---|
| Лишний/неверный/пропущенный параметр | `invalid_params` (+`allowed`) | true |
| Нет подключения / их несколько | `not_found` / `invalid_params` | true |
| Необратимая без `approval` | `approval_required` (+`approval`, `expires`) | true |
| `approval` не подтверждён / просрочен / чужой / уже использован | `approval_invalid` | true |
| Ошибка провайдера (`success:false` MAX) | `error`, `code=service` | true |
| Нет исполнителя (не публикуется, но возможно через `/invoke`) | `error`, `code=not_implemented` | true |
| Склад/коннектор недоступен | `unavailable` | true |
| Неизвестное имя | JSON-RPC `-32602` | — |
| Скрыто `CONN_MCP_HIDE` | JSON-RPC `-32601` | — |

Цикл необратимой операции:

1. вызов без `approval` → `approval_required`, строка `conn.approvals` (`pending`),
   `conn.calls` (`approval_required`);
2. человек подтверждает: `connctl.py approve <id>` или `POST /approvals/<id>`;
3. повтор с `approval=<id>` → проверка `approved`, срока, привязки
   `(connection, provider, op, params)` и одноразовости; заявка помечается
   `consumed_at` **до** исполнителя;
4. повторное использование, чужие параметры, просрочка и отказ → `approval_invalid`.

Инструмента «подтвердить за себя» у агента нет: подтверждает человек.

## 7. Политика публикации

| `CONN_MCP_EXPOSE` | Что видно | Инструментов на живом реестре |
|---|---|---:|
| `compat` | 5 management + `max.edit_message` + `max.delete_message` | 7 |
| `default` (по умолчанию) | `compat` ∪ безопасные исполняемые (`read`/`write`) | 18 |
| `safe` | только исполняемые `read`/`write` | 17 |
| `all` | все исполняемые, включая необратимые под approval | 20 |
| `github` | исполняемые `read`/`write` одного провайдера | 1–12 |
| `op:github.list_repos` | одна операция | 1 |

- `CONN_MCP_HIDE` вычитается после стороны и профиля; значение по умолчанию —
  `max.send_message,max.send_media,max.get_updates`. Элемент резолвится как
  старое имя, каноническое имя, `provider.op` или `provider:op`.
- `CONN_MCP_EXPOSE` — allowlist через запятую; неизвестный токен пишется в лог
  `bad_expose` и ничего не добавляет.
- `all-declared` (все 69 объявленных) намеренно **не** поддержан: 51 операция
  без исполнителя — это инструменты, которые всегда падают. Диагностика —
  `/operations` с полем `implemented`.
- Пять management-инструментов публикуются всегда, независимо от профиля: без
  них агент не увидит, какие подключения существуют.

## 8. Как добавить интеграцию

- **Новая связка** (connection) существующего провайдера — без кода: панель или
  `connctl.py add`; инструменты уже есть.
- **Новая операция** — строка в `conn.operations` (имя, сторона, JSON Schema
  параметров, лимит) **и** исполнитель в `connctl.EXECUTORS`; после перезапуска
  коннектора `tools/list` отдаёт новый инструмент. Без исполнителя операция
  объявлена, но не опубликована.
- **Новый провайдер** — строка в `conn.providers`, его операции и исполнитель.
  Короткое имя задаётся данными: `capabilities = {"mcp": {"prefix": "max"}}`;
  без него берётся код провайдера.
- **Новая схема/алиас** — не код: `connection` и `approval` добавляет сервер.

## 9. Безопасность

- MCP слушает только `127.0.0.1:8090`.
- Каждый `POST /mcp` требует `x-conn-token` — тот же токен, что у `/invoke`, из
  `$CONN_HOME/api-token` (0600); сравнение constant-time, без токена — `401`.
  `GET /health` остаётся публичной проверкой живости и отдаёт только число
  инструментов.
- `x-conn-origin` (`tool`, `mcp`, `max`, `cli`, `chat`, `telegram`) — метаданные
  аудита, не авторизация: локальный клиент может их подделать. Неизвестное
  значение → `mcp` + запись `bad_origin` в лог.
- Секреты не возвращаются ни в `text`, ни в `data`, ни в `structuredContent`.

## 10. Проверка

```bash
TOKEN="$(cat "$CONN_HOME/api-token")"
curl -s -X POST -H "x-conn-token: $TOKEN" -H 'content-type: application/json' \
  -H 'x-conn-origin: tool' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}' \
  http://127.0.0.1:8090/mcp \
| python3 -c 'import json,sys; d=json.load(sys.stdin)["result"]["tools"]; print(len(d)); print("\n".join(t["name"] for t in d))'
```

Ожидание для `default`: 18 имён, только `[a-z0-9_]`, пять `connections_*`, у
`conn_max_bots_delete_message` есть `approval` в схеме. Без заголовка — `401`.
