# 备份、恢复与安全说明

## 备份内容

`scripts/backup.sh` 备份：

- `sync.sqlite3`：同步状态、活动 ID、运行统计
- `garmin.db`：activities/laps/records/daily_metrics（含 GPS 和健康数据）
- `cn.json` / `intl.json`：Garmin 登录 token（可直接访问账号）
- `api-token`：本地 API Bearer token
- `schedule.json`：自动同步开关、每日时间与时区（不含凭据）
- `cn-remote-snapshot.json` / `consistency.json`：CN 远端计数与本地一致性状态
- 两个 LaunchAgent plist
- `service-status.json` / `service-paused.json`

不备份日志，避免体积和额外敏感信息。备份归档默认写到
`~/.garmin-bridge/backups/garmin-bridge-backup-<timestamp>.tar.gz`，目录 `0700`、文件 `0600`。

SQLite 使用 Python `sqlite3.Connection.backup()` 的在线备份 API，不直接 `cp` 正在写入的
数据库；服务运行时也可以执行。

```bash
./scripts/backup.sh
# 或指定目录
./scripts/backup.sh /Volumes/Encrypted/garmin-backups
```

## 恢复

```bash
./scripts/restore.sh ~/.garmin-bridge/backups/garmin-bridge-backup-<timestamp>.tar.gz
```

默认只解压到 `~/.garmin-bridge/restore-<timestamp>/`，校验 SHA-256 和 SQLite
`PRAGMA integrity_check`，**不覆盖正在运行的服务**。确认后按脚本打印的步骤：

1. 先备份当前状态；
2. `launchctl bootout` 停止 sync/api；
3. 复制 DB/token 回 `~/.garmin-bridge/`；
4. 重跑 `service/install.sh` 和 `api/install.sh` 重新加载。

恢复后 token 可能已过期；如果服务暂停，重新 `login` 后运行 `service/resume.sh`。

## 权限要求

| 文件 | 权限 | 说明 |
|---|---|---|
| `~/.garmin-bridge` | `0700` | 数据目录 |
| `sync.sqlite3` / `garmin.db` | `0600` | 活动/健康/GPS |
| `cn.json` / `intl.json` | `0600` | Garmin 持久 token |
| `api-token` | `0600` | API Bearer token |
| `schedule.json` | `0600` | 自动同步调度（无凭据） |
| `reports/` | `0700` | 分析/同步报告 |
| `exports/` | `0700` | CSV 导出 |
| `logs/` | `0700`，日志 `0600` | 运行日志 |
| 备份归档 | `0600` | 含 token，必须加密 |

## 加密与外带

备份含 token 和健康/GPS 数据。离开本机前必须使用加密卷，或加密归档：

```bash
# 示例：用 age 加密（示例，不强制）
age -p -o garmin-bridge-backup.tar.gz.age garmin-bridge-backup.tar.gz
```

不要把备份、token、CSV、分析 HTML 直接发到聊天、公共仓库或未加密云盘。

## API 安全

- API 默认只监听 `127.0.0.1`。需要局域网访问时，显式使用 `--lan` 或设置
  `GARMIN_BRIDGE_API_HOST`；只在可信局域网内使用 HTTP + Bearer token，没有 TLS。
- CORS 默认关闭；需要浏览器跨域时，显式列出允许的 Origin，不接受 `*`。
- **公网访问必须加 TLS/反向代理**（Caddy/Nginx/Cloudflare Tunnel 等），不要把
  `8765` 明文端口直接映射到公网。
- `POST /api/v1/sync` 会触发真实同步；token 泄露时先删除
  `~/.garmin-bridge/api-token` 并重启 API，生成新 token。
- Garmin token 泄露时：在 Garmin 账号安全设置撤销授权、修改密码，删除本地
  `cn.json`/`intl.json` 后重新 `login --force`。

## Jupyter / CSV

`notebooks/garmin_analysis.ipynb` 和 `exports/*.csv` 同样包含健康/活动数据；
只在本机使用，不要提交到 Git。Notebook 使用 `mode=ro` 连接数据库，不会写服务数据。
