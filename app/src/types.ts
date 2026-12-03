export interface Lap {
  lap_id: number;
  activity_id: number;
  lap_index: number;
  start_time_utc: number | null;
  distance_m: number | null;
  duration_s: number | null;
  elapsed_s: number | null;
  avg_hr: number | null;
  max_hr: number | null;
  avg_speed_mps: number | null;
  ascent_m: number | null;
  descent_m: number | null;
}

export interface Activity {
  activity_id: number;
  source: string;
  source_activity_id: string;
  intl_activity_id: string | null;
  name: string | null;
  activity_type: string | null;
  start_time_utc: number | null;
  start_time_iso: string | null;
  start_time_local: string | null;
  distance_m: number | null;
  duration_s: number | null;
  elapsed_s: number | null;
  moving_s: number | null;
  avg_hr: number | null;
  max_hr: number | null;
  calories: number | null;
  elevation_gain_m: number | null;
  elevation_loss_m: number | null;
  avg_speed_mps: number | null;
  max_speed_mps: number | null;
  fit_path?: string | null;
  device_name?: string | null;
  record_count?: number;
  laps?: Lap[];
}

export interface ActivityList {
  total: number;
  limit: number;
  offset: number;
  activities: Activity[];
}

export interface TrackRecord {
  record_index: number;
  timestamp_utc: number | null;
  lat: number | null;
  lon: number | null;
  altitude_m: number | null;
  distance_m: number | null;
  heart_rate: number | null;
  cadence: number | null;
  speed_mps: number | null;
  power_w: number | null;
  temperature_c: number | null;
}

export interface RecordsResponse {
  activity_id: string;
  total: number;
  limit: number;
  offset: number;
  records: TrackRecord[];
}

export interface DailyMetric {
  date: string;
  metric: string;
  value: number | null;
  unit: string | null;
  source: string;
}

export interface DailyMetricsResponse {
  total: number;
  limit: number;
  metrics: DailyMetric[];
}

export interface StatsSummary {
  count: number;
  distance_m: number;
  distance_km: number;
  duration_s: number;
  average_hr: number;
  max_hr: number;
  calories: number;
  calories_count?: number;
  calories_missing?: number;
  strength?: {
    count: number;
    duration_s: number;
    calories: number;
    calories_count: number;
    calories_missing: number;
  };
  elevation_gain_m: number;
  first_start: number | null;
  first_start_iso?: string | null;
  last_start: number | null;
  last_start_iso?: string | null;
  from: string | null;
  to: string | null;
  type: string | null;
}

export interface SyncRun {
  run_id: string;
  mode?: string;
  started_at: string;
  finished_at?: string | null;
  window_from?: string | null;
  window_to?: string | null;
  days?: number | null;
  requested_days?: number | null;
  activity_type?: string | null;
  max_limit?: number | null;
  incremental?: boolean;
  dry_run?: boolean;
  full?: boolean | null;
  phase?: string | null;
  progress_processed?: number;
  progress_total?: number;
  progress_current?: string | null;
  progress_updated_at?: string | null;
  candidates: number;
  uploaded: number;
  skipped: number;
  failed: number;
  unconfirmed?: number;
  would_upload?: number;
  retried?: number;
  stopped_reason?: string | null;
  report_path?: string | null;
}

export interface SyncCounters {
  candidates: number;
  uploaded: number;
  skipped: number;
  failed: number;
  unconfirmed: number;
  would_upload: number;
  retried: number;
}

export interface ServiceStatus {
  last_run_at?: string;
  status?: string;
  exit_code?: number;
  duration_s?: number;
  window?: {
    from?: string;
    to?: string;
    days?: number;
    incremental?: boolean;
    full?: boolean;
    type?: string | null;
    limit?: number;
  };
  stats?: SyncCounters;
  report_path?: string;
  log_path?: string;
  ingest?: {
    files?: number;
    parsed?: number;
    unchanged?: number;
    records_ingested?: number;
    laps_ingested?: number;
    errors?: string[];
    counts?: Record<string, number>;
  };
  ingest_error?: string | null;
  paused?: boolean;
  stdout_tail?: string[];
}

export interface SyncDbSummary {
  db_path?: string;
  exists?: boolean;
  counts?: Record<string, number>;
  total_activities?: number;
  latest_runs?: SyncRun[];
  error?: string;
}

export interface SyncConsistencyGap {
  remote_minus_local: number;
  local_minus_remote?: number;
  remote_minus_manifest?: number;
  manifest_minus_local?: number;
  missing_local_count: number;
  missing_local_ids?: number[];
}

export interface SyncConsistencySummary {
  window: {
    from: string;
    to: string;
    days: number;
  };
  local_count: number;
  cn_manifest_count: number;
  cn_remote_count: number;
  remote_stale: boolean;
  remote_checked_at: string | null;
  gap: SyncConsistencyGap;
}

export interface SyncStatusResponse {
  service_status: ServiceStatus;
  paused: boolean;
  pause?: Record<string, unknown>;
  sync: SyncDbSummary;
  consistency?: SyncConsistencySummary;
  time?: string;
}

export interface SyncRunsResponse {
  counts: Record<string, number>;
  total_activities: number;
  runs: SyncRun[];
}

export interface SyncTriggerRequest {
  days?: number;
  type?: string | null;
  limit?: number;
  dry_run?: boolean;
  full?: boolean;
  from?: string;
  to?: string;
}

export interface SyncTriggerResponse {
  status: string;
  pid?: number;
  dry_run?: boolean;
  full?: boolean;
  days?: number;
  from?: string;
  to?: string;
  type?: string | null;
  limit?: number;
  report_path?: string;
  log_path?: string;
  mock?: boolean;
  http_status?: number;
}

export interface SyncSchedule {
  enabled: boolean;
  time: string;
  timezone: string;
}

export interface SyncLaunchAgentState {
  label?: string;
  loaded?: boolean;
  state?: string | null;
  last_exit_code?: number | null;
  runs?: number | null;
  pid?: number | null;
  plist?: string;
  plist_exists?: boolean;
}

export interface SyncScheduleState {
  schedule: SyncSchedule;
  next_run: string | null;
  local_fire_time?: string;
  config_path?: string;
  launch_agent?: SyncLaunchAgentState;
  applied?: boolean;
  updated?: string[];
  time?: string;
}

export interface SyncScheduleUpdate {
  enabled?: boolean;
  time?: string;
  timezone?: string;
}

export interface HealthResponse {
  status: string;
  service: string;
  version: string;
  time: string;
  data: {
    activities: number;
    laps: number;
    records: number;
    daily_metrics: number;
  };
  sync?: {
    service_status?: ServiceStatus;
    paused?: boolean;
    db?: Record<string, number>;
  };
}

export interface ActivityQuery {
  from?: string;
  to?: string;
  type?: string;
  limit?: number;
  offset?: number;
}

export interface RecordQuery {
  limit?: number;
  offset?: number;
}

export interface DailyMetricQuery {
  from?: string;
  to?: string;
  metric?: string;
  limit?: number;
}

export interface StatsQuery {
  from?: string;
  to?: string;
  type?: string;
}

export interface ActivityCounts {
  from: string;
  to: string;
  type?: string | null;
  cn: number;
  cn_source: string;
  intl: number | null;
  intl_source: string;
  intl_cached_at: string | null;
  intl_stale: boolean;
  intl_error: string | null;
  last_ingest_at: string | null;
  time?: string;
}

export interface ActivityRefreshResult {
  status: string;
  days?: number;
  window_from?: string | null;
  window_to?: string | null;
  listed?: number;
  downloaded?: number;
  existing?: number;
  errors?: string[];
  ingest?: Record<string, unknown> | null;
  duration_s?: number;
  last_refresh_at?: string;
  retry_after_s?: number;
  last_result?: Record<string, unknown> | null;
  mock?: boolean;
}

export interface MetricsRefreshResult {
  status: string;
  window?: {
    from: string;
    to: string;
    days: number;
  };
  upserted?: number;
  dates?: string[];
  errors?: string[];
  fetched_at?: string;
  source?: string;
  duration_s?: number;
  last_refresh_at?: string;
  retry_after_s?: number;
  last_result?: Record<string, unknown> | null;
  mock?: boolean;
}
