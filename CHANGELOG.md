# Changelog

Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
versioning: [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.12.0] — 2026-12-10

Номер: minor — операции коннектора стали инструментами агента, а согласование
необратимых операций — настоящим одноразовым гейтом; закрыты дефекты
безопасности в настройках и документации.

Принято: Ubuntu 24.04 и macOS, 2026-12-10, владелец.

### Добавлено

- **MCP-каталог из реестра.** На каждую исполняемую операцию объявляется
  инструмент `conn_<провайдер>_<операция>`, управление подключениями —
  `connections_*`; операции без исполнителя не публикуются. Схема инструмента —
  объединение объявленных параметров и фактических параметров исполнителя плюс
  `connection` и `approval` для необратимых; лишний или пропущенный параметр
  отклоняется до исполнителя.
- **Политика публикации инструментов:** `CONN_MCP_EXPOSE`
  (`default|safe|all|compat|<provider>|op:<provider>.<op>`), `CONN_MCP_HIDE`
  (старое/новое имя, `provider.op`, `provider:op`), `CONN_MCP_LEGACY`
  (`aliases|list|all`). Старые имена остаются псевдонимами для `tools/call`.
- **`POST /mcp` требует токен** `x-conn-token` — тот же, что у `/invoke`;
  сравнение constant-time, без токена `401`.
- **`x-conn-origin`** (`tool`, `mcp`, `max`, `cli`, `chat`, `telegram`) пишется в
  журнал вызовов и заявок согласования; неизвестное значение считается `mcp` с
  пометкой `bad_origin`.
- **`GET /operations`** отдаёт `implemented` и `tool` — панель и документация
  показывают, что действительно исполняется.
- **Linux: служба MCP.** Установщик ставит, включает и проверяет две службы
  (API и MCP) так же, как два LaunchAgent на macOS; удаление снимает обе.
- `connctl.py --version` печатает номер из единственного источника.

### Исправлено

- **Схема инструмента не отрезает параметры исполнителя:** `max.edit_message`
  принимает `attachments` (строка `"[]"` снимает инлайн-клавиатуру),
  `max.send_message` — `reply_to`, `notify`, `attachments`, `max.send_media` —
  `paths`, `answer_callback` — `message`/`notify`/`format`. Требование `path` у
  отправки медиа снято (есть `paths`), у `send_email` — `html` (есть `text`).
- **`tools/list` не дублирует старые имена:** `CONN_MCP_LEGACY=list|all`
  принимается ради старых профилей, но список всегда канонический;
  хешированные имена вида `max_send_message_<12hex>` больше не появляются.
- **Согласование (G1–G3):** заявка привязана к подключению, операции и
  каноническим параметрам, проверяет срок и расходуется атомарно один раз.
  Просрочка, чужие параметры, отказ и повтор дают `approval_invalid`.
- **Подготовка вызова** не подмешивает JSON Schema (`type`, `properties`,
  `required`) в параметры исполнителя и в снимок согласования.
- **`migrate`** применяет основную схему и идемпотентные миграции, включая
  заявки согласования и их привязку.

### Безопасность

- Из кода убраны умолчания с чужими адресами и именами: публичный IP сервера,
  служебное имя пользователя SSH и имя тенанта базы. Адрес релея, SSH-хост,
  пользователь, ключ и тенант базы берутся из настроек (`CONN_RELAY_*`,
  `CONN_DB_*`); без них операция отказывает с понятным текстом. В примерах —
  `<user>@<host>` и `postgres.tenant`.
- Тексты транспорта называют сервер релеем, а не прежней аббревиатурой; адрес
  берётся из настройки.
- Из публичного каталога документации убраны внутренние записки об окружении и
  реализации согласования; их место — рабочий воркспейс владельца.

### Документация

- `README.md` — русский канон; английский перевод — `README.en.md`, китайский —
  `README.zh.md`; в каждом переключатель ru/en/zh. Номера версий в README нет.
- `AGENTS.md` — русский, восемь разделов; английский — `AGENTS.en.md`. Правило:
  правки одного рабочего дня выходят одним выпуском.
- `SECURITY.md` — русский, английский — `SECURITY.en.md`.
- `docs/CONFIG.md` — публичная настройка: пути, порты, переменные, релей, склад,
  секреты.

### Изменено

- **Версия в одном месте.** Номер хранится в `server/__version__.py`; заголовок
  выпуска, тег `vX.Y.Z` и этот номер обязаны совпадать. Рабочий процесс
  `version-tag.yml` проверяет версию, тег на коммите с этой версией, заголовок
  `## [X.Y.Z]` со строкой «Номер:», раздел `[Unreleased]` и отсутствие номера в
  README.

## [0.11.1] — 2026-12-09

Номер: patch — ошибка MAX, пришедшая с HTTP 200 (`success:false`), считалась
успехом; бот мог отрапортовать «удалено», когда операция не выполнена.

### Fixed
- `max_ok()` в `server/connctl.py` — единая проверка ответа MAX: 2xx без поля
  `success` — успех, `success:false` (в том числе с HTTP 200) — отказ с текстом
  `max <code>: <code> — <message>`. Применён ко всем `run_max_*`: `send_message`,
  `edit_message`, `send_media` (включая `/uploads`), `delete_message`,
  `send_action`, `set_commands`, `answer_callback`, `get_updates`, `get_me`,
  `get_messages`, `get_chat`, `get_chat_members`.
- Живой случай: `edit_message` с несуществующим `mid` получал
  `200 {"success": false, "code": "chat.denied", "message": "Invalid chatId: 0"}`,
  и коннектор отдавал `ok:true`. Теперь — `ok:false` и
  `max 200: chat.denied — Invalid chatId: 0`; плагин не пишет «удалено», если
  MAX отказал. `get_updates` при `success:false` больше не рапортует
  «0 событий», а отдаёт ошибку с кодом MAX.
- `tests/test_max_callback.py` — HTTP 200 + `success:false` для
  `send_message`/`edit_message`/`delete_message`/`get_updates`, нормальный путь
  без `success`, HTTP 400/500 и точное воспроизведение живого `edit_message`.

## [0.11.0] — 2026-12-09

Номер: minor — появился HTTP-путь решения согласования: канал с кнопкой
«Подтвердить» может записать решение, не заходя в БД через CLI. Само
согласование не отменяется: `invoke` с `approval` по-прежнему исполняет операцию
только при `status='approved'`.

Схема не меняется: `conn.approvals` уже содержит `status`, `decided_at`,
`decided_via`, `result`, `expires_at`; `server/schema/conn.sql` не тронут.

### Added
- **`POST /approvals/<id>`** — решение согласования из того же доверенного
  локального клиента, что и `/invoke` (заголовок `x-conn-token`). Тело:
  `{"decision": "approve" | "deny", "via": "<чей голос>"}`, `via` по умолчанию
  `api`. Ответы: `200` (`ok:true` с `status`/`decided_via`), `200` с
  `ok:false`/`note:"уже решено"` на повтор, `400`, `403`, `404`, `410`
  (`status:"expired"`). Решение пишется в `conn.approvals` и `conn.audit`;
  отказ закрывает заявку в `conn.calls` статусом `denied`.
- `connctl.decide_approval()` — одна модель решения для HTTP-пути: только
  `pending`, повтор и противоположное решение не перезаписывают `decided_at`/
  `decided_via`, просроченное переводится в `expired`.
- `tests/test_approval_http.py` — живой `conn_api` на свободном порту и
  временный Postgres в `tmp_path`: approve/deny, идемпотентность, 400/403/404/410
  и исполнение операции после approve.

### Changed
- Исполнение с `approval` больше не перезаписывает `decided_at`/`decided_via`
  согласования: оно дописывает только `result`. Голос и время решения остаются
  теми, кто их записал (HTTP-канал или CLI); отсутствующие значения заполняются.
- Заголовок `Server` у conn-api: `conn-api/1.2` (был `1.1`) — добавлен маршрут.

### Fixed
- **`max.answer_callback`: `callback_id` уходил в JSON-тело**, а `POST /answers`
  принимает его query-параметром (`/answers?callback_id=…`). Из-за этого MAX на
  каждое нажатие инлайн-кнопки отвечал `400 proto.payload: Missing required
  parameter: callback_id` (живой симптом: `conn.calls` → `answer_callback |
  error`, «часики» у кнопки не гасли). Теперь id в query, а тело — только
  `message`/`notify`/`format`; `notification` (тоста) в текущей документации нет
  и в тело не отправляется. Пустой или нестроковый id отклоняется до вызова MAX.
- `tests/test_max_callback.py` — фейковый MAX: id в query, в теле нет
  `callback_id` и неизвестных полей, пустой id не вызывает HTTP, `200` →
  `ok:true`. `docs/OPERATIONS.md` — запись о причине и симптоме.

## [0.10.5] — 2026-12-08

Номер: patch — не было описания известной проблемы TLS и порядка действий, из-за этого
одна и та же ошибка `curl (60)` дважды стоила диагностики.

### Docs
- `docs/CA-RUSSIAN-ROOT.md`: почему `platform-api2.max.ru` не проверяется на macOS,
  как устроен `ca-bundle.pem`, команды проверки, что делать на сервере, запрет на ручную
  сборку PEM и на отключение проверки TLS.
- README: раздел «Если проверка падает `curl: (60)`» со ссылкой на документ.

## [0.10.4] — 2026-12-08

Номер: patch — бандл собирался без корня Минцифры, потому что каталог сертификатов
в собранном приложении лежит в `server/certs`, а установщик смотрел в `certs`.

### Fixed
- `install.sh`: путь `"$APP_DIR"/server/certs/*.pem`. Проверка после установки:
  `curl --cacert ~/.dsh/conn/ca-bundle.pem https://platform-api2.max.ru/me` доходит до API
  (`HTTP 401` без токена), а не падает `(60)`.
- `tests/test_ca_bundle.py` фиксирует именно этот путь — ошибка стоила часа диагностики.

## [0.10.3] — 2026-12-08

Номер: patch — проверка MAX на macOS падала на сертификате, хотя сеть и ключ были в порядке.

### Added
- `server/certs/russian-trusted-root.pem` — корень Минцифры (CA:TRUE): `platform-api2.max.ru`,
  Яндекс и ВК подписаны им, в хранилище macOS его нет.
- `install.sh` шаг `install_ca_bundle`: собирает `$PREFIX/ca-bundle.pem` из системного бандла
  (`/etc/ssl/cert.pem` или `ca-certificates.crt`) и сертификатов репозитория и записывает
  `caBundle` в `conn.json`, если ключа ещё нет. Тесты `tests/test_ca_bundle.py`.

### Fixed
- Проверка провайдера на macOS отдавала `сеть: curl: (60) SSL certificate problem: unable to
  get local issuer certificate`. После сборки бандла тот же запрос доходит до API и честно
  отвечает `HTTP 200` (настоящий токен) или `HTTP 401` (неверный).

## [0.10.2] — 2026-12-08

Номер: patch — прогон объявлялся проваленным, хотя linux-задание было зелёным;
macos-задание теперь запускается вручную.

### Changed
- `.github/workflows/ci.yml`: `macos` остаётся только по `workflow_dispatch`. На бесплатном
  плане macOS-минуты кончились, задание мгновенно уходило в `cancelled`, и весь прогон
  считался проваленным при зелёном Linux. macOS локально гоняется тем же `pytest`.

## [0.10.1] — 2026-12-08

Номер: patch — на чистой базе установка не давала добавить подключение, а `migrate`
отказывал, потому что схемы не было в репозитории; ошибок поведения не меняли.

### Added
- `server/schema/conn.sql` — схема `conn` (11 таблиц), снятая дампом с рабочей базы, без
  грантов ролям Supabase: теперь `connctl.py migrate` на пустой базе работает из репозитория.
- `CONN_SCHEMA_FILE` — переопределение пути схемы (тестам и упаковке); описано в `docs/CONFIG.md`.

### Fixed
- `connctl.py init` сеет строку `conn.users` (`owner`) идемпотентно: `conn.connections.owner_user` —
  внешний ключ, поэтому первый `add` на новой базе падал `Key (owner_user)=(owner) is not present
  in table "users"`.
- Дамп схемы содержал psql-метакоманды `\restrict`/`\unrestrict` (PostgreSQL 17.6): при разборе
  SQL они не исполнялись бы; убраны из файла.

## [0.8.0] — 2026-12-08

Номер: minor — появилась единая точка исполнения операции по HTTP и MCP-инструменты
перестали совпадать с тем, что обещал README.

### Added
- **`POST /invoke`** — одна точка исполнения операции для канала (бот, MCP, расписание):
  `connection`, `op`, `params`, `origin`, `approval`; результат отдаётся как есть,
  вызов попадает в журнал. Раньше каналу приходилось ходить в API сервиса напрямую.
- **`max.delete_message`** в MCP — удаление сообщения (своё или человека, если боту разрешено).
- **`CONN_MCP_HIDE`** — список инструментов, которые MCP не объявляет и не исполняет;
  по умолчанию скрыты `max.send_message`, `max.send_media`, `max.get_updates`, чтобы
  агент не отправлял и не забирал апдейты в обход бота.
- `capabilities` в ответе `GET /providers` — что провайдер умеет, отдельным полем.

### Changed
- Схемы MCP-инструментов `max.send_message` / `max.edit_message` принимают `format`,
  `attachments`, `reply_to` — без них нельзя ни убрать клавиатуру, ни выбрать разметку.
- README: MCP описан как он есть (порт `8090`, инструменты `max.*`), а не как планировался
  (`8011`, `conn_list/conn_call/…`).

### Fixed
- `send_action` отправляет коды, которые понимает MAX (`typingon`, `typingoff`,
  `upload_photo`), а не `typing_on`: раньше индикатор «печатает» не появлялся.

## [0.9.0] — 2026-12-08

Номер: minor — появилась команда создания релиза: раньше коннектор умел отправить коммиты,
но не мог опубликовать страницу релиза, и описание оставалось только в теге.

### Added
- `connctl.py release --connection git --tag vX.Y.Z --name … --notes-file …` — создаёт релиз
  на GitHub тем же токеном, что и `push` (токен подставляется на один HTTP-вызов и не
  попадает ни в argv, ни в лог). Повторный запуск с тем же тегом обновляет описание,
  а не падает: релиз правят, а не плодят.
- `--repo owner/name` необязателен: без него берётся из `origin`.

## [0.10.0] — 2026-12-08

Номер: minor — коннектор впервые ставится на macOS и на Linux одной командой, появился
единый источник путей/портов и живая установка вместо фиктивной.

### Added
- `server/config.py` — `CONN_HOME`, `CONN_API_PORT`, `CONN_STORE`, путь к ключу,
  `CONN_CA_BUNDLE`, `CONN_SOCKS`; порядок env → `~/.dsh/conn/conn.json` → умолчание.
- `connctl.py init` — создаёт `CONN_HOME` 0700, `master.key` и `api-token` 0600,
  проверяет склад; `migrate` применяет `server/schema/conn.sql`, если он есть.
- `scripts/install.sh` — ветка Darwin/Linux, `--dry-run`, `--prefix`, `--profile`,
  атомарная раскладка `app-v<версия>` + симлинк, откат на предыдущую версию.
- Два LaunchAgent (`server/launchd/*.plist.in`) с обёртками, которые считают 503
  живой службой, а занятый порт — «уже запущено»; `scripts/uninstall.sh`.
- CI-матрица `ubuntu-latest` + `macos-14`, `plutil -lint` только на macOS.
- `docs/CONFIG.md` — ОС, пути, порты, переменные, миграция установки.

### Changed
- Импорты `psycopg2`, `cryptography`, `yaml` — ленивые: `import connctl` работает без
  них, а отсутствие зависимости печатает одну строку вместо traceback.
- `server/conn-api.service` стал шаблоном с плейсхолдерами; рендер проверяется до
  перезапуска службы.
- `scripts/verify.sh` шлёт `x-conn-token`, разбирает `providers` как список, не требует node.
- README/AGENTS/OPERATIONS: убраны команды, которых нет (`export/import/logs/stats/set`),
  `server/venv` → `$CONN_HOME/venv`, порт MCP 8090, профиль `desktop` на macOS.

### Fixed
- `send_action` коды MAX, `--purge` не может удалить `~/.dsh`, откат plist на macOS.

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
