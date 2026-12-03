# M5 双向同步设计（仅设计 + dry-run，不默认启用）

当前 M1 只做 **国区 → 国际区** 单向搬运。本文是 M5 的双向设计，不改变现有默认行为；
M5 只做只读健康接口探测和方案验证，不执行国际区 → 国区的写入。

## 目标

- 两个区同一运动记录只存在一份“逻辑活动”，两边都有可追溯的 activityId。
- 支持国区 → 国际区、国际区 → 国区两种方向，但默认关闭。
- 不产生循环搬运，不重复上传，不自动删除。
- 冲突可观测、可人工处理。

## 关键表

在现有 `activity_sync` 之外增加映射与审计：

```sql
sync_links (
  link_id TEXT PRIMARY KEY,            -- 稳定逻辑 ID（hash）
  cn_activity_id TEXT,
  intl_activity_id TEXT,
  start_time_utc INTEGER,
  activity_type TEXT,
  distance_m REAL,
  duration_s REAL,
  state TEXT,                          -- linked / conflict / orphan
  last_seen_cn_at TEXT,
  last_seen_intl_at TEXT,
  updated_at TEXT
)

sync_plan (
  plan_id TEXT PRIMARY KEY,
  run_id TEXT,
  direction TEXT,                      -- cn_to_intl / intl_to_cn / link
  source_activity_id TEXT,
  target_activity_id TEXT,
  action TEXT,                         -- upload / link / conflict / skip
  reason TEXT,
  created_at TEXT
)
```

## 匹配规则

1. 先按 `start_time_utc` ±180 秒找候选；必要时叠加 `activity_type`。
2. 距离/时长在容差内（距离 `max(10m, 0.5%)`，时长 2s）→ 视为同一条，写 `linked`。
3. 开始时间匹配但核心字段差异大 → `conflict`，不自动上传/覆盖。
4. 只有一边存在 → 生成 `upload` 计划。
5. 多 session / multisport 作为一个活动处理，不拆成多条。

## 循环与重复防护

- 每次写入后把两边 ID 写入 `sync_links`；后续扫描先查 link，不再上传。
- 上传文件使用原始 FIT；不修改 FIT 的 `file_id`，避免破坏设备/时间信息。
- `sync_plan` 记录每次意图；同一 `link_id + direction` 在未变化时只执行一次。
- 不根据“文件名/标题”判断重复，只根据时间和核心字段。
- 默认 `direction=cn_to_intl`；双向需要显式 `--direction bidir` + feature flag。

## 冲突与删除

- **字段冲突**：保留两边活动，标记 `conflict`，报告差异；默认不删除、不覆盖。
- **名称/描述/装备**：不做自动双向覆盖；这些字段跨区没有可靠的“最后编辑时间”。
- **删除**：默认不传播。M5 只记录 tombstone 并报告；真正删除需要人工确认。
- **训练效果/PR/徽章**：账号级派生数据，不参与双向搬运。

## dry-run 计划（M6 实现）

未来增加：

```bash
python garmin_bridge.py sync --direction bidir --dry-run \
  --report ./reports/sync-bidir-dryrun.json
```

dry-run 只做：

1. 拉取两边窗口内活动；
2. 生成 `sync_links`/`sync_plan`；
3. 输出 `cn_to_intl`、`intl_to_cn`、`link`、`conflict`、`skip` 计数；
4. 不上传、不删除、不修改活动。

M5 当前只完成健康指标只读探测和单向同步；双向代码未启用。

## 安全与节奏

- 复用 M1 的单实例锁、429/401/Cloudflare 立即停止、活动间延迟。
- 双向扫描需要两边各一次列表查询；上传按方向逐个进行。
- 默认只允许一个方向；双向需要显式开关，避免误操作。
- 所有计划/结果写报告，便于人工复核。
