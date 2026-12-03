import type {
  Activity,
  ActivityCounts,
  ActivityList,
  ActivityQuery,
  ActivityRefreshResult,
  DailyMetric,
  DailyMetricQuery,
  DailyMetricsResponse,
  HealthResponse,
  Lap,
  MetricsRefreshResult,
  RecordQuery,
  RecordsResponse,
  StatsQuery,
  StatsSummary,
  SyncRun,
  SyncRunsResponse,
  SyncScheduleState,
  SyncScheduleUpdate,
  SyncStatusResponse,
  SyncTriggerRequest,
  SyncTriggerResponse,
  TrackRecord,
} from '../types';
import { ApiError, type DataClient } from './client';
import {
  formatInteger,
  localDateKey,
  shiftDateKey,
  todayKey,
} from '../lib/format';

function mulberry32(seed: number): () => number {
  let value = seed >>> 0;
  return () => {
    value += 0x6d2b79f5;
    let t = value;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

function round(value: number, digits = 0): number {
  const factor = 10 ** digits;
  return Math.round(value * factor) / factor;
}

function atOffset(offsetDays: number, hour: number, minute = 0): Date {
  const date = new Date();
  date.setHours(hour, minute, 0, 0);
  date.setDate(date.getDate() - offsetDays);
  return date;
}

function localIso(date: Date): string {
  const pad = (value: number) => String(value).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(
    date.getHours(),
  )}:${pad(date.getMinutes())}:00`;
}

function buildMetrics(): DailyMetric[] {
  const metrics: DailyMetric[] = [];
  const rng = mulberry32(20261130);
  const today = new Date();
  today.setHours(12, 0, 0, 0);

  for (let offset = 34; offset >= 0; offset -= 1) {
    const date = new Date(today);
    date.setDate(today.getDate() - offset);
    const key = localDateKey(date);
    const wave = Math.sin((34 - offset) / 4.2);
    const push = (metric: string, value: number, unit: string | null) => {
      metrics.push({ date: key, metric, value, unit, source: 'garmin_cn' });
    };

    const hrv = Math.round(clamp(54 + wave * 7 + (rng() - 0.5) * 8, 36, 82));
    const sleepHours = clamp(6.7 + Math.sin((34 - offset) / 5) * 0.7 + rng() * 0.8, 5.1, 9.1);
    const sleepTotal = Math.round(sleepHours * 3600);
    const stress = Math.round(clamp(32 + Math.sin((34 - offset) / 3.4) * 9 + rng() * 7, 15, 62));
    const batteryHigh = Math.round(clamp(78 + rng() * 20, 55, 100));
    const batteryLow = Math.round(clamp(20 + rng() * 22, 5, 55));

    push('hrv_last_night_avg', hrv, 'ms');
    push('hrv_weekly_avg', Math.round(clamp(hrv + (rng() - 0.5) * 6, 35, 84)), 'ms');
    push('sleep_total_s', sleepTotal, 's');
    push('sleep_deep_s', Math.round(sleepTotal * 0.21), 's');
    push('sleep_rem_s', Math.round(sleepTotal * 0.23), 's');
    push('sleep_light_s', Math.round(sleepTotal * 0.52), 's');
    push('sleep_awake_s', Math.round(sleepTotal * 0.04), 's');
    push('sleep_score', Math.round(clamp(60 + sleepHours * 3.2 + rng() * 6, 55, 98)), 'score');
    push('stress_overall', stress, null);
    push('body_battery_high', batteryHigh, null);
    push('body_battery_low', batteryLow, null);
    push('resting_hr', Math.round(clamp(51 + Math.sin((34 - offset) / 6) * 2.5 + rng() * 2, 45, 60)), 'bpm');
    push('steps', Math.round(clamp(7200 + rng() * 7000, 3000, 19000)), 'count');
  }

  return metrics;
}

const MOCK_METRICS = buildMetrics();

interface ActivitySeed {
  offset: number;
  hour: number;
  minute: number;
  type: string;
  name: string;
  distance: number;
  duration: number;
  avgHr: number;
  maxHr: number;
  calories: number;
  elevation: number;
}

const RUN_SEEDS: ActivitySeed[] = [
  { offset: 0, hour: 7, minute: 12, type: 'running', name: '晨间跑步', distance: 6400, duration: 2048, avgHr: 152, maxHr: 171, calories: 397, elevation: 46 },
  { offset: 2, hour: 18, minute: 40, type: 'running', name: '傍晚轻松跑', distance: 8200, duration: 2680, avgHr: 148, maxHr: 166, calories: 508, elevation: 62 },
  { offset: 4, hour: 7, minute: 5, type: 'running', name: '节奏跑', distance: 5000, duration: 1440, avgHr: 164, maxHr: 182, calories: 310, elevation: 28 },
  { offset: 7, hour: 9, minute: 20, type: 'running', name: '周末长距离', distance: 10100, duration: 3370, avgHr: 157, maxHr: 176, calories: 626, elevation: 118 },
  { offset: 9, hour: 7, minute: 15, type: 'running', name: '晨间跑步', distance: 7500, duration: 2350, avgHr: 150, maxHr: 168, calories: 465, elevation: 54 },
  { offset: 12, hour: 19, minute: 10, type: 'running', name: '傍晚轻松跑', distance: 6000, duration: 1990, avgHr: 146, maxHr: 162, calories: 372, elevation: 38 },
  { offset: 15, hour: 8, minute: 0, type: 'running', name: '周末长距离', distance: 12000, duration: 4090, avgHr: 159, maxHr: 178, calories: 744, elevation: 136 },
  { offset: 18, hour: 7, minute: 20, type: 'running', name: '晨间跑步', distance: 5200, duration: 1720, avgHr: 149, maxHr: 165, calories: 322, elevation: 26 },
  { offset: 22, hour: 18, minute: 30, type: 'running', name: '节奏跑', distance: 8800, duration: 2710, avgHr: 161, maxHr: 179, calories: 546, elevation: 72 },
  { offset: 25, hour: 7, minute: 10, type: 'running', name: '晨间跑步', distance: 6600, duration: 2140, avgHr: 151, maxHr: 169, calories: 409, elevation: 44 },
  { offset: 28, hour: 9, minute: 15, type: 'running', name: '周末长距离', distance: 9400, duration: 3230, avgHr: 156, maxHr: 174, calories: 583, elevation: 96 },
];

const STRENGTH_SEEDS: Array<Pick<ActivitySeed, 'offset' | 'hour' | 'minute' | 'duration' | 'avgHr' | 'maxHr' | 'calories'>> = [
  { offset: 1, hour: 20, minute: 0, duration: 2880, avgHr: 102, maxHr: 132, calories: 248 },
  { offset: 3, hour: 20, minute: 10, duration: 3120, avgHr: 108, maxHr: 139, calories: 276 },
  { offset: 6, hour: 19, minute: 40, duration: 3480, avgHr: 111, maxHr: 143, calories: 318 },
  { offset: 8, hour: 20, minute: 5, duration: 2640, avgHr: 98, maxHr: 128, calories: 224 },
  { offset: 11, hour: 19, minute: 50, duration: 3300, avgHr: 106, maxHr: 136, calories: 296 },
  { offset: 14, hour: 20, minute: 0, duration: 3540, avgHr: 112, maxHr: 145, calories: 325 },
  { offset: 17, hour: 19, minute: 30, duration: 2700, avgHr: 99, maxHr: 126, calories: 231 },
  { offset: 20, hour: 20, minute: 15, duration: 3180, avgHr: 107, maxHr: 137, calories: 284 },
  { offset: 24, hour: 19, minute: 45, duration: 2920, avgHr: 103, maxHr: 133, calories: 258 },
  { offset: 27, hour: 20, minute: 0, duration: 3360, avgHr: 109, maxHr: 141, calories: 302 },
];

function buildActivities(): Activity[] {
  const activities: Activity[] = [];
  let index = 0;

  const add = (seed: ActivitySeed) => {
    index += 1;
    const start = atOffset(seed.offset, seed.hour, seed.minute);
    const startEpoch = Math.floor(start.getTime() / 1000);
    activities.push({
      activity_id: 9100 + index,
      source: 'garmin_cn',
      source_activity_id: String(666990000 + index),
      intl_activity_id: String(25243100000 + index),
      name: seed.name,
      activity_type: seed.type,
      start_time_utc: startEpoch,
      start_time_iso: start.toISOString(),
      start_time_local: localIso(start),
      distance_m: seed.distance,
      duration_s: seed.duration,
      elapsed_s: seed.duration + 90,
      moving_s: seed.duration,
      avg_hr: seed.avgHr,
      max_hr: seed.maxHr,
      calories: seed.calories,
      elevation_gain_m: seed.elevation,
      elevation_loss_m: Math.round(seed.elevation * 0.92),
      avg_speed_mps: seed.distance > 0 ? round(seed.distance / seed.duration, 3) : null,
      max_speed_mps: seed.distance > 0 ? round((seed.distance / seed.duration) * 1.28, 3) : null,
      device_name: 'Forerunner (demo)',
      fit_path: null,
    });
  };

  for (const seed of RUN_SEEDS) add(seed);
  for (const seed of STRENGTH_SEEDS) {
    add({
      ...seed,
      type: 'strength_training',
      name: '力量训练',
      distance: 0,
      elevation: 0,
    });
  }
  add({
    offset: 10,
    hour: 15,
    minute: 30,
    type: 'cycling',
    name: '周末骑行',
    distance: 24600,
    duration: 4320,
    avgHr: 128,
    maxHr: 158,
    calories: 560,
    elevation: 182,
  });

  return activities.sort((a, b) => (b.start_time_utc ?? 0) - (a.start_time_utc ?? 0));
}

const MOCK_ACTIVITIES = buildActivities();
const recordCache = new Map<number, TrackRecord[]>();

function buildLaps(activity: Activity): Lap[] {
  const start = activity.start_time_utc ?? 0;
  const duration = activity.duration_s ?? 0;
  const distance = activity.distance_m ?? 0;
  const laps: Lap[] = [];

  if (distance <= 0 || duration <= 0) {
    laps.push({
      lap_id: activity.activity_id * 100,
      activity_id: activity.activity_id,
      lap_index: 0,
      start_time_utc: start,
      distance_m: 0,
      duration_s: duration,
      elapsed_s: duration,
      avg_hr: activity.avg_hr,
      max_hr: activity.max_hr,
      avg_speed_mps: null,
      ascent_m: 0,
      descent_m: 0,
    });
    return laps;
  }

  const split = distance > 15000 ? 5000 : 1000;
  const speed = distance / duration;
  let remaining = distance;
  let elapsed = 0;
  let lapIndex = 0;
  while (remaining > 0.5) {
    const lapDistance = Math.min(split, remaining);
    const lapDuration = lapDistance / speed;
    laps.push({
      lap_id: activity.activity_id * 100 + lapIndex,
      activity_id: activity.activity_id,
      lap_index: lapIndex,
      start_time_utc: start + Math.round(elapsed),
      distance_m: round(lapDistance, 1),
      duration_s: round(lapDuration, 1),
      elapsed_s: round(lapDuration + 4, 1),
      avg_hr: activity.avg_hr ? Math.round(activity.avg_hr + (lapIndex % 3) * 2 - 1) : null,
      max_hr: activity.max_hr,
      avg_speed_mps: round(speed, 3),
      ascent_m: Math.round((activity.elevation_gain_m ?? 0) / Math.ceil(distance / split)),
      descent_m: Math.round((activity.elevation_loss_m ?? 0) / Math.ceil(distance / split)),
    });
    remaining -= lapDistance;
    elapsed += lapDuration;
    lapIndex += 1;
  }
  return laps;
}

function buildRecords(activity: Activity): TrackRecord[] {
  const cached = recordCache.get(activity.activity_id);
  if (cached) return cached;

  const duration = activity.duration_s ?? 0;
  const distance = activity.distance_m ?? 0;
  if (duration <= 0) return [];

  const isStrength = activity.activity_type === 'strength_training';
  const pointCount = isStrength
    ? 40
    : Math.round(clamp(duration / 4, 120, 600));
  const rng = mulberry32(activity.activity_id);
  const baseSpeed = distance > 0 ? distance / duration : 0;
  const start = activity.start_time_utc ?? 0;
  const records: TrackRecord[] = [];

  for (let i = 0; i < pointCount; i += 1) {
    const progress = pointCount === 1 ? 0 : i / (pointCount - 1);
    const timestamp = start + Math.round(progress * duration);
    const warmup = Math.min(1, progress * 12);
    let heartRate = (activity.avg_hr ?? 140) + Math.sin(progress * Math.PI * 2.4) * 7;
    heartRate += (rng() - 0.5) * 5;
    heartRate = clamp(heartRate, 80, activity.max_hr ?? 190) * warmup + 90 * (1 - warmup);
    const speed = isStrength
      ? 0
      : Math.max(0, baseSpeed * (1 + Math.sin(progress * Math.PI * 2) * 0.06 + (rng() - 0.5) * 0.04));
    records.push({
      record_index: i,
      timestamp_utc: timestamp,
      lat: null,
      lon: null,
      altitude_m: isStrength ? null : 18 + Math.sin(progress * Math.PI * 3) * 9,
      distance_m: isStrength ? null : round(distance * progress, 1),
      heart_rate: Math.round(heartRate),
      cadence: isStrength
        ? null
        : activity.activity_type === 'cycling'
          ? Math.round(82 + rng() * 8)
          : Math.round(166 + Math.sin(progress * 6) * 6 + rng() * 4),
      speed_mps: isStrength ? null : round(speed, 3),
      power_w: null,
      temperature_c: Math.round(18 + rng() * 6),
    });
  }

  recordCache.set(activity.activity_id, records);
  return records;
}

function matchesDate(activity: Activity, from?: string, to?: string): boolean {
  const time = activity.start_time_utc;
  if (time === null) return false;
  const key = localDateKey(new Date(time * 1000));
  if (from && key < from) return false;
  if (to && key > to) return false;
  return true;
}

function filterActivities(params: ActivityQuery): Activity[] {
  return MOCK_ACTIVITIES.filter((activity) => {
    if (params.type && activity.activity_type !== params.type) return false;
    return matchesDate(activity, params.from, params.to);
  });
}

function findActivity(id: string): Activity {
  const found = MOCK_ACTIVITIES.find(
    (activity) =>
      String(activity.activity_id) === id || activity.source_activity_id === id,
  );
  if (!found) throw new ApiError('未找到该活动（404）', 404);
  return found;
}

function buildStaticSyncRuns(): SyncRun[] {
  const now = Date.now();
  const offsets = [25, 6 * 60, 13 * 60, 26 * 60, 50 * 60];
  return offsets.map((minutes, index) => {
    const started = new Date(now - minutes * 60000);
    const finished = new Date(started.getTime() + 4500 + index * 300);
    const failed = index === 3 ? 1 : 0;
    return {
      run_id: `demo-run-${index + 1}`,
      mode: 'service',
      started_at: started.toISOString(),
      finished_at: finished.toISOString(),
      window_from: shiftDateKey(todayKey(), -29),
      window_to: todayKey(),
      days: 30,
      requested_days: 30,
      activity_type: null,
      max_limit: 0,
      incremental: index === 0,
      dry_run: false,
      full: false,
      candidates: [2, 0, 1, 3, 2][index] ?? 1,
      uploaded: index === 0 ? 0 : 2,
      skipped: index === 0 ? 2 : 0,
      failed,
      unconfirmed: 0,
      would_upload: 0,
      retried: 0,
      stopped_reason: failed ? 'rate_limited' : null,
      report_path: `/Users/demo/.garmin-bridge/reports/service/sync-demo-${index + 1}.json`,
    } satisfies SyncRun;
  });
}

let mockTriggeredRun: SyncRun | null = null;
const MOCK_RUN_DURATION_MS = 8000;

function refreshMockTriggeredRun(): void {
  if (!mockTriggeredRun || mockTriggeredRun.finished_at) return;
  const started = new Date(mockTriggeredRun.started_at).getTime();
  if (Number.isNaN(started)) return;
  const elapsed = Date.now() - started;
  const total = mockTriggeredRun.progress_total ?? mockTriggeredRun.candidates;
  const ratio = Math.min(1, elapsed / MOCK_RUN_DURATION_MS);
  mockTriggeredRun.progress_processed = Math.floor(total * ratio);
  mockTriggeredRun.progress_updated_at = new Date().toISOString();
  mockTriggeredRun.progress_current =
    ratio < 1
      ? `演示活动 ${Math.max(1, Math.min(total, Math.floor(total * ratio) + 1))}`
      : null;
  if (elapsed >= MOCK_RUN_DURATION_MS) {
    mockTriggeredRun.finished_at = new Date(
      started + MOCK_RUN_DURATION_MS,
    ).toISOString();
    mockTriggeredRun.phase = 'done';
    mockTriggeredRun.progress_processed = total;
    if (mockTriggeredRun.dry_run) {
      mockTriggeredRun.would_upload = mockTriggeredRun.candidates;
      mockTriggeredRun.skipped = 0;
    } else {
      mockTriggeredRun.skipped = mockTriggeredRun.candidates;
      mockTriggeredRun.would_upload = 0;
    }
  }
}

function buildSyncRuns(): SyncRun[] {
  refreshMockTriggeredRun();
  const runs = buildStaticSyncRuns();
  return mockTriggeredRun ? [mockTriggeredRun, ...runs] : runs;
}

function mockDataCounts() {
  const records = MOCK_ACTIVITIES.reduce(
    (sum, activity) => sum + buildRecords(activity).length,
    0,
  );
  const laps = MOCK_ACTIVITIES.reduce(
    (sum, activity) => sum + buildLaps(activity).length,
    0,
  );
  return {
    activities: MOCK_ACTIVITIES.length,
    laps,
    records,
    daily_metrics: MOCK_METRICS.length,
  };
}

function buildSyncStatus(): SyncStatusResponse {
  const serviceRuns = buildStaticSyncRuns();
  const runs = buildSyncRuns();
  const counts = mockDataCounts();
  const today = todayKey();
  return {
    service_status: {
      last_run_at: serviceRuns[0].started_at,
      status: 'success',
      exit_code: 0,
      duration_s: 4.5,
      window: {
        from: shiftDateKey(today, -29),
        to: today,
        days: 30,
        incremental: true,
        full: false,
        type: null,
        limit: 0,
      },
      stats: {
        candidates: 2,
        uploaded: 0,
        skipped: 2,
        failed: 0,
        unconfirmed: 0,
        would_upload: 0,
        retried: 0,
      },
      report_path: '/Users/demo/.garmin-bridge/reports/service/sync-demo-1.json',
      log_path: '/Users/demo/.garmin-bridge/logs/service.log',
      ingest: {
        files: MOCK_ACTIVITIES.length,
        parsed: 0,
        unchanged: MOCK_ACTIVITIES.length,
        records_ingested: 0,
        laps_ingested: 0,
        errors: [],
        counts,
      },
      ingest_error: null,
      paused: false,
      stdout_tail: ['[demo] 演示模式，不会访问 Garmin 或本地 API。'],
    },
    paused: false,
    pause: {},
    sync: {
      db_path: '/Users/demo/.garmin-bridge/sync.sqlite3',
      exists: true,
      counts: { uploaded: 26, skipped: 1 },
      total_activities: 27,
      latest_runs: runs,
    },
    consistency: {
      window: {
        from: shiftDateKey(today, -364),
        to: today,
        days: 365,
      },
      local_count: MOCK_ACTIVITIES.length,
      cn_manifest_count: MOCK_ACTIVITIES.length,
      cn_remote_count: MOCK_ACTIVITIES.length,
      remote_stale: false,
      remote_checked_at: new Date().toISOString(),
      gap: {
        remote_minus_local: 0,
        local_minus_remote: 0,
        remote_minus_manifest: 0,
        manifest_minus_local: 0,
        missing_local_count: 0,
        missing_local_ids: [],
      },
    },
    time: new Date().toISOString(),
  };
}

function wait(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function nextRunIso(time: string): string | null {
  const [hours, minutes] = time.split(':').map(Number);
  if (!Number.isFinite(hours) || !Number.isFinite(minutes)) return null;
  const next = new Date();
  next.setHours(hours, minutes, 0, 0);
  if (next.getTime() <= Date.now()) {
    next.setDate(next.getDate() + 1);
  }
  return next.toISOString();
}

let mockSchedule: SyncScheduleState = {
  schedule: {
    enabled: true,
    time: '12:00',
    timezone: 'Asia/Shanghai',
  },
  next_run: nextRunIso('12:00'),
  local_fire_time: '12:00',
  config_path: '/Users/demo/.garmin-bridge/schedule.json',
  launch_agent: {
    label: 'com.garmin-region-bridge.sync',
    loaded: true,
    state: 'not running',
    last_exit_code: null,
    runs: 0,
    pid: null,
    plist: '/Users/demo/Library/LaunchAgents/com.garmin-region-bridge.sync.plist',
    plist_exists: true,
  },
  applied: true,
  updated: [],
  time: new Date().toISOString(),
};

function cloneSchedule(): SyncScheduleState {
  return {
    ...mockSchedule,
    schedule: { ...mockSchedule.schedule },
    launch_agent: mockSchedule.launch_agent ? { ...mockSchedule.launch_agent } : undefined,
    updated: mockSchedule.updated ? [...mockSchedule.updated] : undefined,
  };
}

export const mockClient: DataClient = {
  demo: true,

  async health(): Promise<HealthResponse> {
    await wait(260);
    const status = buildSyncStatus();
    return {
      status: 'ok',
      service: 'garmin-bridge-api',
      version: 'm3-demo',
      time: new Date().toISOString(),
      data: mockDataCounts(),
      sync: {
        service_status: status.service_status,
        paused: false,
        db: status.sync.counts,
      },
    };
  },

  async getActivities(params: ActivityQuery = {}): Promise<ActivityList> {
    await wait(320);
    const filtered = filterActivities(params);
    const offset = params.offset ?? 0;
    const limit = params.limit ?? 50;
    return {
      total: filtered.length,
      limit,
      offset,
      activities: filtered.slice(offset, offset + limit),
    };
  },

  async getActivity(id: string): Promise<Activity> {
    await wait(260);
    const activity = findActivity(id);
    const records = buildRecords(activity);
    return {
      ...activity,
      laps: buildLaps(activity),
      record_count: records.length,
    };
  },

  async getActivityCounts(params = {}): Promise<ActivityCounts> {
    await wait(240);
    const filtered = filterActivities({
      from: params.from,
      to: params.to,
      type: params.type,
      limit: 1000,
      offset: 0,
    });
    const now = new Date();
    return {
      from: params.from ?? shiftDateKey(todayKey(), -29),
      to: params.to ?? todayKey(),
      type: params.type ?? null,
      cn: filtered.length,
      cn_source: 'garmin_cn',
      intl: filtered.length + 3,
      intl_source: 'garmin_intl',
      intl_cached_at: new Date(now.getTime() - 2 * 60000).toISOString(),
      intl_stale: false,
      intl_error: null,
      last_ingest_at: new Date(now.getTime() - 5 * 60000).toISOString(),
      time: now.toISOString(),
    };
  },

  async refreshRecentActivities(days = 2): Promise<ActivityRefreshResult> {
    await wait(650);
    const to = todayKey();
    return {
      status: 'ok',
      days,
      window_from: shiftDateKey(to, -(days - 1)),
      window_to: to,
      listed: 2,
      downloaded: 0,
      existing: 2,
      errors: [],
      ingest: { files: MOCK_ACTIVITIES.length, parsed: 0 },
      duration_s: 0.65,
      last_refresh_at: new Date().toISOString(),
      mock: true,
    };
  },

  async refreshDailyMetrics(days = 2): Promise<MetricsRefreshResult> {
    await wait(520);
    const to = todayKey();
    return {
      status: 'ok',
      window: { from: shiftDateKey(to, -(days - 1)), to, days },
      upserted: 0,
      dates: [to],
      errors: [],
      fetched_at: new Date().toISOString(),
      source: 'demo',
      duration_s: 0.52,
      last_refresh_at: new Date().toISOString(),
      mock: true,
    };
  },

  async getRecords(id: string, params: RecordQuery = {}): Promise<RecordsResponse> {
    await wait(360);
    const activity = findActivity(id);
    const records = buildRecords(activity);
    const offset = params.offset ?? 0;
    const limit = params.limit ?? 1000;
    return {
      activity_id: activity.source_activity_id,
      total: records.length,
      limit,
      offset,
      records: records.slice(offset, offset + limit),
    };
  },

  async getStatsSummary(params: StatsQuery = {}): Promise<StatsSummary> {
    await wait(240);
    const strengthTypes = new Set(['strength_training', 'training']);
    const filtered = MOCK_ACTIVITIES.filter((activity) => {
      if (params.type === 'strength') {
        if (!activity.activity_type || !strengthTypes.has(activity.activity_type)) {
          return false;
        }
      } else if (params.type && activity.activity_type !== params.type) {
        return false;
      }
      return matchesDate(activity, params.from, params.to);
    });
    const strengthSessions = MOCK_ACTIVITIES.filter(
      (activity) =>
        activity.activity_type !== null &&
        strengthTypes.has(activity.activity_type) &&
        matchesDate(activity, params.from, params.to),
    );
    const distance = filtered.reduce((sum, item) => sum + (item.distance_m ?? 0), 0);
    const duration = filtered.reduce((sum, item) => sum + (item.duration_s ?? 0), 0);
    const hrValues = filtered
      .map((item) => item.avg_hr)
      .filter((value): value is number => value !== null);
    const starts = filtered
      .map((item) => item.start_time_utc)
      .filter((value): value is number => value !== null);
    const caloriesSessions = filtered.filter((item) => (item.calories ?? 0) > 0);
    const strengthCaloriesSessions = strengthSessions.filter(
      (item) => (item.calories ?? 0) > 0,
    );
    return {
      count: filtered.length,
      distance_m: distance,
      distance_km: distance / 1000,
      duration_s: duration,
      average_hr: hrValues.length
        ? hrValues.reduce((sum, value) => sum + value, 0) / hrValues.length
        : 0,
      max_hr: Math.max(0, ...filtered.map((item) => item.max_hr ?? 0)),
      calories: caloriesSessions.reduce(
        (sum, item) => sum + (item.calories ?? 0),
        0,
      ),
      calories_count: caloriesSessions.length,
      calories_missing: filtered.length - caloriesSessions.length,
      strength: {
        count: strengthSessions.length,
        duration_s: strengthSessions.reduce(
          (sum, item) => sum + (item.duration_s ?? 0),
          0,
        ),
        calories: strengthCaloriesSessions.reduce(
          (sum, item) => sum + (item.calories ?? 0),
          0,
        ),
        calories_count: strengthCaloriesSessions.length,
        calories_missing: strengthSessions.length - strengthCaloriesSessions.length,
      },
      elevation_gain_m: filtered.reduce(
        (sum, item) => sum + (item.elevation_gain_m ?? 0),
        0,
      ),
      first_start: starts.length ? Math.min(...starts) : null,
      first_start_iso: starts.length
        ? new Date(Math.min(...starts) * 1000).toISOString()
        : null,
      last_start: starts.length ? Math.max(...starts) : null,
      last_start_iso: starts.length
        ? new Date(Math.max(...starts) * 1000).toISOString()
        : null,
      from: params.from ?? null,
      to: params.to ?? null,
      type: params.type ?? null,
    };
  },

  async getDailyMetrics(params: DailyMetricQuery = {}): Promise<DailyMetricsResponse> {
    await wait(280);
    let filtered = MOCK_METRICS.filter((metric) => {
      if (params.metric && metric.metric !== params.metric) return false;
      if (params.from && metric.date < params.from) return false;
      if (params.to && metric.date > params.to) return false;
      return true;
    });
    filtered = filtered.sort((a, b) => {
      if (a.date === b.date) return a.metric.localeCompare(b.metric);
      return b.date.localeCompare(a.date);
    });
    const limit = params.limit ?? 1000;
    return {
      total: filtered.length,
      limit,
      metrics: filtered.slice(0, limit),
    };
  },

  async getSyncStatus(): Promise<SyncStatusResponse> {
    await wait(300);
    return buildSyncStatus();
  },

  async getSyncRuns(): Promise<SyncRunsResponse> {
    await wait(260);
    return {
      counts: { uploaded: 26, skipped: 1 },
      total_activities: 27,
      runs: buildSyncRuns(),
    };
  },

  async triggerSync(body: SyncTriggerRequest = {}): Promise<SyncTriggerResponse> {
    await wait(650);
    const today = todayKey();
    const from = body.from ?? shiftDateKey(today, -((body.days ?? 30) - 1));
    const to = body.to ?? today;
    const fromTime = new Date(`${from}T12:00:00`).getTime();
    const toTime = new Date(`${to}T12:00:00`).getTime();
    const rangeDays = Math.max(1, Math.round((toTime - fromTime) / 86400000) + 1);
    const candidates = MOCK_ACTIVITIES.filter((activity) =>
      matchesDate(activity, from, to),
    ).length;
    const dryRun = body.dry_run ?? false;
    const started = new Date();

    mockTriggeredRun = {
      run_id: `demo-manual-${started.getTime()}`,
      mode: 'api',
      started_at: started.toISOString(),
      finished_at: null,
      window_from: from,
      window_to: to,
      days: body.days ?? rangeDays,
      requested_days: body.days ?? rangeDays,
      activity_type: body.type ?? null,
      max_limit: body.limit ?? 0,
      incremental: !body.full,
      dry_run: dryRun,
      full: body.full ?? false,
      phase: 'processing',
      progress_processed: 0,
      progress_total: candidates,
      progress_current: '演示活动 1',
      progress_updated_at: started.toISOString(),
      candidates,
      uploaded: 0,
      skipped: 0,
      failed: 0,
      unconfirmed: 0,
      would_upload: 0,
      retried: 0,
      stopped_reason: null,
      report_path: '/Users/demo/.garmin-bridge/reports/api/sync-manual-demo.json',
    };

    return {
      status: 'started',
      mock: true,
      dry_run: dryRun,
      full: body.full ?? false,
      days: body.days ?? rangeDays,
      from,
      to,
      type: body.type ?? null,
      limit: body.limit ?? 0,
      report_path: '/Users/demo/.garmin-bridge/reports/api/sync-manual-demo.json',
      log_path: '/Users/demo/.garmin-bridge/logs/api-sync-manual-demo.log',
      http_status: 202,
    };
  },

  async getSyncSchedule(): Promise<SyncScheduleState> {
    await wait(220);
    return cloneSchedule();
  },

  async updateSyncSchedule(body: SyncScheduleUpdate): Promise<SyncScheduleState> {
    await wait(320);
    const enabled = body.enabled ?? mockSchedule.schedule.enabled;
    const time = body.time || mockSchedule.schedule.time || '12:00';
    const timezone = body.timezone ?? mockSchedule.schedule.timezone;
    mockSchedule = {
      ...mockSchedule,
      schedule: { enabled, time, timezone },
      next_run: enabled ? nextRunIso(time) : null,
      local_fire_time: time,
      applied: true,
      updated: [
        ...(body.enabled !== undefined ? ['enabled'] : []),
        ...(body.time !== undefined ? ['time'] : []),
        ...(body.timezone !== undefined ? ['timezone'] : []),
      ],
      time: new Date().toISOString(),
    };
    return cloneSchedule();
  },
};

export function mockSummaryText(): string {
  return `演示数据：${formatInteger(MOCK_ACTIVITIES.length)} 条活动 · ${formatInteger(
    MOCK_METRICS.length,
  )} 条每日指标`;
}
