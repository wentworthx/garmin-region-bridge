# 贡献指引

感谢你花时间改进 Garmin Region Bridge。这个项目涉及个人健康数据和第三方账号，
请在提交任何内容前先确认没有泄露凭据或真实活动数据。

## 行为准则

参与本项目即表示你同意遵守 [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)。

## 报告问题

- 使用 GitHub 的 Bug report / Feature request 模板。
- 先搜索已有 issue，避免重复。
- 安全漏洞**不要**开公开 issue，请按 [SECURITY.md](SECURITY.md) 私下报告。
- 日志、截图和复现步骤必须脱敏：移除 token、`api-token`、Cookie、活动 ID、
  GPS、心率/HRV/睡眠数值、设备序列号和本机绝对路径。

## 开发环境

### 后端

```bash
cd bridge
uv venv .venv --python 3.13
source .venv/bin/activate
uv pip install -r requirements.txt
python garmin_bridge.py doctor
```

### App

```bash
cd app
npm install
npx tsc --noEmit
npx expo start --lan
```

Node 需要 22.13+。App 默认开启演示模式，不需要真实 API 或 Garmin 账号。

## 代码风格

- Python：保持现有 3.12+ 类型注解和错误处理风格；提交前至少运行
  `python -m compileall bridge` 或对改动文件做编译检查。
- Shell：`bash -n <script>` 通过；沿用现有的 `set -euo pipefail` 和私有权限设置。
- TypeScript / TSX：`npx tsc --noEmit` 通过；沿用现有组件和主题结构。
- 文档：中文为主；命令使用可复制的代码块；不要写死本机绝对路径。

## 测试原则

- **不要**在 PR 中使用真实 Garmin 账号做批量上传。
- 优先使用 dry-run、演示模式和本地模拟数据。
- 涉及 API 的改动请覆盖鉴权、参数校验和错误路径。
- 涉及 launcher/launchd 的改动请在说明中写清楚是否实际加载过服务。
- 提交前确认 `reports/`、`exports/`、`artifacts/`、`logs/`、数据库、FIT 和 token
  没有被加入 Git。

## Pull Request

1. 从 `main` 拉出分支，保持改动聚焦。
2. 填写 [PULL_REQUEST_TEMPLATE.md](.github/PULL_REQUEST_TEMPLATE.md)。
3. 说明改动目的、测试方式和风险。
4. 关联相关 issue（例如 `Closes #123`）。
5. 如果改变了行为、配置或安全默认值，请同步更新 README / CHANGELOG。

## 数据与隐私

禁止提交：

- Garmin token、API token、Cookie、密码或 MFA 信息；
- 真实活动 ID、活动名称、GPS、心率、HRV、睡眠、压力、Body Battery 等数据；
- `sync.sqlite3`、`garmin.db`、`.fit`、备份归档、服务日志；
- 包含个人信息的截图或终端输出。

如果不确定，先用演示数据复现，或在 PR 中说明并等待维护者确认。

## 许可证

提交贡献即表示你同意以本项目的 [MIT License](LICENSE) 授权你的贡献。
