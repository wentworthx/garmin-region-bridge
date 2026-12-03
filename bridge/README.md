# Garmin Region Bridge

把 Garmin 国区（garmin.cn）账号下的运动记录搬运到国际区（garmin.com）的命令行工具，
包含批量/增量同步、launchd 常驻服务、本地 SQLite 数据层、REST API、健康指标只读探测
和分析脚本。配套的 Expo 客户端在仓库根目录的 `app/`。

> 只应用于搬运自己账号下的数据，并遵守 Garmin 服务条款。批量操作前先 dry-run，
> 控制请求频率；遇到 429/401 时停止，不要连续重试。

## 功能

- 国区 / 国际区分别登录，token 持久化并收紧权限。
- 列出国区活动，检查开始时间等字段是否可解析。
- 单条 `verify`：下载原始 FIT、上传国际区、回读并逐字段比对。
- 批量 `sync`：SQLite 去重、增量窗口、失败重试、活动间限速、JSON 报告。
- launchd 常驻服务：每日定时同步、单实例锁、暂停/恢复、状态文件。
- 本地数据层：活动、圈、记录点、每日健康指标的 SQLite 缓存。
- REST API：只读查询、同步状态/一致性、调度读写、手动触发同步。
- 健康指标只读探测，以及双向同步设计 / `bidir-plan` dry-run（默认不启用）。
- 分析报告（自包含 HTML）、CSV 导出、Jupyter Notebook 模板。
- 备份/恢复脚本（在线备份 SQLite，恢复默认只解压到 staging）。

## 仓库结构

```
bridge/       Python CLI、API、launchd 服务、数据层、分析脚本
app/          Expo（React Native）客户端
docs/         备份/恢复安全说明、双向同步设计、迁移说明
scripts/      backup.sh / restore.sh
```

## 安全与凭据

- 邮箱、密码、MFA 验证码只在**本机终端交互输入**；密码和 MFA 使用 `getpass`，不回显。
- 代码和仓库里不写任何凭据；CLI 也不接受密码参数，避免进入 shell history。
- 登录 token 落盘到 `~/.garmin-bridge/{cn,intl}.json`：
  - 目录 `0700`，文件 `0600`；
  - 使用 `garminconnect` 自带的安全写入（临时文件 + 原子替换 + 拒绝符号链接）；
  - CLI 在读取/写入前后再次收紧权限，并在 `doctor` 中检查。
- FIT 文件写到 `~/.garmin-bridge/artifacts/`，权限 `0600`，包含原始 GPS/设备数据，
  请勿公开分享。
- 验证报告写到 `reports/`，权限 `0600`；报告会把 `deviceId`、FIT 序列号和 GPS 位置
  替换为 `[hidden]`，但仍包含活动摘要，分享前请自行检查。
- 同步状态库 `~/.garmin-bridge/sync.sqlite3` 权限 `0600`，只存活动 ID、时间、类型、
  距离、时长、心率、状态和错误，不存 token、GPS、设备序列号。
- 数据层 `~/.garmin-bridge/garmin.db` 权限 `0600`，包含 GPS/records，仅供本地 API
  在 Bearer 鉴权后读取。
- API token `~/.garmin-bridge/api-token` 权限 `0600`。API 默认只监听 `127.0.0.1`，
  所有数据端点都需要 Bearer，不允许匿名。
- 服务日志 `~/.garmin-bridge/logs/*.log` 权限 `0600`，5 MB × 5 轮转。
- 不要把 token 文件放进 iCloud/Dropbox 等同步目录，也不要贴到聊天里。
- 默认目录是 `~/.garmin-bridge`；需要多账号时，可用全局参数
  `--token-dir <目录>`（放在子命令前）或环境变量 `GARMIN_BRIDGE_HOME` 分开。
- 已有 token 失效时，`login` **不会自动重登**；确认后再用 `--force` 显式重登一次。
  遇到 429/427/401 会停止，不自动重试。

## 环境要求

- macOS（launchd 服务、通知、防火墙相关脚本按 macOS 编写；CLI 本身可跨平台运行）。
- Python **3.12+**（`garminconnect 0.3.21` 要求 `>=3.12`），推荐 3.13。
- [uv](https://docs.astral.sh/uv/)：安装脚本把它作为**前置依赖**，用于创建 venv 和安装依赖。
- Node.js **22.13+**：仅 `app/` 需要，详见 [app/README.md](../app/README.md)。

## 安装

```bash
cd bridge
uv venv .venv --python 3.13
source .venv/bin/activate
uv pip install -r requirements.txt
python garmin_bridge.py doctor
```

`doctor` 只做本地检查，不联网、不读取 token 内容，会显示依赖版本、token 权限和两个区的端点。

## 运行

### 1. 分别登录两个区

```bash
python garmin_bridge.py login --region cn
python garmin_bridge.py login --region intl
```

- 会提示输入对应区的 Garmin 邮箱/手机号和密码。
- 如触发 MFA，会提示输入验证码（不回显）；推送式确认则在手机上确认。
- 登录成功后 token 写入 `~/.garmin-bridge/cn.json` / `intl.json`。
- 已保存 token 仍有效时不会重复登录。

### 2. 查看国区活动

```bash
python garmin_bridge.py list --region cn --days 30
python garmin_bridge.py list --region cn --days 30 --type running
```

### 3. 诊断活动字段（可选，只读）

```bash
python garmin_bridge.py inspect --days 30 --limit 5
python garmin_bridge.py inspect --days 30 --type running --limit 1 --details
python garmin_bridge.py inspect --activity-id <ACTIVITY_ID> --details
```

`inspect` 只打印键名、类型和时间字段是否有值，并显示最终采用的开始时间来源；
不会下载 FIT、不会上传，也不会打印 GPS 轨迹或设备序列号。

### 4. 先 dry-run（不上传）

```bash
python garmin_bridge.py verify --days 30 --type running --dry-run \
  --report ./reports/dry-run.json
```

dry-run 会完成双区会话恢复、国区列表、国际区去重、下载并解析 FIT，但**不会上传**。
如果列表项缺开始时间，会回退到活动详情、`startTimeLocal` + 活动时区、
`endTimeGMT - duration`，仍缺时间则跳过并选下一条。

### 5. 正式验证一条（会上传）

```bash
python garmin_bridge.py verify --days 30 --type running \
  --report ./reports/verify.json
```

默认选国区最近一条活动；也可以指定 `--activity-id <ACTIVITY_ID>` 或 `--type running`。
CLI 只会选一条、只上传一次。如果国际区已存在开始时间相近的活动（默认 ±180 秒），
会跳过上传并比对已有记录。

开始时间解析顺序：

1. `beginTimestamp` / `startTimeMillis`；
2. `startTimeGMT` / `startTimeUTC`；
3. 带显式 offset 的 `startTime`；
4. `startTimeLocal` + 活动 `timeZoneUnitDTO.timeZone` / 账号时区 / 系统时区；
5. `endTimeGMT` 或 `endTimeLocal` 减去 `duration`；
6. 仍无法解析则跳过该活动，继续选下一条。

国区活动详情的时间字段在 `summaryDTO` 下，CLI 会先把详情摊平再合并，列表项已有的时间优先。

### 6. 批量/增量同步

```bash
# 小批量 dry-run，不上传
python garmin_bridge.py sync --days 30 --full --type running --limit 3 \
  --dry-run --delay 1 --report ./reports/sync-dryrun.json

# 小批量真实上传
python garmin_bridge.py sync --days 30 --full --type running --limit 3 \
  --delay 3 --report ./reports/sync-batch3.json

# 完整窗口（所有类型）
python garmin_bridge.py sync --days 30 --full --delay 5 \
  --report ./reports/sync-full.json

# 增量窗口：从上次完成窗口的 window_to-1 天开始
python garmin_bridge.py sync --days 30 --delay 0 \
  --report ./reports/sync-incremental.json
```

参数：

| 参数 | 说明 |
|---|---|
| `--days` | 回看天数，默认 30 |
| `--from` / `--to` | 显式窗口（YYYY-MM-DD），覆盖 `--days` 的边界 |
| `--type` | 精确 `typeKey` 过滤，例如 `running` |
| `--limit` | 最多处理多少条候选；0 表示不限制 |
| `--dry-run` | 只预览，不上传、不写活动状态 |
| `--full` | 忽略上次完成窗口，按 `--days/--from/--to` 完整拉取 |
| `--delay` | 活动之间的延迟秒数，默认 3 |
| `--retries` | 单条非风控失败的立即重试次数，默认 1 |
| `--max-attempts` | 单条累计最大尝试次数，默认 3 |
| `--retry-failed` | 重置候选失败次数并重试 |
| `--report` | 批量 JSON 报告路径 |

SQLite：

- 数据库：`~/.garmin-bridge/sync.sqlite3`，目录 `0700`、文件 `0600`。
- `activity_sync`：国区活动 ID、国际区活动 ID、开始时间、类型、名称、距离、时长、
  平均心率、状态（`pending/uploaded/skipped/failed/unconfirmed`）、尝试次数、
  最后错误、`last_sync_at`、最后报告路径。
- `sync_runs`：每次运行的窗口、是否 dry-run、候选/上传/跳过/失败/重试数、
  停止原因和批量报告路径。
- 已 `uploaded`/`skipped` 的活动直接跳过，不再调用国际区上传。
- 失败活动下次运行会重试；达到 `--max-attempts` 后跳过，除非 `--retry-failed`。
- 429/427、401/403、Cloudflare 403 会立即停止整批，不自动重试。
- 其他单条错误会按 `--retries` 延迟重试；最终失败只记录，不中断整批。
- 活动之间按 `--delay` 限速；纯 DB 跳过不产生 API 调用，也不等待。

## 判定标准

核心字段必须一致；元数据差异只记为 WARN：

| 字段 | 来源 | 容差 | 失败含义 |
|---|---|---|---|
| 开始时间 UTC | 国区摘要 / FIT / 国际区回读 | 1 秒 | 不是同一条记录或时区处理错误 |
| 距离 | 同上 | `max(10 m, 0.5%)` | 距离丢失或被重算 |
| 时长 | 同上 | 2 秒 | 时长丢失或被重算 |
| 平均心率 | 同上 | 1 bpm | 心率字段丢失或不一致 |
| 最大心率 | 同上 | 1 bpm | 仅 WARN |
| 卡路里 | 同上 | `max(10 kcal, 5%)` | 仅 WARN |

去重使用 UTC 开始时间，默认容差 180 秒；可用 `--dedupe-tolerance` 调整。

元数据（活动名称、设备名称、本地时间显示）允许不同：

- 活动名称不随 FIT 搬运，国际区可能按位置/类型重新生成；
- 设备名称取决于国际区是否能识别 FIT 中的设备，区域设备目录可能不同；
- 本地时间可能按账号时区或设备时区重算；
- 活动 ID 必然变化。

## 输出与报告

终端会打印选中的国区活动、去重命中情况、FIT 字节数/record/lap 数、上传响应、
回读活动 ID、三列字段比对表和总体 PASS/WARN/FAIL。

单个 `verify` 报告默认写到 `~/.garmin-bridge/reports/verify-*.json`，`sync` 默认写到
`~/.garmin-bridge/reports/sync-*.json`，也可用 `--report` 指定。
报告里的 `mode` 可能是 `dry-run`、`dedupe-skip`、`duplicate-409`、`uploaded`、
`uploaded-unconfirmed` 或 `uploaded-verified`。

报告会隐藏 `deviceId`、FIT `serial_number` 和 GPS 位置字段（替换为 `[hidden]`）。

退出码：`0` 成功/去重跳过/dry-run/WARN；`1` 有失败或未确认；`2` 用法错误；
`3` 认证问题；`4` 风控/限流；`5` 其他错误。

## 接口与字段

| 步骤 | 接口 | 说明 |
|---|---|---|
| 国区列表 | `GET https://connectapi.garmin.cn/activitylist-service/activities/search/activities` | `startDate`/`endDate`/`start`/`limit`，返回活动摘要 |
| 国区详情 | `GET https://connectapi.garmin.cn/activity-service/activity/{activityId}` | 活动摘要及基础 splits |
| 国区原始 FIT | `GET https://connectapi.garmin.cn/download-service/files/activity/{activityId}` | 返回 ZIP，内含原始 `.fit` |
| 国际区列表 | `GET https://connectapi.garmin.com/activitylist-service/activities/search/activities` | 用于上传前去重和回读 |
| 国际区上传 | `POST https://connectapi.garmin.com/upload-service/upload` | multipart `file`，返回 `detailedImportResult` |
| 国际区回读 | `GET https://connectapi.garmin.com/activity-service/activity/{activityId}` | 校验开始时间、距离、时长、心率等 |

国区详情结构不同：顶层是 `activityId`/`activityName`/`activityTypeDTO`/
`metadataDTO`/`summaryDTO`/`timeZoneUnitDTO`，开始时间、距离、时长、心率在
`summaryDTO` 下；设备信息在 `metadataDTO.deviceMetaDataDTO` 下（CLI 只展示是否一致，
不打印 `deviceId`/序列号）。CLI 会先摊平再合并，列表时间优先。

FIT session 通常可拿到：`start_time`、`total_elapsed_time`、`total_timer_time`、
`total_distance`、`avg_heart_rate`、`max_heart_rate`、`total_calories`、`sport`、
`sub_sport`；此外还能读到 `file_id`、lap 数和 record 数。报告会隐藏 GPS 位置和设备序列号。

## 预期元数据差异

原始 FIT 上传能保留轨迹、圈/分段、心率等记录级数据，但以下内容不在 FIT 中或不会按原样搬运：

- 活动 ID（必然变化）；
- 活动名称（可能被国际区重命名）；
- 装备（gear）、描述、感受/感知用力；
- PR、徽章、挑战、社交数据；
- 训练状态、恢复时间等账号级派生数据；
- 设备类型/版本映射（区域设备目录可能不同）；
- 本地时间显示（可能按账号时区重算）。

健康/HRV、睡眠、体重等不是运动 FIT 的内容，不在运动记录搬运范围内；健康指标只做只读探测。

## 风控与失败处理

- CLI 在 HTTP 层设置 `retry_attempts=0`，登录/上传失败不会自动重试。
- 429/427：立即停止，建议至少等待 15–30 分钟，期间不要反复登录。
- 401/403：检查邮箱、密码、MFA 或账号状态；不要连续重试。
- 上传返回 409/duplicate：先按开始时间重新查找已有活动，找到则按已有活动比对；
  找不到则停止，避免重复上传。
- 登录走本机网络；如果 Garmin 对当前 IP 返回 Cloudflare 挑战，记录错误后稍后再试，
  不要连续触发。
- 上传成功但轮询超时未回读到：停止并提示先在国际区 App/网页确认，避免立即重传。
- 上传走 Garmin 标准 upload 接口；如果国际区账号绑定了 Strava 等第三方，
  可能触发一次第三方同步。建议先在测试账号或断开第三方的账号上跑。

## launchd 常驻同步服务

- 默认 LaunchAgent 标签：`com.garmin-region-bridge.sync`
  （可用 `GARMIN_BRIDGE_SYNC_LABEL` 覆盖）。
- 运行方式：默认每天 12:00（`Asia/Shanghai`）增量同步；开关和时间可用
  `GET/PUT /api/v1/sync/schedule` 调整，也写入 `~/.garmin-bridge/schedule.json`。
- 单实例锁 `~/.garmin-bridge/sync.lock`。
- 运行时目录：`~/Library/Application Support/garmin-region-bridge-runtime`
  （可用 `GARMIN_BRIDGE_RUNTIME` 覆盖），避开 macOS TCC 对 `~/Documents`
  后台进程的限制。
- 日志：`~/.garmin-bridge/logs/service.log`，5 MB × 5 轮转。
- 状态：`~/.garmin-bridge/service-status.json`。
- 告警：失败/暂停时 `osascript` 本机通知。
- token 失效或 429/Cloudflare：写 `service-paused.json`，后续定时任务跳过，
  避免反复请求。
- 断点续跑：SQLite + 下次增量窗口；同步成功后自动执行数据层 ingest。

```bash
./service/install.sh      # 安装/更新运行时并重载 LaunchAgent（需要 uv）
./service/status.sh       # launchctl + 状态 + 日志
./service/run-once.sh     # 手动跑一次 runner
./service/resume.sh       # 重新登录后清除暂停标记并触发
./service/uninstall.sh    # 卸载 LaunchAgent，保留数据/token
```

源码改动后需重新运行 `service/install.sh` 同步运行时副本。

## 数据层 / REST API

数据层：

- `~/.garmin-bridge/garmin.db`（`0600`）：`activities`、`laps`、`records`、
  `daily_metrics`。
- 灌入命令：`python garmin_data.py ingest`；查看：`python garmin_data.py stats`。
- 每次 `sync` 成功后自动 ingest；service runner 也会刷新。
- 未变化 FIT 只更新元数据，不重复解析；API 手动触发的 sync 同样会自动刷新数据层。

API：

```bash
./api/install.sh     # 安装/更新 API LaunchAgent（默认 127.0.0.1:8765）
./api/status.sh      # launchctl + /health + LAN IP + 日志
./api/curl.sh /health
./api/uninstall.sh
```

- 默认标签：`com.garmin-region-bridge.api`（可用 `GARMIN_BRIDGE_API_LABEL` 覆盖）。
- 鉴权：所有数据端点要求 `Authorization: Bearer $(cat ~/.garmin-bridge/api-token)`；
  token 文件 `0600`，脚本不会打印内容。
- **默认只监听 `127.0.0.1`**。需要手机/局域网访问时，显式使用 `--lan`
  （等价于绑定所有网卡），或通过 `GARMIN_BRIDGE_API_HOST` 指定监听地址：
  ```bash
  python garmin_api.py --lan
  GARMIN_BRIDGE_API_HOST=0.0.0.0 ./api/install.sh
  ```
  仅在可信局域网使用；公网访问必须加 TLS/反向代理。
- CORS 默认关闭。需要浏览器跨域时，显式列出允许的 Origin（可重复）：
  ```bash
  python garmin_api.py --cors-origin http://localhost:8081
  GARMIN_BRIDGE_CORS_ORIGINS=http://localhost:8081 ./api/install.sh
  ```
  不接受 `*`。
- OpenAPI：`http://127.0.0.1:8765/openapi.json`，契约文件 `openapi.json`。
- 端点：
  - `GET /health`
  - `GET /api/v1/activities?from=&to=&type=&limit=&offset=`
  - `GET /api/v1/activities/{id}`（含 laps）
  - `GET /api/v1/activities/{id}/laps`
  - `GET /api/v1/activities/{id}/records?limit=&offset=`
  - `GET /api/v1/stats/summary?from=&to=&type=`
  - `GET /api/v1/daily-metrics?from=&to=&metric=`
  - `GET /api/v1/sync/status`（含当前调度与一致性摘要）
  - `GET /api/v1/sync/runs`
  - `GET /api/v1/sync/consistency`
  - `GET /api/v1/sync/schedule`
  - `PUT /api/v1/sync/schedule`（部分更新并安全重载 LaunchAgent；失败回滚）
  - `POST /api/v1/sync`（异步触发；`from`/`to` 优先于 `days`，`full` 可选；
    `dry_run` 只预览不上传；已有 sync 时 409）

## 分析、CSV 与备份

```bash
python analyze.py report --days 30 --output reports/analysis-30d.html
python analyze.py export --days 30 --output exports
jupyter notebook notebooks/garmin_analysis.ipynb

# 在仓库根目录执行
./scripts/backup.sh
./scripts/restore.sh ~/.garmin-bridge/backups/garmin-bridge-backup-*.tar.gz
```

- 分析只读 `sync.sqlite3` + `garmin.db`（`mode=ro`），不修改同步/API 服务。
- HTML 自包含（内联 CSS/SVG，无外部脚本/图片/字体）。
- 备份使用 SQLite online backup，包含两个 DB、token、api-token、LaunchAgent plist。
- 归档默认 `~/.garmin-bridge/backups/`，目录 0700、文件 0600。
- 恢复默认只解压到 staging，校验 SHA-256 + `integrity_check`，不改运行中的服务。
- 备份/token/健康/GPS 数据必须加密保存；公网 API 必须 TLS/反向代理。
- 详细安全说明：[docs/backup-restore-security.md](../docs/backup-restore-security.md)。

## 已知限制

- 只处理带原始 FIT 的活动；手动创建的活动可能没有 FIT。
- 国区活动详情使用 `summaryDTO/activityTypeDTO/metadataDTO` 嵌套结构，CLI 会摊平；
  如果 Garmin 改字段，先用 `inspect` 看实际键名和类型。
- 国区 `get_user_timezone()` 可能返回空；此时优先用活动详情里的
  `timeZoneUnitDTO.timeZone`，再退回账号/系统时区。
- 缺开始时间的活动会被跳过；不会整体失败，也不会下载/上传它。
- 上传接口可能不返回可解析的活动 ID；CLI 会按开始时间回读，找到后继续比对。
- 批量为了速度使用国区列表项；设备元数据可能只在回读详情一侧，此时记 WARN。
- 默认增量窗口从上次**完成**的非 dry-run 运行 `window_to - 1 天` 开始；
  要完整复查请加 `--full`。
- SQLite 是去重依据；删除数据库或手动改状态会导致重新走 API 去重，
  但不会自动删除国际区活动。
- 同一 DB 上不要同时启动两个 `sync`（服务模式有单实例锁，手动 CLI 没有）。
- 多 session 的 multisport FIT 只取第一个 session 作为 FIT 侧参考。
- 服务模式运行时代码/venv 在 `~/Library/Application Support/garmin-region-bridge-runtime`；
  修改源码后要重跑 `service/install.sh`（以及 `api/install.sh`）。
- launchd 是定时任务，不是单进程常驻循环；关机期间错过的触发不会补跑。
- API 默认 HTTP + Bearer，没有 TLS，不建议暴露到公网。
- 分析数据、CSV、Notebook 含健康/活动数据，请勿公开分享。
- 双向同步只有设计和 `bidir-plan` 只读 dry-run，反向写入未启用。
- Garmin 接口和风控策略可能变化；如果 `garminconnect` 升级后字段/登录流程变化，
  需要重新跑 dry-run。

## 许可

MIT，见仓库根目录 [LICENSE](../LICENSE)。
