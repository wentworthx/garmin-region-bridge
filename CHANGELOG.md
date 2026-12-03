# Changelog

本项目的主要变更记录在此文件。格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，
版本号遵循语义化版本。

## [Unreleased]

### Changed

- README 截图区改为 3 + 2 栅格布局，图片可点击打开原图。
- 架构图与数据流图改为深色 SVG（`docs/images/architecture.svg`、
  `docs/images/data-flow.svg`），替换原 Mermaid 代码块。

## [0.1.0] - 2026-12-03

### Added

- 初始公开快照：Garmin CN → Garmin INTL 的 FIT 搬运 CLI。
- 国区 / 国际区登录、活动列表、字段检查、单条验证和批量/增量同步。
- SQLite 去重、失败重试、活动间限速、JSON 报告。
- launchd 常驻同步服务、单实例锁、暂停/恢复和每日调度。
- 本地 REST API、OpenAPI 契约、Bearer 鉴权和数据层查询。
- 活动/圈/记录点/每日健康指标数据层，分析报告、CSV 导出和 Notebook 模板。
- 备份 / 恢复脚本（SQLite 在线备份、staging 校验）。
- Expo（React Native）客户端：概览、活动、活动详情、同步和设置。
- 中文根 README、英文摘要、Mermaid 架构图和数据流图。
- [CONTRIBUTING.md](CONTRIBUTING.md)、[CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)、
  [SECURITY.md](SECURITY.md) 和 GitHub issue/PR 模板。
- 截图占位说明：[docs/images/README.md](docs/images/README.md)。

### Changed

- LaunchAgent 标签参数化为中性的 `com.garmin-region-bridge.sync` /
  `com.garmin-region-bridge.api`，支持环境变量覆盖。
- 运行时目录默认改为 `~/Library/Application Support/garmin-region-bridge-runtime`。
- API 默认只监听 `127.0.0.1`；局域网访问需要显式 `--lan` 或配置。
- CORS 改为显式 Origin 白名单，不再发送 `*`。
- 安装脚本明确要求 `uv`；README 统一 Python 3.12+（推荐 3.13）。
- App 增加 `engines.node >= 22.13.0`。

### Security

- 新增 MIT 许可证，移除 README 中的个人信息、真实活动数据和本机绝对路径。
- 仓库忽略 token、数据库、FIT、日志、报告、导出和备份等敏感内容。
- 安全报告流程见 [SECURITY.md](SECURITY.md)。
