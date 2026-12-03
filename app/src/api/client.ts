import type {
  Activity,
  ActivityCounts,
  ActivityList,
  ActivityQuery,
  ActivityRefreshResult,
  DailyMetricQuery,
  DailyMetricsResponse,
  HealthResponse,
  MetricsRefreshResult,
  RecordQuery,
  RecordsResponse,
  StatsQuery,
  StatsSummary,
  SyncRunsResponse,
  SyncScheduleState,
  SyncScheduleUpdate,
  SyncStatusResponse,
  SyncTriggerRequest,
  SyncTriggerResponse,
} from '../types';

export interface ApiSettings {
  baseUrl: string;
  token: string;
}

export interface DataClient {
  readonly demo: boolean;
  health(): Promise<HealthResponse>;
  getActivities(params?: ActivityQuery): Promise<ActivityList>;
  getActivityCounts(params?: {
    from?: string;
    to?: string;
    type?: string;
  }): Promise<ActivityCounts>;
  refreshRecentActivities(days?: number): Promise<ActivityRefreshResult>;
  refreshDailyMetrics(days?: number): Promise<MetricsRefreshResult>;
  getActivity(id: string): Promise<Activity>;
  getRecords(id: string, params?: RecordQuery): Promise<RecordsResponse>;
  getStatsSummary(params?: StatsQuery): Promise<StatsSummary>;
  getDailyMetrics(params?: DailyMetricQuery): Promise<DailyMetricsResponse>;
  getSyncStatus(): Promise<SyncStatusResponse>;
  getSyncRuns(): Promise<SyncRunsResponse>;
  triggerSync(body?: SyncTriggerRequest): Promise<SyncTriggerResponse>;
  getSyncSchedule(): Promise<SyncScheduleState>;
  updateSyncSchedule(body: SyncScheduleUpdate): Promise<SyncScheduleState>;
}

export class ApiError extends Error {
  status: number;

  constructor(message: string, status = 0) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
  }
}

function buildQuery(
  params: Record<string, string | number | boolean | null | undefined>,
): string {
  const entries = Object.entries(params).filter(
    ([, value]) => value !== undefined && value !== null && value !== '',
  );
  if (entries.length === 0) return '';
  return `?${entries
    .map(([key, value]) => `${encodeURIComponent(key)}=${encodeURIComponent(String(value))}`)
    .join('&')}`;
}

function statusMessage(status: number): string {
  switch (status) {
    case 401:
      return 'Token 无效或未授权（401），请检查 Bearer Token';
    case 403:
      return '请求被拒绝（403）';
    case 404:
      return '未找到请求的数据（404）';
    case 409:
      return '已有同步任务正在运行（409），请稍后重试';
    default:
      if (status >= 500) return `API 服务错误（HTTP ${status}）`;
      return `请求失败（HTTP ${status}）`;
  }
}

interface RequestOptions {
  method?: 'GET' | 'POST' | 'PUT';
  body?: unknown;
  timeoutMs?: number;
}

interface RawResponse<T> {
  data: T;
  status: number;
}

async function requestRaw<T>(
  settings: ApiSettings,
  path: string,
  options: RequestOptions = {},
): Promise<RawResponse<T>> {
  const baseUrl = settings.baseUrl.trim().replace(/\/+$/, '');
  const token = settings.token.trim();
  if (!baseUrl) {
    throw new ApiError('请先在设置中填写 API Base URL');
  }
  if (!token) {
    throw new ApiError('请先在设置中填写 Bearer Token');
  }

  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), options.timeoutMs ?? 15000);
  const headers: Record<string, string> = {
    Authorization: `Bearer ${token}`,
    Accept: 'application/json',
  };
  if (options.body !== undefined) {
    headers['Content-Type'] = 'application/json';
  }

  let response: Response;
  try {
    response = await fetch(`${baseUrl}${path}`, {
      method: options.method ?? 'GET',
      headers,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
      signal: controller.signal,
    });
  } catch (error) {
    if (error instanceof Error && error.name === 'AbortError') {
      throw new ApiError('请求超时，请检查手机与 Mac 是否在同一局域网');
    }
    throw new ApiError('无法连接 API，请检查 Base URL、局域网和 Mac 防火墙');
  } finally {
    clearTimeout(timeout);
  }

  if (!response.ok) {
    let detail = '';
    try {
      const body = (await response.json()) as { error?: string };
      detail = typeof body.error === 'string' ? body.error : '';
    } catch {
      // ignore malformed error payloads
    }
    const message = statusMessage(response.status);
    throw new ApiError(detail ? `${message}：${detail}` : message, response.status);
  }

  return { data: (await response.json()) as T, status: response.status };
}

async function request<T>(
  settings: ApiSettings,
  path: string,
  options: RequestOptions = {},
): Promise<T> {
  return (await requestRaw<T>(settings, path, options)).data;
}

export function createApiClient(settings: ApiSettings): DataClient {
  return {
    demo: false,

    health() {
      return request<HealthResponse>(settings, '/health');
    },

    getActivities(params = {}) {
      return request<ActivityList>(
        settings,
        `/api/v1/activities${buildQuery({
          from: params.from,
          to: params.to,
          type: params.type,
          limit: params.limit,
          offset: params.offset,
        })}`,
      );
    },

    getActivity(id) {
      return request<Activity>(
        settings,
        `/api/v1/activities/${encodeURIComponent(id)}`,
      );
    },

    getActivityCounts(params = {}) {
      return request<ActivityCounts>(
        settings,
        `/api/v1/activities/counts${buildQuery({
          from: params.from,
          to: params.to,
          type: params.type,
        })}`,
      );
    },

    refreshRecentActivities(days = 2) {
      return request<ActivityRefreshResult>(
        settings,
        '/api/v1/activities/refresh',
        {
          method: 'POST',
          body: { days },
          timeoutMs: 90000,
        },
      );
    },

    refreshDailyMetrics(days = 2) {
      return request<MetricsRefreshResult>(
        settings,
        '/api/v1/metrics/refresh',
        {
          method: 'POST',
          body: { days },
          timeoutMs: 90000,
        },
      );
    },

    getRecords(id, params = {}) {
      return request<RecordsResponse>(
        settings,
        `/api/v1/activities/${encodeURIComponent(id)}/records${buildQuery({
          limit: params.limit,
          offset: params.offset,
        })}`,
        { timeoutMs: 30000 },
      );
    },

    getStatsSummary(params = {}) {
      return request<StatsSummary>(
        settings,
        `/api/v1/stats/summary${buildQuery({
          from: params.from,
          to: params.to,
          type: params.type,
        })}`,
      );
    },

    getDailyMetrics(params = {}) {
      return request<DailyMetricsResponse>(
        settings,
        `/api/v1/daily-metrics${buildQuery({
          from: params.from,
          to: params.to,
          metric: params.metric,
          limit: params.limit,
        })}`,
      );
    },

    getSyncStatus() {
      return request<SyncStatusResponse>(settings, '/api/v1/sync/status');
    },

    getSyncRuns() {
      return request<SyncRunsResponse>(settings, '/api/v1/sync/runs');
    },

    async triggerSync(body = {}) {
      const response = await requestRaw<SyncTriggerResponse>(
        settings,
        '/api/v1/sync',
        {
          method: 'POST',
          body,
        },
      );
      return { ...response.data, http_status: response.status };
    },

    getSyncSchedule() {
      return request<SyncScheduleState>(settings, '/api/v1/sync/schedule');
    },

    updateSyncSchedule(body) {
      return request<SyncScheduleState>(settings, '/api/v1/sync/schedule', {
        method: 'PUT',
        body,
      });
    },
  };
}

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof Error) return error.message;
  return '发生未知错误';
}
