# Правила для агента: dsh-myConnects

Продукт: реестр подключений к внешним сервисам для агента DSH. Среда: Ubuntu
22.04/24.04 или macOS 13+, DSH web или desktop, Python 3.12+. Порядок шагов —
«Стандарт оформления репозиториев» §6 (документ воркспейса проекта). Шаг
пропускается только с пометкой «не применимо, потому что …».

Тред-наставник: не применимо, потому что продукт не создаёт собственный тред; он
работает службой и панелью в уже существующем треде DSH.

## 1. Проверка соответствия

| Что | Команда | Ожидается |
|---|---|---|
| ОС | `lsb_release -ds` (Linux) или `sw_vers -productVersion` (macOS) | Ubuntu 22.04/24.04 или macOS 13+ |
| DSH | `dsh --version` | ≥ 0.2.2-rc.5 |
| Python | `python3 -V` | 3.12+ |
| Служба уже стоит | `curl -s -o /dev/null -w '%{http_code}\n' -H "x-conn-token: $(cat ~/.dsh/conn/api-token)" http://127.0.0.1:8010/health` | `200`, либо отказ соединения (тогда ставим) |
| Порт API свободен | `ss -ltnp \| grep 8010` (Linux) или `lsof -nP -iTCP:8010 -sTCP:LISTEN` | пусто или наш процесс |
| Порт MCP свободен | `ss -ltnp \| grep 8090` или `lsof -nP -iTCP:8090 -sTCP:LISTEN` | пусто или наш процесс |
| Склад | `python3 server/connctl.py providers` | список провайдеров; пусто — не применена схема |

Не сошёлся любой пункт → **стоп**, назвать пункт и что ожидалось. Если `/health`
уже отвечает `200`, служба установлена: второй экземпляр на том же порту не
запускать.

## 2. Портирование

- Другая ОС: Linux ставит `~/.config/systemd/user/dsh-conn{,-mcp}.service`,
  macOS — `~/Library/LaunchAgents/ru.local.dsh-conn-{api,mcp}.plist`. Оба варианта
  ставит `scripts/install.sh`; отдельного файла править не нужно.
- Другой вид DSH: имя профиля в `dsh plugin --profile <web|desktop> add …`;
  маршруты панели живут на хосте DSH, поэтому клиентский плагин подхватывается
  перезапуском хоста, а не перезагрузкой страницы.
- Проверено: Ubuntu 22.04/24.04 и macOS 13+. Не проверено: Windows, другие
  версии macOS — считать неизвестным.

## 3. Установка

```bash
git clone https://github.com/ShelMX/dsh-myConnects.git
cd dsh-myConnects
python3 server/connctl.py init          # ~/.dsh/conn, master.key, api-token, select 1
python3 server/connctl.py migrate       # server/schema/conn.sql + server/sql/*.sql
./scripts/install.sh                    # venv, зависимости, unit/LaunchAgent
./scripts/verify.sh                     # health, провайдеры, одна живая проверка
dsh plugin --profile web add ./panel/connectors-panel
```

Для desktop-профиля последняя команда:
`dsh plugin --profile desktop add ./panel/connectors-panel`. Перезапуск хоста
DSH — только через гейт `bash scripts/restart_gate.sh` (в воркспейсе проекта);
перезагрузка страницы не заменяет его.

Проверка: `./scripts/verify.sh` печатает `health ok`, число провайдеров и
результат одной проверки; в боковой панели DSH появляется «Подключения».

## 4. Зависимости

`scripts/install.sh` создаёт `$CONN_HOME/venv` (по умолчанию `~/.dsh/conn/venv`)
с `cryptography` и `PyYAML`, а `psycopg2-binary` — только для
`CONN_STORE=postgres`. Node не нужен: панель — plain ESM.

Проверка после установки:

```bash
"$CONN_HOME/venv/bin/python" -c 'import cryptography, yaml; print("deps ok")'
"$CONN_HOME/venv/bin/python" -c 'import psycopg2; print("pg ok")'   # только postgres
```

## 5. Настройка

1. Значения вводятся в `~/.dsh/conn/conn.json` (порты, склад, `caBundle`, `relay`)
   или переменными `CONN_*`; секреты — через `connctl.py secret`, не в файле.
   Полный список — `docs/CONFIG.md`.
2. Проверка успеха: `./scripts/verify.sh` → `health ok`, `checks: … ok` при
   наличии подключения; `python3 server/connctl.py show <ref>` печатает имена
   полей и состояние, не значения.
3. Откат настройки: вернуть прежний `conn.json` из копии и перезапустить службу;
   удалить подключение — `python3 server/connctl.py rm <ref>`.

## 6. Обновление и откат

- Обновление: `git pull --ff-only`; `python3 server/connctl.py migrate`
  (схема и идемпотентные миграции, включая `origin`/`consumed_at`); перезапуск
  обеих служб — `systemctl --user restart dsh-conn.service dsh-conn-mcp.service`
  (Linux) или `launchctl kickstart -k gui/$(id -u)/ru.local.dsh-conn-api` и
  `…-mcp` (macOS); затем `./scripts/verify.sh`.
- Откат: `git checkout <прежний тег>`, те же `migrate` и перезапуск, затем
  `./scripts/verify.sh`. Миграции только расширяют схему; откат кода данные не удаляет.

## 7. Правила поведения

- Секреты не читаются и не печатаются: значения вводит человек; CLI показывает
  имена полей и состояние.
- В треде агента операция вызывается **инструментом**, а не `connctl.py` в bash;
  CLI — для установки, миграций и человеческого согласования.
- Не подтверждать необратимую операцию «за владельца»: после
  `approval_required` показать id и ждать решения человека.
- Не включать `CONN_MCP_EXPOSE=all` без необходимости и не открывать `8010`/`8090`
  наружу: внешний доступ настраивает владелец.
- Перезапуск DSH — только через гейт `scripts/restart_gate.sh`; отказ гейта
  разбирается, а не обходится.
- Порядок обновления: `migrate`, перезапуск коннектора (обе службы), затем DSH.
- Живой профиль `~/.dsh/profiles/**` вручную не правится.
- **Правки одного рабочего дня выходят одним выпуском.** Номер поднимается один
  раз после приёмки владельцем; «поправил текст» и «переставил файл» дают строку
  в `[Unreleased]`, а не новый выпуск.

## 8. Что нельзя менять

- Живой профиль DSH, чужие файлы и чужие подключения.
- Схему БД без миграции: изменения только через `server/sql/*.sql`.
- Публичные контракты: имена операций и инструментов, форму ответа, коды ошибок.
- Формулировку задачи, чтобы она сошлась с кодом.
- Секреты и их значения; файл `master.key` не копируется в репозиторий и в чат.

Проверено: Ubuntu 24.04 и macOS 13+, 2026-12-10 — команды проверок и установки
выполнены на рабочих машинах. Установка с нуля на чистой машине в этом выпуске
не прогонялась: считать этот пункт не подтверждённым до отдельного прогона.
