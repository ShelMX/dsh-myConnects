# dsh-myConnects

DSH 智能体对话的所有外部服务的统一注册表：连接属于谁、允许做什么、多久一次、
发生了什么。密钥加密保存在所有者自己的服务器上；智能体申请的是能力，而不是密钥。

[![ci](https://github.com/ShelMX/dsh-myConnects/actions/workflows/ci.yml/badge.svg)](https://github.com/ShelMX/dsh-myConnects/actions/workflows/ci.yml)
[![release](https://img.shields.io/github/v/release/ShelMX/dsh-myConnects)](https://github.com/ShelMX/dsh-myConnects/releases)
[![license](https://img.shields.io/badge/license-MIT%20%2F%20CC%20BY%204.0-blue)](LICENSE)

[Русский](README.md) · [English](README.en.md) · 中文

## 目录

- [状态与支持平台](#状态与支持平台)
- [功能](#功能)
- [示意图](#示意图)
- [安装](#安装)
- [配置](#配置)
- [依赖](#依赖)
- [安全](#安全)
- [开发](#开发)
- [发布](#发布)
- [限制](#限制)
- [许可证](#许可证)

## 状态与支持平台

| 参数 | 值 |
|---|---|
| 状态 | 已由所有者验收，持续开发中 |
| 操作系统 | Ubuntu 22.04 / 24.04，macOS 13+ |
| DSH | ≥ 0.2.2-rc.5，web 和 desktop 配置 |
| 运行时 | Python 3.12+，Node 非必需 |
| 数据 | PostgreSQL 15+，通过 [ShelMX/dsh-mySupabase](https://github.com/ShelMX/dsh-mySupabase) |
| 端口 | `127.0.0.1:8010`（API 与面板）、`127.0.0.1:8090`（MCP） |

## 功能

- **注册表** — 服务商目录（Telegram、MAX、Gmail、Yandex、Brevo、Cloudflare、
  Google Workspace、GitHub），包含字段、访问模式和健康状态。
- **以能力代替密钥** — `connctl.py push --dir <仓库>` 代智能体执行 `git push`：
  令牌仅在这次调用的 remote 地址中临时出现，随后恢复 remote。智能体看不到密钥，
  调用写入日志。
- **操作而非自由调用** — 每个服务商声明智能体可以做什么：`read`、`write` 或
  `irreversible`、参数、服务限额及其核对日期。当前 17 个服务商共声明 69 个操作；
  其中 18 个有执行器，作为智能体工具发布（默认配置隐藏产品自带项后为 13 个）。
- **单一调用路径** — `invoke(conn_ref, op_id, args)` 解析连接、按声明的 schema
  校验参数、应用限额、对不可逆操作请求批准、执行、规范化结果并写一行日志。
- **统一错误形状** — `{"ok": false, "status": "...", "code": "...",
  "error"/"text": "..."}`；MCP 工具还带 `isError: true`。状态：
  `invalid_params`、`approval_required`、`approval_invalid`、`not_found`、
  `error`（`code`：`service`、`not_implemented`、`exception`）和 `unavailable`。
  HTTP 200 携带的服务商错误（如 MAX 的 `success:false`）仍算错误。
- **在请求通道内批准** — 不可逆调用返回 `approval_required` 和批准 id；发起请求的
  通道显示按钮，并通过 `POST /approvals/<id>` 记录决定。决定不等于执行：带
  `approval` 的重复 `invoke` 只在该记录已批准、未过期、未使用且绑定同一连接、
  操作和规范化参数时执行。
- **智能体工具（MCP）** — `127.0.0.1:8090/mcp` 使用 JSON-RPC（`initialize`、
  `tools/list`、`tools/call`）。每个有执行器的操作发布为 `conn_<provider>_<op>`，
  注册表管理为 `connections_*`。完整列表与命名规则见
  [`docs/MCP-TOOLS.md`](docs/MCP-TOOLS.md)。
- **`POST /invoke`** — 同一操作的 HTTP 入口，供不使用 MCP 的通道。
- **`POST /approvals/<id>`** — 通过 HTTP 决定：`decision`（`approve`/`deny`）和
  `via`（谁的声音）。幂等；过期请求返回 `410`。
- **“Подключения” 面板** — DSH 侧边栏中的目录、列表、编辑器、检查、日志和批准。
- **每个服务商的文档与支持** — `docs_url`（智能体阅读的 API 契约）、
  `support_url`（人求助的地址）和 `support_note`（如何用文字提问）；面板显示两个链接。

## 示意图

一次调用的流程（Mermaid 图，GitHub 会渲染成图片）：

```mermaid
flowchart LR
  A[DSH 智能体] -->|MCP 工具 / POST /invoke| B[conn-api]
  B --> C[注册表：连接、操作、限额]
  C -->|不可逆| D[批准请求]
  D -->|人的决定| E[执行]
  C -->|read / write| E
  E --> F[服务商：MAX、Telegram、Gmail、GitHub]
  E --> G[(conn.calls：一行)]
```

未附面板截图：画面会包含所有者的真实连接列表，而伪造的截图比没有更糟。

## 安装

```bash
git clone https://github.com/ShelMX/dsh-myConnects.git
cd dsh-myConnects
./scripts/install.sh            # venv、依赖、unit/LaunchAgent、面板链接
./scripts/verify.sh             # health、服务商、一次真实检查
dsh plugin --profile web add ./panel/connectors-panel   # desktop：--profile desktop
```

DSH 主机的重启必须走它的门禁；刷新页面不足以加载主机路由。完整流程见
[`AGENTS.md`](AGENTS.md)，参数见 [`docs/CONFIG.md`](docs/CONFIG.md)。

## 配置

| 参数 | 默认值 | 含义 |
|---|---|---|
| `CONN_HOME` | `~/.dsh/conn` | 代码、venv、密钥、令牌和 `conn.json` |
| `CONN_DSN` | — | PostgreSQL 连接串；未设置时由 `CONN_DB_*` 拼装 |
| `CONN_DB_USER` | `postgres` | 数据库用户；Supavisor 需租户名，例如 `postgres.tenant` |
| `CONN_API_PORT` | `8010` | HTTP API 与面板端口 |
| `CONN_MCP_PORT` | `8090` | MCP 端口 |
| `CONN_STORE` | `postgres` | 存储；`file` 可接受但未实现 |
| `CONN_MCP_EXPOSE` | `default` | 工具可见性：`default`、`safe`、`all`、`compat`、服务商、`op:<provider>.<op>` |
| `CONN_RELAY_HOST` / `CONN_RELAY_USER` | — | 服务商拒绝从服务器地址上传时使用的中继 |

完整列表、`conn.json` 与存储要求见 [`docs/CONFIG.md`](docs/CONFIG.md)。

## 依赖

| 名称 | 用途 | 链接 | 版本 | 许可证 | 必需性 |
|---|---|---|---|---|---|
| `ShelMX/dsh-mySupabase` | Postgres、`conn.*` schema、迁移 | [仓库](https://github.com/ShelMX/dsh-mySupabase) | — | MIT | `postgres` 存储必需 |
| `psycopg2-binary` | PostgreSQL 驱动 | [PyPI](https://pypi.org/project/psycopg2-binary/) | ≥ 2.9 | LGPL | `CONN_STORE=postgres` 时 |
| `cryptography` | 连接字段的 AES-256-GCM | [PyPI](https://pypi.org/project/cryptography/) | ≥ 41 | Apache-2.0 / BSD | 必需 |
| `PyYAML` | 读取服务商目录 | [PyPI](https://pypi.org/project/PyYAML/) | ≥ 6.0 | MIT | 必需 |
| DSH | 面板宿主与 MCP 客户端 | [仓库](https://github.com/ShelMX/deepseek-harness) | ≥ 0.2.2-rc.5 | MIT | 面板需要 |

## 安全

- 密钥仅以 AES-256-GCM 密文存入数据库（`enc:v1:<key>:<iv>:<tag>:<data>`）；
  密钥文件为 `$CONN_HOME/master.key`（0600），在仓库之外。
- API 与 MCP 只监听 `127.0.0.1`；外部访问由所有者配置。
- MCP 要求 `x-conn-token`，与 `/invoke` 使用同一令牌，来自
  `$CONN_HOME/api-token`（0600）。它是每次安装一个令牌，不是每个客户端一个
  bearer；轮换即替换文件。
- 批准是数据库中的一行，绑定连接、操作和规范化参数；有效一小时，且原子地只消费一次。
- CLI 只打印字段名和状态，不打印密钥值。
- 中继地址和数据库租户是所有者的设置；缺失时代码拒绝，而不是访问别人的主机。
- CI 运行密钥扫描器；命中即构建失败。
- 漏洞请按 [`SECURITY.md`](SECURITY.md) 报告，不要开公开 issue。

## 开发

```bash
python3 -m pytest tests -q                 # 预期：全部通过
python3 scripts/scan_secrets.py .
python3 -m py_compile server/*.py scripts/*.py
node --test tests/*.test.mjs
bash -n scripts/*.sh scripts/launchd/*.sh
python3 scripts/check_docs_commands.py     # README/AGENTS 命令对照 CLI
```

发布门禁是《仓库 оформление 标准》§9 清单（项目工作区文档）和
[`AGENTS.md`](AGENTS.md)。

## 发布

历史在 [`CHANGELOG.md`](CHANGELOG.md)，公开版本在
[Releases](https://github.com/ShelMX/dsh-myConnects/releases)。版本号只存在于
清单、CHANGELOG 和标签中；本 README 不重复它。

## 限制

- 未实现 MAX/Telegram 事件的 webhook 接收：需要公网 HTTPS。
- `CONN_STORE=file` 已声明但未实现；需要 PostgreSQL。
- 已在 Ubuntu 22.04/24.04 和 macOS 13+ 验证；未在 Windows 验证。
- 没有“代替智能体批准”的工具：不可逆操作由人批准。
- 从服务器地址上传 MAX 文件可能需要配置中继。
- 面板需要 DSH 宿主；它没有独立 Web 服务器。

## 许可证

MIT（代码）/ [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)（文档）。
完整文本见 [`LICENSE`](LICENSE)。
