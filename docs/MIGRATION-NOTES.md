# 迁移与仓库关系说明

本文说明公开仓库 `garmin-region-bridge` 与本机现有运行目录之间的关系。
**截至本文编写时，仓库只是源码快照，尚未在本机安装或切换服务。**

## 现状

| 项目 | 位置 / 状态 |
|---|---|
| 公开仓库 | `garmin-region-bridge/`（本文所在仓库） |
| 旧后端工作目录 | `garmin-bridge/`（仍存在，未修改、未移动、未删除） |
| 旧 App 工作目录 | `garmin-app/`（仍存在，未修改、未移动、未删除） |
| 正在运行的同步服务 | 仍由旧目录安装的旧同步 LaunchAgent 提供（旧标签保留在旧目录脚本中，未复制到公开仓库） |
| 正在运行的 API 服务 | 仍由旧目录安装的旧 API LaunchAgent 提供（旧标签保留在旧目录脚本中，未复制到公开仓库） |
| 旧运行时目录 | `~/Library/Application Support/garmin-bridge-runtime` |
| 数据目录 | `~/.garmin-bridge`（token、SQLite、日志、报告） |

新仓库没有执行过 `service/install.sh` 或 `api/install.sh`，没有加载新的 LaunchAgent，
也没有向任何 remote 推送。旧目录和旧服务均未改动。

## 公开仓库中的默认值变化

| 项目 | 旧目录默认值 | 公开仓库默认值 | 覆盖方式 |
|---|---|---|---|
| 同步 LaunchAgent | 旧同步标签（见旧目录） | `com.garmin-region-bridge.sync` | `GARMIN_BRIDGE_SYNC_LABEL` |
| API LaunchAgent | 旧 API 标签（见旧目录） | `com.garmin-region-bridge.api` | `GARMIN_BRIDGE_API_LABEL` |
| 运行时目录 | `~/Library/Application Support/garmin-bridge-runtime` | `~/Library/Application Support/garmin-region-bridge-runtime` | `GARMIN_BRIDGE_RUNTIME` |
| 数据目录 | `~/.garmin-bridge` | `~/.garmin-bridge`（保持不变） | `GARMIN_BRIDGE_HOME` |
| API 监听地址 | `0.0.0.0:8765` | `127.0.0.1:8765` | `--lan`、`--host`、`GARMIN_BRIDGE_API_HOST` |
| API CORS | `Access-Control-Allow-Origin: *` | 默认不发送；仅允许显式列出的 Origin | `--cors-origin`、`GARMIN_BRIDGE_CORS_ORIGINS` |
| Python 依赖安装 | 有 uv 用 uv，否则回退 venv | 明确要求 `uv` | 安装 `uv` 后重试 |
| Python 版本 | 3.13 | 3.13（最低 3.12） | `GARMIN_BRIDGE_PYTHON` |
| Node 版本 | 文档提到 22 | `engines.node >= 22.13.0` | 使用 Node 22.13+ |

数据目录保持不变，意味着 token、`sync.sqlite3`、`garmin.db` 和日志可以直接复用；
但如果新旧服务同时运行，会共用同一把 `sync.lock`、同一套 token 和数据库。不要同时
加载两套 LaunchAgent 执行同步。

## 未复制到公开仓库的内容

以下内容只存在于本机运行目录，不进入公开仓库：

- `.venv/`、`node_modules/`、`dist/`、`.expo/`
- `reports/`、`exports/`、`artifacts/`
- `logs/`、`backups/`
- `*.db`、`*.sqlite3*`、`*.fit`、`*.log`
- `.git/`、`__pycache__/`、`.ruff_cache/`
- token、`api-token`、`schedule.json`、`service-*.json`、`sync.lock`
- 真实活动 ID、活动名称、心率/HRV/睡眠数值等个人数据

两份 README 已改写为通用说明，去掉了本机绝对路径、Homebrew 绝对路径、
真实活动数据和个人 LaunchAgent 标签。

## 从旧目录迁移到新仓库（可选，尚未执行）

如果确认要从旧目录切换到公开仓库，建议按以下顺序操作：

1. 先备份当前状态（旧目录或新仓库的脚本都可以）：
   ```bash
   cd garmin-region-bridge
   ./scripts/backup.sh
   ```
2. 停止旧服务（会短暂中断同步/API）。在旧目录执行它自带的卸载脚本即可，
   不需要在文档里暴露旧标签：
   ```bash
   cd ../garmin-bridge
   ./service/uninstall.sh
   ./api/uninstall.sh
   ```
3. 在新仓库安装依赖并检查：
   ```bash
   cd garmin-region-bridge/bridge
   uv venv .venv --python 3.13
   uv pip install -r requirements.txt
   python garmin_bridge.py doctor
   ```
4. 注意新仓库默认使用新的运行时目录和新的 LaunchAgent 标签。如果要继续复用旧数据，
   保持默认 `GARMIN_BRIDGE_HOME=~/.garmin-bridge` 即可；如果希望完全隔离，可显式设置
   一个新的 `GARMIN_BRIDGE_HOME`，然后重新 `login`。
5. 安装新服务：
   ```bash
   cd garmin-region-bridge/bridge
   ./service/install.sh
   ./api/install.sh
   ```
6. 检查：
   ```bash
   ./service/status.sh
   ./api/status.sh
   ```
7. 确认新服务稳定后，再决定是否清理旧目录和旧运行时。清理前请确保已备份，
   并确认没有回滚需求。

> 手机 App 访问 API 时，默认的 `127.0.0.1` 不够用。需要显式开启局域网监听，
> 例如 `python garmin_api.py --lan`，或在安装时设置
> `GARMIN_BRIDGE_API_HOST=0.0.0.0 ./api/install.sh`。仅在可信局域网使用。

## 已知待确认点

- 是否要把公开仓库默认数据目录也改成 `~/.garmin-region-bridge`。目前保持
  `~/.garmin-bridge`，以兼容已有 token 和数据库。
- 是否为 `app/` 配置正式的应用标识（当前 `app.json` 使用
  `com.example.garminregionbridge` 占位）。
- 是否需要在公开仓库根目录增加一个总览 README（当前项目说明在
  `bridge/README.md` 和 `app/README.md`）。
- 是否要建立 GitHub remote 并推送（当前明确未执行）。
