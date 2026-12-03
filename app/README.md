# Garmin Region Bridge App

Garmin 国区数据搬运项目的 iPhone / iPad 客户端。Expo SDK 58 + TypeScript + Expo Router，
纯 JS/TS，不包含需要原生编译的自定义模块，可直接在 **Expo Go** 中运行。

## 环境要求

- Node.js **22.13+**（建议 22 LTS）。可用 nvm / fnm / volta 安装并切换到 22：

  ```bash
  nvm install 22
  nvm use 22
  node -v
  ```

- iPhone / iPad 安装最新版 **Expo Go**（需支持 SDK 58）。
- 手机与 Mac 在同一个 Wi-Fi。
- `bridge/` 的 API 已启动。API 默认只监听 `127.0.0.1`，手机无法直接访问；
  需要在 Mac 上显式开启局域网监听，例如：

  ```bash
  cd ../bridge
  python garmin_api.py --lan
  # 或安装 LaunchAgent 时显式指定监听地址
  GARMIN_BRIDGE_API_HOST=0.0.0.0 ./api/install.sh
  ```

  仅在可信局域网使用。API 仍需 Bearer token，详见 [bridge/README.md](../bridge/README.md)。

## 启动

```bash
cd app
npm install          # 首次或依赖变化后
npx expo start --lan
```

1. iPhone 用相机扫描终端里的二维码，选择在 **Expo Go** 中打开。
2. 首次访问局域网 API 时，iOS 会弹出“本地网络”权限，选择允许。
3. 应用默认开启 **演示模式**，无需 API 即可看到完整图表和模拟活动。

Web 预览（可选）：

```bash
npx expo start --web
# 或静态导出
npx expo export --platform web
python3 -m http.server 4173 -d dist
```

Web 预览跨域访问 API 时，需要在启动 API 时显式加入 CORS Origin，例如：

```bash
cd ../bridge
python garmin_api.py --cors-origin http://localhost:8081
```

## 连接真实 API

进入「设置」：

1. **Base URL**：默认从 Expo Metro 地址推导为 `http://<Mac 局域网 IP>:8765`。
   若 IP 变化，点「自动检测」或手动填写。Mac 上可用 `ipconfig getifaddr en0` 查看 IP。
2. **Bearer Token**：在本机终端读取 token 文件，将输出**手动粘贴**到输入框
   （不要提交到 git、不要发到聊天）：

   ```bash
   cat ~/.garmin-bridge/api-token
   ```

3. 点「测试连接」，应显示连接成功及活动/记录/每日指标数量。
4. 点「保存设置」，然后关闭「演示模式」开关。

Token 在原生端保存在 **SecureStore**；Web 预览没有 SecureStore，退回 localStorage。
Token 不会写入代码、日志或仓库。

## 已实现页面

| 页面 | 内容 |
|---|---|
| 概览 | 今日/本周 HRV、睡眠、压力、Body Battery，14 天趋势图，本周跑量与 4 周柱状图，本周力量训练；下拉只读刷新 CN 今天/昨天指标与活动（有冷却时间） |
| 活动 | 以 Garmin CN 本地数据层为准；90/365 天筛选；同期 CN/INTL 计数；下拉刷新检查 CN 最近 2 天并刷新数据层（不上传） |
| 活动详情 | 核心指标、心率曲线、配速/速度曲线、分段表、CN→INTL 活动 ID |
| 同步 | 手动复查（from/to 日期范围、增量/全量、演练）、运行中自动更新进度、自动同步开关与时间、数据层计数、最近运行 |
| 设置 | Base URL、Bearer Token（SecureStore）、连接测试、演示模式开关、连接提示 |

同步进度轮询只访问本机 API `/api/v1/sync/runs`，不额外调用 Garmin。
图表使用 `react-native-svg` 手写折线图/柱状图，Expo Go 内置支持，无原生编译。

## 构建验证

```bash
npx tsc --noEmit
npx expo export --platform web
npx expo-doctor
```

`npx expo export --platform ios --output-dir dist-ios` 只生成 JS bundle，不需要 Xcode。

## 已知限制

- 活动详情 records 单次最多 10000 点，超出部分不展示。
- 演示数据固定在 `src/api/mock.ts` 生成，日期相对“今天”滚动。
- 未接入 GPS 地图，避免引入需要原生编译的地图模块。
- INTL 对比计数有缓存；活动刷新与概览指标刷新均有冷却，冷却期间只重读本地数据。
- API 默认不监听局域网；手机连接前需要显式开启 `--lan` 或指定 `GARMIN_BRIDGE_API_HOST`。
- 深色模式下安全区、底部 Home Indicator、键盘遮挡、iOS 日期/时间弹窗等
  需要在真机上自行验证。

## 许可

MIT，见 [LICENSE](LICENSE)。
