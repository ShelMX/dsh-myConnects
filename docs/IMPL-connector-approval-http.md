# HTTP-путь решения согласования (`POST /approvals/<id>`)

- **Статус:** готово к ревью. Код и тесты в рабочем дереве; не закоммичено, не
  затегировано, не задеплоено.
- **Владелец:** lead.
- **Дата:** 2026-12-09.
- **Границы:** репозиторий `dsh-myConnects` (ветка `main`, последний тег
  `v0.10.4`, `CHANGELOG` — `[0.10.5]`). Станция `/home/user/conn`, её службы и
  живая БД не трогались. MAX-плагин (`dsh-myMaxBot`) в этом репозитории не
  лежит и не менялся. MCP-инструменты, MAX-операции и формат `/invoke` не
  менялись, кроме нового маршрута. Эксперименты со складом — только временный
  Postgres в `/tmp`. **В том же 0.11.0:** исправлен второй живой дефект —
  `max.answer_callback` отправлял `callback_id` в теле и всегда получал 400
  (см. §MAX `answer_callback`). **0.11.1:** `ok` больше не бывает `true`, если
  MAX вернул `success:false` с HTTP 200 (см. §0.11.1).

## Контракт согласований «как есть»

**Кто имеет право решать.** До этого изменения — только человек с прямым
доступом к БД через CLI. HTTP-канал `conn_api.py` умел лишь исполнять
(`/invoke`), но не решать; MCP-инструмент `conn_approve`, обещанный в
`docs/ARCHITECTURE.md:65-71`, в `server/mcp_server.py` отсутствует. Доверенный
клиент у HTTP-API один — локальный процесс с заголовком `x-conn-token`
(`server/conn_api.py:129-130`), порт слушается только на `127.0.0.1`.

**Как заводится согласование.** `_run_op` (`server/connctl.py:1387-1408`) при
`side='irreversible'` без `approval` вставляет строку в `conn.approvals`
(`status='pending'`, `expires_at = now() + 1 час`, `origin` — канал, откуда
пришёл вызов), пишет в `conn.calls` строку `approval_required`/`pending` и
возвращает `{"ok": false, "status": "approval_required", "approval": "<id>",
"confirm": "connctl.py approve <id>"}` (`server/connctl.py:1389-1402`).

**Как проверяется.** Повторный `invoke` с `approval=<id>` читает только
`status` строки и требует ровно `approved`; иначе — `{"ok": false, "error":
"согласование … не подтверждено"}` (`server/connctl.py:1404-1408`). Это гейт
исполнения, и он не ослаблен. `expires_at` в этом гейте не проверяется.

**Как решалось.** `connctl.py approve <id>` (`server/connctl.py:1539-1553`)
переводит **только** `pending` в `approved`/`denied`, пишет `decided_at=now()`
и `decided_via = origin` (то есть «какой канал попросил», а не «чей это
голос»), и на этом всё: строки аудита нет, `conn.calls` не закрывается.
Идемпотентности нет — повтор печатает «согласование уже approved» и выходит с
ошибкой. Поэтому кнопка «Подтвердить» в MAX физически не могла сработать: она
повторяла `/invoke`, а строку в БД никто не переводил в `approved`.

**Схема (менять не нужно).** `conn.approvals` (`server/schema/conn.sql:63-81`)
уже содержит `status` (допустимые значения `pending`/`approved`/`denied`/
`expired` — `:79`), `decided_at`, `decided_via`, `result`, `expires_at`
(`:72`), `origin`. Аудит — `conn.audit` (`server/schema/conn.sql:88-98`),
журнал вызовов — `conn.calls` (`server/schema/conn.sql:122-140`). Колонки под
«чей голос» отдельно нет: `decided_via` — единственное место.

## Что добавлено

### Маршрут

`POST /approvals/<id>` в `server/conn_api.py` (`Handler.decide`, `:192-218`;
подключение в `do_POST`, `:220-235`), тот же `x-conn-token`, что у `/invoke`.
Тело: `{"decision": "approve" | "deny", "via": "<чей голос>"}`; `via` по
умолчанию `api`. `decision` сравнивается после `strip().lower()`, `via`
обрезается по краям; пустой `via` → `api`.

| Код | Тело | Когда |
|-----|------|-------|
| 200 | `{"ok": true, "id", "status": "approved"|"denied", "decided_via"}` | `pending` решён этим вызовом |
| 200 | `{"ok": false, "id", "status", "note": "уже решено"}` | решение уже было (повтор или противоположное) |
| 400 | `{"ok": false, "error": "decision: approve\|deny"}` | нет/неверный `decision` |
| 403 | `{"ok": false, "error": "нужен x-conn-token"}` | нет/чужой заголовок |
| 404 | `{"ok": false, "error": "согласование не найдено"}` | нет строки или id не UUID |
| 410 | `{"ok": false, "error": "согласование истекло", "status": "expired"}` | `expires_at` в прошлом |

### Модель решения

`connctl.decide_approval()` (`server/connctl.py:1491-1537`) — одна реализация
для HTTP-пути:

- решается только `pending`;
- `decided_at`/`decided_via` пишутся один раз (`update … where status='pending'`),
  повтор и противоположное решение не перезаписывают их;
- просроченный `pending` переводится в `expired` (аудит `approval.expired`) и
  отвечает `410`; повтор даёт тот же `410`;
- успешное решение пишет строку в `conn.audit` (`approval.approved` /
  `approval.denied`, с `op` и `via`);
- отказ дополнительно закрывает заявку в `conn.calls` статусом `denied`
  (иначе она навсегда осталась бы `approval_required`).

`_run_op` **не ослаблен**: гейт `status='approved'` (`:1404-1408`) остался
дословно. «Approve-on-retry» нет.

### Аудит исполнения

Единственная правка в `_run_op` кроме нового маршрута — блок `:1442-1451`.
Раньше исполнение с `approval` перезаписывало `status='approved'`,
`decided_at=now()`, `decided_via=origin`, то есть стирало решение, записанное
HTTP-каналом. Теперь исполнение дописывает только `result` (и заполняет
`decided_at`/`decided_via` через `coalesce`, если их почему-то нет). Гейт не
тронут, формат ответа `/invoke` не тронут.

### MAX `answer_callback`: id в query

Живой дефект: `run_max_answer_callback` (`server/connctl.py:1112-1147`) клал
`callback_id` в JSON-тело `POST /answers`. По документации MAX
(https://dev.max.ru/docs-api/methods/POST/answers/) `callback_id` — обязательный
**query**-параметр (`/answers?callback_id=…`), а тело принимает только
`message` (NewMessageBody), `notify` и `format`; поля `notification` в текущей
документации нет. Поэтому MAX на каждое нажатие кнопки отвечал
`400 {"code":"proto.payload","message":"Missing required parameter:
callback_id"}` — систематически, а не «иногда»: id не мог дойти до сервера ни
при каком значении.

Теперь id уходит в query; в тело попадают только `message` (как есть),
`notify`, `format`; `notification` намеренно не отправляется — тост без
`message` заменяется пустым телом `{}` (валидный ответ на callback). Пустой,
отсутствующий или нестроковый id отклоняется `SystemExit` с понятной причиной
до вызова MAX. Секреты и живой MAX в проверке не участвовали, только фейковый
HTTP-сервер.

### Заголовок версии API

`server_version` в `conn_api.py:105` поднят `conn-api/1.1` → `1.2`: добавлен
маршрут.

## Тесты

Файл `tests/test_approval_http.py`, 11 тестов. Стенд — настоящий `conn_api` на
свободном порту + временный кластер Postgres, созданный `initdb` в `tmp_path`
(схема применяется из `server/schema/conn.sql`). Живая БД не используется.
Есть `pytest.importorskip("psycopg2")` и `shutil.which` — без зависимостей
модуль честно пропускается, а не падает.

Запуск (на маке `psycopg2` взят из временного `/tmp/conn-deps`):

```
PYTHONPATH=/tmp/conn-deps python3 -m pytest tests/test_approval_http.py -q
→ 11 passed
```

| Тест | Что доказывает | rc |
|------|----------------|----|
| `test_approve_marks_decided_and_audits` | (а) pending → approve: 200 `approved`, `decided_via="max"`, `decided_at` заполнен, строка `conn.audit` с `via` | 0 |
| `test_via_defaults_to_api` | `via` по умолчанию `api`, записан в БД | 0 |
| `test_deny_then_invoke_is_refused` | (б) deny → 200 `denied`; `/invoke` с этим `approval` → `ok:false`, «не подтверждено»; `conn.calls` закрыт `denied`, статуса `ok` нет | 0 |
| `test_approve_twice_is_idempotent` | (в) повтор approve и противоположный deny → 200 `ok:false`/`note`, `decided_at`/`decided_via`/`status` не изменились | 0 |
| `test_unknown_approval_is_404` | (г) случайный UUID → 404 | 0 |
| `test_malformed_id_is_404` | не-UUID id → 404, а не 500 | 0 |
| `test_missing_token_is_403` | (д) без токена → 403, строка осталась `pending` | 0 |
| `test_invalid_decision_is_400` | `decision:"maybe"` → 400, строка осталась `pending` | 0 |
| `test_expired_approval_is_410` | (е) `expires_at` в прошлом → 410/`expired`, в БД `expired`; повтор — снова 410 | 0 |
| `test_invoke_after_approve_passes_gate_over_http` | (ж, HTTP) approve по HTTP → повторный `/invoke` с `approval` проходит гейт: отказ уже про исполнителя, а не про «не подтверждено» | 0 |
| `test_invoke_after_approve_executes` | (ж) approve по HTTP → `invoke_op` с фейковым исполнителем `("fake","echo")` исполняет операцию; `result` записан, `decided_at`/`decided_via` не перезаписаны; заявка и вызов в `conn.calls` — `ok` | 0 |

### MAX callback (`tests/test_max_callback.py`)

Фейковый HTTP-сервер на `127.0.0.1` подменяет `MAX_BASE_PRIMARY`; проверяется
настоящий `max_call` и реальное кодирование query/JSON.

```
python3 -m pytest tests/test_max_callback.py -q
→ 10 passed
```

| Тест | Что доказывает | rc |
|------|----------------|----|
| `test_callback_id_is_query_and_not_in_body` | (а,б) id — в query `/answers?callback_id=…`; в теле нет `callback_id` и `notification` (тело `{}`) | 0 |
| `test_message_is_forwarded_and_only_known_fields` | `message` уходит как есть; тело — только `message`/`notify`/`format` | 0 |
| `test_notify_and_format_are_known_body_fields` | `notify`/`format` — допустимые поля тела по документации | 0 |
| `test_bad_callback_id_is_refused_before_http` (5 параметров) | (в) нет id / `""` / пробелы / число / `null` → `SystemExit`, HTTP не вызывается | 0 |
| `test_success_200_is_ok_true` | (г) `200` от MAX → `ok:true`, текст `max 200:` | 0 |
| `test_error_400_is_ok_false` | `400` от MAX → `ok:false` (ошибка не маскируется) | 0 |

Полный прогон:

- `python3 -m pytest tests -q` → **141 passed, 1 skipped** (новый модуль
  пропущен целиком: в этом окружении нет `psycopg2`; 1 skipped — это модуль,
  не 11 тестов; 10 тестов MAX-колбэка идут без склада).
- `PYTHONPATH=/tmp/conn-deps python3 -m pytest tests -q` → **150 passed,
  2 failed**: падают только `tests/test_lazy_imports.py::test_db_without_psycopg2_is_one_line`
  и `test_cli_without_psycopg2_has_no_traceback` — они по построению требуют
  **отсутствия** `psycopg2`, а `PYTHONPATH` его приносит. К изменению отношения
  не имеют; канонический прогон без `PYTHONPATH` зелёный.

`py_compile server/*.py` и `scripts/scan_secrets.py .` — чисто.

## Совместимость

- **`/invoke` не изменён ни по формату, ни по гейту.** Повтор с `approval`
  по-прежнему требует `status='approved'` (`connctl.py:1404-1408`).
- **Новый маршрут аддитивен.** Старые клиенты, которые не знают про
  `/approvals/<id>`, работают как раньше; 403 для прочих маршрутов остался
  прежним телом (`{"error": "нет токена"}`), своё тело только у нового пути.
- **CLI `approve` не тронут**: те же колонки, тот же вывод; отличие только в
  идемпотентности HTTP-пути (200 + `note` вместо ненулевого выхода).
- **`decided_via` после исполнения** теперь сохраняет голос (`max`, `cli`),
  а не перезаписывается `origin`. Для старых записей, где `decided_via` пуст,
  исполнение заполнит его, как раньше.
- **`conn.calls` при отказе** закрывается статусом `denied` вместо вечного
  `approval_required`; статус `denied` уже разрешён схемой.
- **MCP** не менялся; `conn_approve` в нём по-прежнему нет (см. открытые
  вопросы).
- **`max.answer_callback`** — единственная изменённая MAX-операция: набор
  параметров прежний (`callback_id`, `message`, `notification`), формат
  `/invoke` прежний, но `callback_id` теперь идёт в query, а `notification`
  больше не уходит в MAX (поля нет в документации). Клиент, который присылает
  `notification`, получает `ok:true`, просто без тоста; ошибки параметров
  отдаются как `params` через прежний путь `_run_op`.
- **Миграция не нужна:** таблица и колонки уже есть, `server/schema/conn.sql`
  не менялся.

## Версия и CHANGELOG

- Новая версия — **0.11.0**, `minor`: новый HTTP-маршрут — новое обещание, а не
  починка (semver, `CHANGELOG.md:3-4`). Верхняя запись:
  `## [0.11.0] — 2026-12-09`, строка `Номер: minor — …` обязательного формата.
- `CHANGELOG.md`: добавлены `### Added` и `### Changed` с маршрутом, моделью
  решения, тестами и оговоркой «схема не меняется».
- `README.md:29-34` — описание согласований приведено к реальному ответу
  `approval_required` + `POST /approvals/<id>`; `README.md:47-48` — новый
  маршрут в списке HTTP-точек.
- `docs/OPERATIONS.md` — раздел «Approvals» с безопасным `curl -K -` (токен не
  попадает в `ps`) и правилами идемпотентности/истечения.
- Других номеров версии в репозитории нет: `install.sh:128-143` выводит номер
  из `git describe --tags`, поэтому каталог `app-v0.11.0` появится сам после
  тега; `panel/connectors-panel/package.json` — версия панели (`1.0.0`), к
  коннектору не относится и не менялась.

## Путь обновления станции

Только исследование; на станции ничего не выполнялось.

**Факты, на которые опирается путь.** Станция держит «плоский» каталог
`/home/user/conn`: `connctl.py`, `conn_api.py`, `mcp_server.py`, `venv/`,
`site/`, `sql/`, `ca-bundle.pem`; `.git` нет; раскладки
`$PREFIX/app-v<версия>` + симлинк `app`, которую создаёт `scripts/install.sh`
(`:128-143`, `:349-376`), там нет. Службы — systemd `--user`
`conn-api.service` и `conn-mcp.service`. `git fetch` по SSH не работает (нет
ключа), HTTPS — работает. Подключения и секреты — в Postgres, не в каталоге.

Поэтому **`scripts/install.sh` на станции не запускать**: он создаст
`app-v0.11.0`/`app` и unit `dsh-conn.service` (`install.sh:509-537`), то есть
вторую раскладку и вторую службу рядом с ручными `conn-api`/`conn-mcp`.
`scripts/uninstall.sh --purge` — тем более: удаляет `$PREFIX`.

### 0. Снять исходное состояние (только чтение)

```bash
systemctl --user cat conn-api.service conn-mcp.service   # ExecStart, WorkingDirectory, CONN_HOME
systemctl --user show conn-api.service -p ExecStart -p Environment -p EnvironmentFiles
systemctl --user is-active conn-api.service conn-mcp.service
HOME=/home/user /home/user/conn/venv/bin/python - <<'PY'
import sys; sys.path.insert(0, '/home/user/conn'); import connctl
cur = connctl.db().cursor()
for table in ('connections', 'secrets', 'providers', 'approvals'):
    cur.execute(f'select count(*) from conn.{table}')
    print(table, cur.fetchone()[0])
PY
```

Ожидаемо `connections 16`; число `secrets` записать — оно должно совпасть
после обновления. `connctl.db()` берёт DSN из окружения службы; если в
шелле его нет, взять `EnvironmentFile` из вывода `systemctl cat` и выполнить
`set -a; . <файл>; set +a` (секреты при этом не печатать).

### 1. Резервная копия (обратимость)

Достаточно кода и юнитов: `venv/`, `site/`, `conn.env`, `api-token`,
`master.key`, `ca-bundle.pem` не меняются, а данные лежат в Postgres.

```bash
STAMP=$(date +%Y%m%d-%H%M)
mkdir -p /home/user/conn-backup-$STAMP
cp -p /home/user/conn/connctl.py /home/user/conn/conn_api.py \
      /home/user/conn/config.py /home/user/conn/mcp_server.py \
      /home/user/conn-backup-$STAMP/
cp -p /home/user/.config/systemd/user/conn-api.service \
      /home/user/.config/systemd/user/conn-mcp.service \
      /home/user/conn-backup-$STAMP/
```

Если `systemctl cat` показывает другие имена/пути — копировать именно их.

### 2. Получить код по HTTPS (без `.git` и без ключа)

```bash
curl -fsSL -o /tmp/dsh-myConnects-0.11.0.tgz \
  https://codeload.github.com/ShelMX/dsh-myConnects/tar.gz/refs/tags/v0.11.0
tar -xzf /tmp/dsh-myConnects-0.11.0.tgz -C /tmp
```

Тег `v0.11.0` появится только после публикации релиза; до неё тот же архив
можно взять по коммиту (`/tar.gz/<sha>`). `git clone --depth 1 --branch v0.11.0
https://github.com/ShelMX/dsh-myConnects.git` — равноценная замена, если git на
станции настроен на HTTPS.

### 3. Заменить только файлы кода

В репозитории они лежат в `server/`, на станции — в корне каталога:

```bash
SRC=/tmp/dsh-myConnects-0.11.0/server
install -m 0644 "$SRC/connctl.py"   /home/user/conn/connctl.py
install -m 0644 "$SRC/conn_api.py"  /home/user/conn/conn_api.py
install -m 0644 "$SRC/config.py"    /home/user/conn/config.py
install -m 0644 "$SRC/mcp_server.py" /home/user/conn/mcp_server.py
```

`schema/conn.sql` в 0.11.0 не менялся, `certs/`, `panel/`, `manifests/`,
`venv/`, `site/`, `sql/` не трогать. Если `systemctl cat` показывает
`CONN_SCHEMA_FILE`, указывающий на `sql/conn.sql`, — это отдельный файл
станции, его не перезаписывать.

### 4. Перезапустить и проверить

```bash
systemctl --user restart conn-api.service conn-mcp.service
systemctl --user is-active conn-api.service conn-mcp.service
journalctl --user -u conn-api.service -u conn-mcp.service -n 20 --no-pager
```

```bash
TOKEN=$(cat /home/user/.dsh/conn/api-token)          # путь — из systemctl cat
curl -s -H "x-conn-token: $TOKEN" 127.0.0.1:8010/health          # {"ok": true, "store": "ok"}
curl -s -H "x-conn-token: $TOKEN" 127.0.0.1:8010/providers | head -c 120
HOME=/home/user /home/user/conn/venv/bin/python - <<'PY'
import sys; sys.path.insert(0, '/home/user/conn'); import connctl
cur = connctl.db().cursor()
for table in ('connections', 'secrets', 'providers', 'approvals'):
    cur.execute(f'select count(*) from conn.{table}')
    print(table, cur.fetchone()[0])
PY
```

Доказательство целостности: `connections` = 16 и `secrets` = снятому до
обновления; `providers` не изменился. Плюс `connctl.py list` печатает 16 строк
с метками, а `connctl.py show <ref>` — имена секретов и хвосты, без значений.
Ни одна команда шага не пишет в БД.

### 5. Откат

```bash
systemctl --user stop conn-api.service conn-mcp.service
cp -p /home/user/conn-backup-$STAMP/{connctl.py,conn_api.py,config.py,mcp_server.py} /home/user/conn/
systemctl --user start conn-api.service conn-mcp.service
systemctl --user is-active conn-api.service conn-mcp.service
```

Откатывать БД не нужно: миграции не было, записей не было. `restart` занимает
секунды; MCP и API поднимаются независимо. Если после отката служба не
встала — вернуть и юниты из бэкапа, затем `systemctl --user daemon-reload`.

### Что НЕ делать на станции

- не запускать `scripts/install.sh` (вторая раскладка + `dsh-conn.service`);
- не запускать `scripts/uninstall.sh`, особенно с `--purge`;
- не запускать `connctl.py migrate` (в 0.11.0 нечего применять; см. ниже про
  дефект `migrate`);
- не трогать `venv/`, `site/`, `conn.env`, `api-token`, `master.key`,
  `ca-bundle.pem`, `sql/`;
- не пересоздавать подключения и не вводить секреты заново.

## 0.11.1: `success:false` с HTTP 200

**Живое воспроизведение (мак, коннектор 0.11.0).**

```
POST /invoke {"connection":"max-bots:МойМак","op":"edit_message",
              "params":{"message_id":"mid.00000000000000000000000000000000",
                        "text":"проверка","attachments":"[]"}}
→ {"ok": true,
   "text": "max 200: {\"success\": false, \"message\": \"Invalid chatId: 0\", \"code\": \"chat.denied\"}",
   "op": "edit_message", "side": "write", "ms": 160}
```

MAX ответил **HTTP 200**, а внутри — `success:false` и код ошибки. Все `run_max_*`
считали успех как `200 <= code < 300` и не смотрели в тело, поэтому коннектор
объявлял операцию выполненной: плагин писал владельцу «✅ Удалено», хотя
`delete_message`/`edit_message`/`send_message` не сработал (старое сообщение,
нет прав, `chat.denied`, лимиты). Интерфейс врал систематически: любой отказ
MAX, пришедший с 200, выглядел успехом.

**Правило.** `max_ok(code, data)` (`server/connctl.py`) возвращает `(ok, text)`:

- `ok = 200 <= code < 300` **и** не `(isinstance(data, dict) and data.get("success") is False)`;
- при отказе `text = "max <code>: <code> — <message>"` (поля, если есть, обрезка
  до 300 символов); при 2xx с `success:false` это, например,
  `max 200: chat.denied — Invalid chatId: 0`;
- отсутствие `success` в 2xx-ответе — успех: `get_updates`, `get_me` и прочие
  read-методы поля не несут.

**Где применено.** `send_message`, `edit_message`, `send_media` (включая
`/uploads`), `delete_message`, `send_action`, `set_commands` (обе реализации),
`answer_callback`, `get_updates`, `get_me`, `get_messages`, `get_chat`,
`get_chat_members`. Для read-методов это значит: `success:false` → `ok:false` с
кодом MAX, а не «0 сообщений»/«0 участников»; `get_updates` при ошибке не отдаёт
`raw` с пустым списком событий.

**Тесты.** `tests/test_max_callback.py` — 22 passed, из них 12 новых про разбор
ответа; фейковый MAX отвечает заданным кодом и телом, живой сервис не
используется.

| Тест | Что доказывает | rc |
|------|----------------|----|
| `test_http_200_success_false_is_failure[...]` (4 операции) | (а) HTTP 200 + `success:false` → `ok:false`, в тексте `max 200`, код и сообщение MAX | 0 |
| `test_http_200_without_success_is_still_success[...]` (4 операции) | (б) 2xx без `success` → `ok:true`, нормальный путь не сломан | 0 |
| `test_http_error_status_is_failure[400/500]` | (в) HTTP 400/500 → `ok:false`, как раньше | 0 |
| `test_get_updates_success_false_is_not_zero_events` | (г) `success:false` → `ok:false`, а не «0 событий»; фальшивого raw нет | 0 |
| `test_live_reproduction_edit_message_invalid_chat` | точный запрос с мака → `ok:false`, текст `max 200: chat.denied — Invalid chatId: 0` | 0 |

**Совместимость.** Формат `/invoke` не менялся (`ok`, `text`, `op`, `side`,
`ms`); меняется только значение `ok` там, где MAX фактически отказал. В
`conn.calls` такой вызов теперь `error`/`service` с текстом MAX, а не `ok`.
Схема не меняется, эндпоинты не меняются, MCP-инструменты не меняются.
Плагин, который проверяет `ok`/`isError`, начнёт честно сообщать об ошибке.

**Версия.** 0.11.1 — patch: поведение исправлено, новых обещаний нет. Запись в
`CHANGELOG.md` (строка `Номер: patch — …`), раздел «MAX result codes» в
`docs/OPERATIONS.md`, абзац в `README.md`.

## Открытые вопросы

1. **MAX-плагин всё ещё не решает согласование.** Этот репозиторий даёт
   маршрут, но `dsh-myMaxBot` должен по нажатию «Подтвердить» вызвать
   `POST /approvals/<id>` с `{"decision":"approve","via":"max"}`, затем
   повторить `/invoke` с тем же `approval`. Без правки плагина живой дефект
   останется: кнопка будет повторять `/invoke` и получать отказ.
2. **Согласование не привязано к операции/параметрам.** `_run_op`
   (`connctl.py:1404-1408`) проверяет только `status` по id, но не сверяет
   `provider_code`/`op_id`/`params` с текущим вызовом. Подтвердив одну
   необратимую операцию, тем же id можно исполнить другую на том же
   подключении. `docs/ARCHITECTURE.md:65-71` обещает привязку к отпечатку
   `(connection, operation, args, origin)` — в коде её нет. Вне рамок C2, но это
   следующий кандидат на изменение.
3. **MCP `conn_approve` отсутствует.** `docs/ARCHITECTURE.md:76` перечисляет
   инструмент, `server/mcp_server.py` его не реализует. HTTP-путь теперь есть,
   MCP-клиенты — нет.
4. **`migrate` падает на хвосте дампа.** Проверено на временном Postgres 18:
   `connctl.py migrate` → `psycopg2.ProgrammingError: can't execute an empty
   query`. `split_sql` отдаёт последний блок, состоящий только из
   `--`-комментариев (`server/schema/conn.sql`, конец файла), а PostgreSQL
   отвечает на него `EmptyQueryResponse`. Схема при этом успевает примениться,
   но команда завершается ошибкой — это ломает шаг «Upgrading» в `AGENTS.md`.
   К C2 отношения не имеет (миграция не нужна); чинить отдельно — например,
   пропускать операторы без исполняемого текста в `cmd_migrate`.
5. **`expires_at` не проверяется при исполнении.** Новый маршрут не даёт
   решить просроченное, но строка, одобренная до истечения, исполнится и после
   `expires_at`: `_run_op` смотрит только `status`. Нужно ли ужесточать гейт —
   решение владельца (может сломать сценарий «одобрил, выполнил позже»).
6. **`via` — свободный текст без allowlist.** `decided_via` не имеет
   `check`-ограничения; сейчас это «чей голос» по договорённости (`max`, `cli`,
   `api`). Если голоса станут правами — понадобится справочник.
7. **`notification` у `max.answer_callback` теперь игнорируется.** В текущей
   документации MAX такого поля в теле нет, поэтому оно не отправляется. Если
   поле вернут/добавят, поддержку нужно включать отдельно и проверять только на
   фейковом HTTP-сервере (`tests/test_max_callback.py`), не на живой станции.
