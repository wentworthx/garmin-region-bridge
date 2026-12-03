# Garmin Region Bridge (Unofficial)

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
![Platform: macOS](https://img.shields.io/badge/Platform-macOS-lightgrey.svg)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-blue.svg)](https://www.python.org/downloads/)
[![Expo SDK 58](https://img.shields.io/badge/Expo_SDK-58-000020.svg)](https://expo.dev/)

把 Garmin 国区（CN）账号里的运动记录同步到国际区（INTL），再由你自己在 Garmin INTL
侧开启的账号级同步进入 Strava。工具只负责 **CN → INTL 的 FIT 搬运**，不直接调用
Strava API。

> **English summary:** An unofficial, macOS-first tool that copies your own Garmin CN
> activities to Garmin INTL as original FIT files. Enable Garmin INTL's own Strava
> connection if you want those activities in Strava. Not affiliated with Garmin or
> Strava. Use at your own risk.

> [!WARNING]
> 本项目使用非官方 Garmin 接口，可能违反 Garmin 的服务条款，存在账号被限流、限制或
> 封禁的风险。请只处理**本人账号**，先 dry-run，控制频率，并自行承担使用风险。

## 项目简介

Garmin 国区账号和国际区账号是两套独立数据。很多用户在国内使用 Garmin CN 记录运动，
但 Strava 等第三方服务通常连接 Garmin INTL。本项目的初衷是：

1. 从 Garmin CN 下载本人活动的原始 FIT；
2. 把 FIT 上传到本人 Garmin INTL 账号；
3. 由用户在 Garmin INTL 侧自行绑定 Strava，让 INTL 的账号级同步把活动带到 Strava。

本项目不绕过 Garmin 登录、不共享账号、不代理他人数据，也不提供 Strava 写入功能。

## 架构

```mermaid
flowchart LR
    subgraph Garmin
        CN["Garmin CN<br/>connectapi.garmin.cn"]
        INTL["Garmin INTL<br/>connectapi.garmin.com"]
    end

    CLI["bridge CLI<br/>Python 3.12+ / 3.13"]
    DB[("本地 SQLite<br/>sync.sqlite3 / garmin.db")]
    API["本地 REST API<br/>127.0.0.1:8765"]
    APP["Expo Go<br/>iPhone / iPad"]
    STRAVA["Strava"]

    CN -->|"活动列表 / FIT 下载"| CLI
    CLI -->|"FIT 上传"| INTL
    CLI <--> DB
    DB --> API
    API <--> APP
    INTL -.->|"账号级同步（用户自行开启）"| STRAVA
```

- **Garmin CN / Garmin INTL**：两个独立区域账号，登录 token 只保存在本机。
- **bridge CLI**：列活动、下载 FIT、去重、上传、回读校验、写 SQLite。
- **本地 SQLite**：`sync.sqlite3` 保存同步状态，`garmin.db` 保存本地数据层。
- **本地 REST API**：默认只监听 `127.0.0.1`，Bearer 鉴权。
- **Expo Go**：可选客户端，通过局域网访问 API。
- **Strava**：不在本工具的直接数据流中，由 Garmin INTL 的账号级集成负责。

## 数据流

```mermaid
sequenceDiagram
    autonumber
    participant User as 用户
    participant CLI as bridge CLI
    participant CN as Garmin CN
    participant DB as 本地 SQLite
    participant INTL as Garmin INTL
    participant API as 本地 REST API
    participant App as Expo Go
    participant Strava as Strava

    User->>CLI: 登录 CN / INTL
    CLI->>CN: 拉取活动列表
    CN-->>CLI: 活动摘要
    CLI->>CN: 下载原始 FIT
    CN-->>CLI: FIT 文件
    CLI->>DB: 写入同步状态 / 解析结果
    CLI->>INTL: 上传 FIT
    INTL-->>CLI: 回读活动 ID
    CLI->>DB: 记录上传结果
    App->>API: Bearer 鉴权请求
    API->>DB: 只读查询
    DB-->>API: 活动 / 指标数据
    API-->>App: JSON
    INTL-->>Strava: 账号级同步（用户自行开启）
```

## 功能

- 国区 / 国际区分别登录，token 落盘权限 `0600`，不会写入仓库。
- 国区活动列表、字段检查、单条 FIT 验证。
- 批量 / 增量同步：SQLite 去重、失败重试、活动间限速、JSON 报告。
- 上传前按开始时间去重，上传后回读并比对距离、时长、心率等核心字段。
- launchd 常驻服务：每日定时同步、单实例锁、暂停 / 恢复、状态文件。
- 本地 REST API + OpenAPI：活动、圈、记录点、每日指标、同步状态、调度管理。
- 本地数据层：`garmin.db` 缓存活动、圈、记录点和每日健康指标。
- 分析报告、CSV 导出、Jupyter Notebook 模板。
- 备份 / 恢复脚本（SQLite 在线备份，恢复默认只解压到 staging）。
- Expo Go 客户端：概览、活动、活动详情、同步、设置。
- 健康指标只读探测与双向同步设计 / `bidir-plan` dry-run（默认不启用）。

## 仓库结构

| 路径 | 内容 |
|---|---|
| [bridge/](bridge/README.md) | Python CLI、REST API、launchd 服务、数据层、分析脚本 |
| [app/](app/README.md) | Expo（React Native）客户端 |
| [docs/](docs/) | 备份/恢复安全说明、双向同步设计、迁移说明 |
| [docs/images/](docs/images/README.md) | 截图与脱敏说明 |
| [scripts/](scripts/) | `backup.sh` / `restore.sh` |
| [CONTRIBUTING.md](CONTRIBUTING.md) | 贡献指引 |
| [SECURITY.md](SECURITY.md) | 安全报告流程 |
| [CHANGELOG.md](CHANGELOG.md) | 变更记录 |

## 截图

截图来自作者本人测试数据，已移除活动名称、位置、活动 ID、账号和 token 信息；保留聚合数值与平均心率。

### 概览

![概览页：本周跑量与力量训练汇总](docs/images/overview.png)

概览页展示本周跑量、力量训练汇总和底部导航。

### 活动列表

![活动列表：力量训练记录与平均心率](docs/images/activities.png)

活动列表展示近期力量训练、时长与平均心率，不包含活动名称、地点或活动 ID。

### 同步

![同步页：日期范围、自动同步时间与成功状态](docs/images/sync.png)

同步页展示手动复查的日期范围、15:00 自动同步和成功状态。

### 设置

![设置页：Base URL 已打码且 token 为空](docs/images/settings.jpg)

设置页展示 API 连接配置；Base URL 已打码，Bearer Token 为空。

### 待补充

以下一张仍为占位；拍摄和脱敏要求见
[docs/images/README.md](docs/images/README.md)。

| 页面 | 预留文件 | 状态 |
|---|---|---|
| 活动详情 | `docs/images/activity-detail.png` | 待补充 |

> 截图不得包含活动名称、位置、活动 ID、GPS、账号、token 或局域网 IP；
> 健康数值仅保留已确认可公开的聚合值与平均心率。

## 快速开始

### 前置条件

- macOS（服务脚本使用 launchd；CLI 本身可跨平台运行）。
- [uv](https://docs.astral.sh/uv/)：后端安装的前置依赖。
- Python **3.12+**，推荐 **3.13**。
- Node.js **22.13+**：仅在运行 Expo App 时需要。
- 本人拥有的 Garmin CN 和 Garmin INTL 账号。
- 如需 Strava：在 Garmin INTL 账号中自行绑定 Strava；本项目不处理 Strava 授权。

### 1. 安装后端

```bash
git clone <YOUR_FORK_URL> garmin-region-bridge
cd garmin-region-bridge/bridge
uv venv .venv --python 3.13
source .venv/bin/activate
uv pip install -r requirements.txt
python garmin_bridge.py doctor
```

### 2. 登录两个区

```bash
python garmin_bridge.py login --region cn
python garmin_bridge.py login --region intl
```

密码和 MFA 验证码只在终端交互输入，不会进入 shell history 或仓库。

### 3. 先 dry-run，再正式同步

```bash
# 只预览，不上传
python garmin_bridge.py verify --days 30 --type running --dry-run \
  --report ./reports/dry-run.json

# 小批量真实上传
python garmin_bridge.py sync --days 30 --full --type running --limit 3 \
  --delay 3 --report ./reports/sync-batch.json
```

确认无误后再扩大窗口。遇到 429/401 时停止，不要连续重试。

### 4. 可选：常驻服务与 API

```bash
# 仍在 bridge/ 目录
./service/install.sh

# 默认只监听 127.0.0.1
./api/install.sh

# 手机通过局域网访问时，显式开放监听（仅可信局域网）
GARMIN_BRIDGE_API_HOST=0.0.0.0 ./api/install.sh
```

### 5. 可选：Expo Go App

```bash
cd ../app
npm install
npx expo start --lan
```

用 iPhone / iPad 的 Expo Go 扫码打开。首次连接 API 时允许“本地网络”权限。

### 6. 可选：在 Strava 中查看

在 Garmin INTL 账号的“已连接应用”中绑定 Strava，并让 Garmin INTL 完成账号级同步。
本工具不上传 Strava，也不修改 Strava 侧的隐私或重复记录设置。

## 安全与隐私

- 凭据只在本地交互输入；token 位于 `~/.garmin-bridge/`，目录 `0700`、文件 `0600`。
- 仓库不包含 token、`api-token`、FIT、数据库、日志、报告或真实活动数据。
- API 默认只监听 `127.0.0.1`；局域网访问必须显式使用 `--lan` 或
  `GARMIN_BRIDGE_API_HOST`。
- CORS 默认关闭，只允许显式配置的 Origin，不接受 `*`。
- 报告会隐藏 `deviceId`、FIT 序列号和 GPS 位置，但仍包含活动摘要；分享前请自行检查。
- 安全漏洞请按 [SECURITY.md](SECURITY.md) 私下报告，不要公开粘贴敏感信息。

## 限制与风险

- **非官方接口**：使用 Garmin 网页/移动端同类的非公开接口，接口和字段可能随时变化。
- **服务条款**：自动化访问可能违反 Garmin 的服务条款（ToS）。
- **封号风险**：高频请求、重复登录或批量上传可能导致账号被限流、限制或封禁。
- **仅限本人账号**：不要用于他人账号、共享账号、商业采集或大规模抓取。
- **无关联**：本项目与 Garmin Ltd.、Strava, Inc. 没有任何隶属、授权或背书关系。
- **商标**：Garmin 是 Garmin Ltd. 的商标；Strava 是 Strava, Inc. 的商标。
- 不保证数据完整性、字段一致性或服务可用性；请先 dry-run 并保留自己的备份。
- Strava 同步由 Garmin INTL 的账号级集成完成，本项目不控制其延迟、去重或隐私设置。

> **English risk summary:** This project uses unofficial Garmin endpoints. It may
> violate Garmin's Terms of Service and can lead to rate limits, restrictions, or
> account bans. Use only with your own accounts, at your own risk. There is no
> affiliation with Garmin Ltd. or Strava, Inc. Garmin is a trademark of Garmin Ltd.;
> Strava is a trademark of Strava, Inc.

## 贡献

欢迎提交 issue 和 pull request。请先阅读：

- [CONTRIBUTING.md](CONTRIBUTING.md)
- [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)
- [SECURITY.md](SECURITY.md)
- [CHANGELOG.md](CHANGELOG.md)

提交前请移除 token、真实活动 ID/名称、GPS、心率/HRV/睡眠数值、设备序列号和其他个人信息。

## 许可证

本项目使用 MIT 许可证，见 [LICENSE](LICENSE)。

## English Summary

**What it is.** An unofficial, macOS-first bridge that copies your own Garmin CN
activities to Garmin INTL as original FIT files. If you enable Garmin INTL's own
Strava connection, those activities can then reach Strava through Garmin's
account-level integration. This project never calls the Strava API.

**Quick start.** Install `uv`, Python 3.12+ (3.13 recommended), and Node 22.13+ for
the app. Run `cd bridge && uv venv .venv --python 3.13`, install
`requirements.txt`, log in to both regions, and start with a dry-run before any
upload. See [bridge/README.md](bridge/README.md) and [app/README.md](app/README.md).

**Risk.** Uses non-official Garmin endpoints. May violate Garmin's Terms of Service
and can result in account restrictions or bans. Use only with your own accounts and
at your own risk. Not affiliated with Garmin Ltd. or Strava, Inc. Garmin is a
trademark of Garmin Ltd.; Strava is a trademark of Strava, Inc.

**License.** MIT. See [LICENSE](LICENSE). Contributions are welcome under
[CONTRIBUTING.md](CONTRIBUTING.md) and [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).
