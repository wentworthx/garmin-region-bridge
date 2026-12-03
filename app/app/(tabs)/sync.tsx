import { Ionicons } from '@expo/vector-icons';
import { useRouter } from 'expo-router';
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  ActivityIndicator,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Switch,
  Text,
  View,
} from 'react-native';
import { DateTimeField } from '../../src/components/DateTimeField';
import {
  Button,
  Card,
  Chip,
  DemoBadge,
  PageHeader,
  Screen,
  SectionHeader,
  StateView,
  StatusPill,
  tint,
} from '../../src/components/ui';
import { ApiError, errorMessage } from '../../src/api/client';
import {
  formatDuration,
  formatInteger,
  formatIsoDateTime,
  formatRelative,
  formatTime,
  formatWindow,
  localDateKey,
  shiftDateKey,
  todayKey,
} from '../../src/lib/format';
import { useDataClient, useSettings } from '../../src/store/settings';
import { colors, radius, spacing } from '../../src/theme';
import type {
  ServiceStatus,
  SyncRun,
  SyncRunsResponse,
  SyncScheduleState,
  SyncStatusResponse,
  SyncTriggerRequest,
} from '../../src/types';

type Tone = 'success' | 'warning' | 'danger' | 'muted';
type SyncMode = 'incremental' | 'full';

const TIME_PATTERN = /^([01]\d|2[0-3]):([0-5]\d)$/;

function runTone(run: SyncRun): { label: string; tone: Tone } {
  if (!run.finished_at) return { label: '运行中', tone: 'warning' };
  if (run.failed > 0) return { label: '有失败', tone: 'danger' };
  if (run.stopped_reason) return { label: '已停止', tone: 'warning' };
  if (run.dry_run) return { label: '演练完成', tone: 'muted' };
  return { label: '成功', tone: 'success' };
}

function runSeconds(run: SyncRun): number | null {
  if (!run.finished_at) return null;
  const start = new Date(run.started_at).getTime();
  const end = new Date(run.finished_at).getTime();
  if (Number.isNaN(start) || Number.isNaN(end)) return null;
  return Math.max(0, (end - start) / 1000);
}

function runModeLabel(run: SyncRun): string {
  if (run.full === true) return '全量';
  if (run.incremental === true) return '增量';
  return '范围';
}

function dayCountBetween(
  from?: string | null,
  to?: string | null,
): number | null {
  if (!from || !to) return null;
  const fromTime = new Date(`${from}T12:00:00`).getTime();
  const toTime = new Date(`${to}T12:00:00`).getTime();
  if (Number.isNaN(fromTime) || Number.isNaN(toTime) || toTime < fromTime) return null;
  return Math.round((toTime - fromTime) / 86400000) + 1;
}

function runDayCount(run: SyncRun): number | null {
  if (run.days) return run.days;
  return dayCountBetween(run.window_from, run.window_to);
}

function latestHeadline(run: SyncRun): string {
  if (!run.finished_at) return '最近运行进行中';
  if (run.failed > 0) return '最近运行有失败';
  if (run.stopped_reason) return '最近运行已停止';
  if (run.dry_run) return '最近演练完成';
  return '最近运行成功';
}

function isValidDateKey(value: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const date = new Date(`${value}T12:00:00`);
  return !Number.isNaN(date.getTime()) && localDateKey(date) === value;
}

function normalizeTime(value: string | null | undefined): string {
  const match = /^(\d{1,2}):(\d{2})/.exec(value ?? '');
  if (!match) return '12:00';
  const hours = Number(match[1]);
  const minutes = Number(match[2]);
  if (hours > 23 || minutes > 59) return '12:00';
  return `${String(hours).padStart(2, '0')}:${match[2]}`;
}

function scheduleErrorText(error: unknown): string {
  if (error instanceof ApiError && error.status === 404) {
    return '排程接口不可用（404），请确认 API 已升级到 1.3.0。';
  }
  return errorMessage(error);
}

function StatBox({
  label,
  value,
  color,
}: {
  label: string;
  value: string;
  color?: string;
}) {
  return (
    <View style={styles.statBox}>
      <Text style={[styles.statValue, color ? { color } : null]}>{value}</Text>
      <Text style={styles.statLabel}>{label}</Text>
    </View>
  );
}

function DataCount({
  label,
  value,
  icon,
  color,
}: {
  label: string;
  value: number | undefined;
  icon: keyof typeof Ionicons.glyphMap;
  color: string;
}) {
  return (
    <View style={styles.dataRow}>
      <View style={[styles.dataIcon, { backgroundColor: tint(color, '1A') }]}>
        <Ionicons name={icon} size={15} color={color} />
      </View>
      <Text style={styles.dataLabel}>{label}</Text>
      <Text style={styles.dataValue}>{formatInteger(value)}</Text>
    </View>
  );
}

export default function SyncScreen() {
  const router = useRouter();
  const client = useDataClient();
  const { demoMode, setDemoMode } = useSettings();

  const [status, setStatus] = useState<SyncStatusResponse | null>(null);
  const [runsData, setRunsData] = useState<SyncRunsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [toDate, setToDate] = useState(todayKey());
  const [fromDate, setFromDate] = useState(shiftDateKey(todayKey(), -29));
  const [mode, setMode] = useState<SyncMode>('incremental');
  const [dryRun, setDryRun] = useState(false);
  const [triggering, setTriggering] = useState(false);
  const [notice, setNotice] = useState<{ tone: 'success' | 'error'; text: string } | null>(
    null,
  );

  const [schedule, setSchedule] = useState<SyncScheduleState | null>(null);
  const [draftEnabled, setDraftEnabled] = useState(false);
  const [draftTime, setDraftTime] = useState('12:00');
  const [scheduleSaving, setScheduleSaving] = useState(false);
  const [scheduleError, setScheduleError] = useState<string | null>(null);
  const [scheduleNotice, setScheduleNotice] = useState<{
    tone: 'success' | 'error';
    text: string;
  } | null>(null);
  const scheduleDirty = useRef(false);
  const [watchingRun, setWatchingRun] = useState(false);
  const [lastUpdatedAt, setLastUpdatedAt] = useState<Date | null>(null);

  const refreshRuns = useCallback(async () => {
    try {
      const next = await client.getSyncRuns();
      setRunsData(next);
      setLastUpdatedAt(new Date());
    } catch {
      // 进度轮询失败不覆盖已有状态，下一轮继续
    }
  }, [client]);

  useEffect(() => {
    if (!watchingRun) return;
    let active = true;
    const tick = async () => {
      try {
        const next = await client.getSyncRuns();
        if (!active) return;
        setRunsData(next);
        const top = next.runs[0];
        if (top && !top.finished_at) setWatchingRun(false);
      } catch {
        // 继续等待下一次
      }
    };
    void tick();
    const interval = setInterval(() => void tick(), 2000);
    const timeout = setTimeout(() => setWatchingRun(false), 15000);
    return () => {
      active = false;
      clearInterval(interval);
      clearTimeout(timeout);
    };
  }, [watchingRun, client]);

  const latestRunForPoll = runsData?.runs[0];
  const pollRunId = latestRunForPoll?.run_id;
  const pollFinished = latestRunForPoll?.finished_at;

  useEffect(() => {
    if (!pollRunId || pollFinished) return;
    const interval = setInterval(() => void refreshRuns(), 2000);
    return () => clearInterval(interval);
  }, [pollRunId, pollFinished, refreshRuns]);

  const load = useCallback(
    async (refresh: boolean) => {
      const startedAt = Date.now();
      if (refresh) setRefreshing(true);
      else setLoading(true);
      setError(null);
      try {
        const [statusResult, runsResult, scheduleResult] = await Promise.allSettled([
          client.getSyncStatus(),
          client.getSyncRuns(),
          client.getSyncSchedule(),
        ]);
        if (statusResult.status === 'fulfilled') setStatus(statusResult.value);
        if (runsResult.status === 'fulfilled') setRunsData(runsResult.value);
        if (scheduleResult.status === 'fulfilled') {
          const next = scheduleResult.value;
          setSchedule(next);
          setScheduleError(null);
          if (!scheduleDirty.current) {
            setDraftEnabled(next.schedule.enabled);
            setDraftTime(normalizeTime(next.schedule.time));
          }
        } else {
          setScheduleError(scheduleErrorText(scheduleResult.reason));
        }
        if (statusResult.status === 'rejected' && runsResult.status === 'rejected') {
          throw statusResult.reason;
        }
        setLastUpdatedAt(new Date());
      } catch (loadError) {
        setError(errorMessage(loadError));
      } finally {
        if (refresh) {
          const remaining = 700 - (Date.now() - startedAt);
          if (remaining > 0) {
            await new Promise((resolve) => setTimeout(resolve, remaining));
          }
        }
        setLoading(false);
        setRefreshing(false);
      }
    },
    [client],
  );

  useEffect(() => {
    void load(false);
  }, [load]);

  const applyRange = (days: number) => {
    const today = todayKey();
    setToDate(today);
    setFromDate(shiftDateKey(today, -(days - 1)));
  };

  const trigger = async () => {
    if (!isValidDateKey(fromDate) || !isValidDateKey(toDate)) {
      setNotice({ tone: 'error', text: '日期格式请使用 YYYY-MM-DD' });
      return;
    }
    if (fromDate > toDate) {
      setNotice({ tone: 'error', text: '开始日期不能晚于结束日期' });
      return;
    }
    setTriggering(true);
    setNotice(null);
    const body: SyncTriggerRequest = {
      from: fromDate,
      to: toDate,
      full: mode === 'full',
      dry_run: dryRun,
    };
    try {
      const response = await client.triggerSync(body);
      const accepted = response.http_status ? `HTTP ${response.http_status}` : '已接受';
      setNotice({
        tone: 'success',
        text: response.mock
          ? `${accepted}：演示模式已模拟${mode === 'full' ? '全量' : '增量'}复查 ${fromDate} ~ ${toDate}${dryRun ? '（演练）' : ''}`
          : `${accepted}：${mode === 'full' ? '全量' : '增量'}复查 ${fromDate} ~ ${toDate}${dryRun ? '（演练，不上传）' : ''}，进度每 2 秒自动更新`,
      });
      setWatchingRun(true);
    } catch (triggerError) {
      setNotice({ tone: 'error', text: errorMessage(triggerError) });
    } finally {
      setTriggering(false);
    }
  };

  const saveSchedule = async () => {
    if (!TIME_PATTERN.test(draftTime)) {
      setScheduleNotice({
        tone: 'error',
        text: '时间格式请使用 HH:MM，例如 12:00',
      });
      return;
    }
    setScheduleSaving(true);
    setScheduleNotice(null);
    try {
      const updated = await client.updateSyncSchedule({
        enabled: draftEnabled,
        time: draftTime,
      });
      setSchedule(updated);
      setDraftEnabled(updated.schedule.enabled);
      setDraftTime(normalizeTime(updated.schedule.time));
      scheduleDirty.current = false;
      setScheduleError(null);
      setScheduleNotice({
        tone: 'success',
        text: updated.schedule.enabled
          ? `已保存：每天 ${updated.schedule.time} 自动增量同步`
          : '已保存：自动同步已关闭',
      });
    } catch (saveError) {
      setScheduleNotice({ tone: 'error', text: scheduleErrorText(saveError) });
    } finally {
      setScheduleSaving(false);
    }
  };

  const service: ServiceStatus = status?.service_status ?? {};
  const paused = status?.paused ?? false;
  const runs = runsData?.runs ?? status?.sync?.latest_runs ?? [];
  const latestRun: SyncRun | undefined = runs[0];
  const latestTone = latestRun
    ? runTone(latestRun)
    : ({
        label: paused ? '已暂停' : service.status === 'error' ? '异常' : '正常',
        tone: (paused ? 'warning' : service.status === 'error' ? 'danger' : 'success') as Tone,
      } satisfies { label: string; tone: Tone });
  const headline = latestRun
    ? latestHeadline(latestRun)
    : paused
      ? '同步服务已暂停'
      : service.status === 'success'
        ? '服务运行正常'
        : service.status === 'error'
          ? '上次同步失败'
          : '等待首次运行';

  const stats = latestRun ?? service.stats;
  const consistency = status?.consistency;
  const consistencyGap = consistency?.gap.remote_minus_local ?? 0;
  const missingLocal = consistency?.gap.missing_local_count ?? 0;
  const isDry = latestRun ? Boolean(latestRun.dry_run) : Boolean(service.stats?.would_upload);
  const uploadedValue = latestRun
    ? latestRun.dry_run
      ? latestRun.would_upload ?? 0
      : latestRun.uploaded
    : service.stats?.would_upload
      ? service.stats.would_upload
      : service.stats?.uploaded ?? 0;
  const counts = service.ingest?.counts ?? {};
  const pauseReason =
    status?.pause && typeof status.pause.reason === 'string'
      ? status.pause.reason
      : null;
  const actualWindow = latestRun
    ? formatWindow(latestRun.window_from, latestRun.window_to)
    : service.window?.from && service.window?.to
      ? formatWindow(service.window.from, service.window.to)
      : '—';
  const actualMode = latestRun
    ? runModeLabel(latestRun)
    : service.window?.incremental
      ? '增量'
      : '全量';
  const actualDays = latestRun
    ? runDayCount(latestRun)
    : dayCountBetween(service.window?.from, service.window?.to);

  if (loading && !status) {
    return (
      <Screen>
        <PageHeader title="同步" subtitle="手动复查与自动同步" />
        <StateView loading />
      </Screen>
    );
  }

  if (error && !status) {
    return (
      <Screen>
        <PageHeader title="同步" subtitle="手动复查与自动同步" />
        <StateView
          error={error}
          onRetry={() => void load(false)}
          extra={
            <>
              <Button
                label="去设置"
                variant="secondary"
                onPress={() => router.push('/settings')}
              />
              {!demoMode ? (
                <Button
                  label="使用演示数据"
                  variant="ghost"
                  onPress={() => {
                    void setDemoMode(true);
                  }}
                />
              ) : null}
            </>
          }
        />
      </Screen>
    );
  }

  return (
    <Screen>
      <PageHeader
        title="同步"
        subtitle="手动复查与自动同步"
        right={demoMode ? <DemoBadge /> : <StatusPill label={latestTone.label} tone={latestTone.tone} />}
      />
      <ScrollView
        contentContainerStyle={styles.content}
        showsVerticalScrollIndicator={false}
        refreshControl={
          <RefreshControl
            refreshing={refreshing}
            onRefresh={() => void load(true)}
            tintColor={colors.primary}
          />
        }
      >
        <View style={styles.syncMetaRow}>
          <Ionicons
            name={refreshing ? 'sync-outline' : 'checkmark-circle-outline'}
            size={14}
            color={refreshing ? colors.blue : colors.muted}
          />
          <Text style={styles.syncMetaText}>
            {refreshing
              ? '正在刷新同步状态…'
              : lastUpdatedAt
                ? `状态更新于 ${formatTime(Math.floor(lastUpdatedAt.getTime() / 1000))}`
                : '尚未刷新'}
          </Text>
          {latestRun && !latestRun.finished_at ? (
            <Text style={styles.syncMetaLive}>· 进度自动更新中</Text>
          ) : null}
        </View>
        <Card style={styles.hero}>
          <View style={styles.heroTop}>
            <View
              style={[
                styles.heroIcon,
                {
                  backgroundColor: tint(
                    latestTone.tone === 'danger'
                      ? colors.red
                      : latestTone.tone === 'warning'
                        ? colors.amber
                        : colors.primary,
                    '1A',
                  ),
                },
              ]}
            >
              <Ionicons
                name={
                  paused
                    ? 'pause'
                    : latestTone.tone === 'danger'
                      ? 'alert'
                      : latestTone.tone === 'warning'
                        ? 'time-outline'
                        : 'cloud-done-outline'
                }
                size={24}
                color={
                  latestTone.tone === 'danger'
                    ? colors.red
                    : latestTone.tone === 'warning'
                      ? colors.amber
                      : colors.primary
                }
              />
            </View>
            <View style={{ flex: 1 }}>
              <Text style={styles.heroTitle}>{headline}</Text>
              <Text style={styles.heroSub}>
                {latestRun
                  ? formatIsoDateTime(latestRun.started_at)
                  : service.last_run_at
                    ? `上次定时同步 ${formatRelative(service.last_run_at)}`
                    : '尚未记录同步运行'}
              </Text>
            </View>
            <StatusPill
              label={paused ? 'PAUSED' : latestRun ? latestTone.label : 'SERVICE'}
              tone={latestTone.tone}
            />
          </View>

          <View style={styles.windowBox}>
            <View style={styles.windowRow}>
              <Text style={styles.windowLabel}>实际窗口</Text>
              <Text style={styles.windowValue}>{actualWindow}</Text>
            </View>
            <View style={styles.windowRow}>
              <Text style={styles.windowLabel}>实际天数</Text>
              <Text style={styles.windowValue}>
                {actualDays ? `${actualDays} 天` : '—'}
              </Text>
            </View>
            <View style={styles.windowRow}>
              <Text style={styles.windowLabel}>模式</Text>
              <Text style={styles.windowValue}>
                {actualMode}
                {latestRun?.dry_run ? ' · 演练' : ''}
              </Text>
            </View>
          </View>

          {consistency ? (
            <View style={styles.consistencyBox}>
              <View style={styles.consistencyTop}>
                <Ionicons
                  name={missingLocal > 0 ? 'alert-circle-outline' : 'git-compare-outline'}
                  size={14}
                  color={missingLocal > 0 ? colors.amber : colors.muted}
                />
                <Text style={styles.consistencyLabel}>一致性</Text>
                <Text style={styles.consistencyValue} numberOfLines={1}>
                  本地 {formatInteger(consistency.local_count)} / CN 远端{' '}
                  {formatInteger(consistency.cn_remote_count)} / 缺口{' '}
                  {formatInteger(consistencyGap)}
                </Text>
              </View>
              {missingLocal > 0 ? (
                <Text style={styles.consistencyWarning}>
                  本地缺 {formatInteger(missingLocal)} 条，下一次同步会自动补齐
                </Text>
              ) : null}
              {consistency.remote_stale ? (
                <Text style={styles.consistencyMeta}>
                  远端快照 {formatIsoDateTime(consistency.remote_checked_at)} · 已过期
                </Text>
              ) : null}
            </View>
          ) : null}

          <View style={styles.statRow}>
            <StatBox label="候选" value={formatInteger(stats?.candidates)} />
            <View style={styles.statDivider} />
            <StatBox
              label={isDry ? '将上传' : '已上传'}
              value={formatInteger(uploadedValue)}
              color={colors.primary}
            />
            <View style={styles.statDivider} />
            <StatBox label="已跳过" value={formatInteger(stats?.skipped)} />
            <View style={styles.statDivider} />
            <StatBox
              label="失败"
              value={formatInteger(stats?.failed)}
              color={stats?.failed ? colors.red : undefined}
            />
          </View>

          {latestRun && !latestRun.finished_at ? (
            <View style={styles.progressBox}>
              <View style={styles.progressHeader}>
                <View style={styles.progressTitleRow}>
                  <ActivityIndicator size="small" color={colors.primary} />
                  <Text style={styles.progressTitle}>同步进行中</Text>
                </View>
                <Text style={styles.progressCount}>
                  {latestRun.progress_total
                    ? `${latestRun.progress_processed ?? 0}/${latestRun.progress_total}`
                    : '准备中'}
                </Text>
              </View>
              <View style={styles.progressTrack}>
                <View
                  style={[
                    styles.progressFill,
                    {
                      width: `${
                        latestRun.progress_total
                          ? Math.max(
                              0,
                              Math.min(
                                100,
                                Math.round(
                                  ((latestRun.progress_processed ?? 0) /
                                    latestRun.progress_total) *
                                    100,
                                ),
                              ),
                            )
                          : 0
                      }%`,
                    },
                  ]}
                />
              </View>
              <Text style={styles.progressCurrent} numberOfLines={1}>
                {latestRun.progress_current
                  ? `当前：${latestRun.progress_current}`
                  : latestRun.phase === 'starting'
                    ? '准备中：恢复 Garmin 会话…'
                    : '正在读取候选活动…'}
              </Text>
              <Text style={styles.progressHint}>
                每 2 秒自动更新 · 只查询本地 API，不调用 Garmin
              </Text>
            </View>
          ) : latestRun?.finished_at ? (
            <Text style={styles.progressStopped}>运行已结束 · 自动更新已停止</Text>
          ) : null}

          {paused && pauseReason ? (
            <View style={styles.pauseBox}>
              <Ionicons name="pause-circle-outline" size={15} color={colors.amber} />
              <Text style={styles.pauseText}>{pauseReason}</Text>
            </View>
          ) : null}

          <View style={styles.serviceRow}>
            <Ionicons name="time-outline" size={14} color={colors.muted} />
            <Text style={styles.serviceText}>
              定时服务 {paused ? '已暂停' : service.status === 'error' ? '异常' : '运行正常'}
              {service.last_run_at ? ` · 上次 ${formatRelative(service.last_run_at)}` : ''}
              {service.window?.from && service.window?.to
                ? ` · ${formatWindow(service.window.from, service.window.to)}`
                : ''}
            </Text>
          </View>
        </Card>

        <SectionHeader
          title="手动复查"
          right={<Text style={styles.sectionHint}>from / to 优先于 days</Text>}
        />
        <Card style={styles.formCard}>
          <View style={styles.modeRow}>
            <Chip
              label="增量"
              active={mode === 'incremental'}
              onPress={() => setMode('incremental')}
            />
            <Chip
              label="全量"
              active={mode === 'full'}
              color={colors.purple}
              onPress={() => {
                setMode('full');
                setDryRun(true);
              }}
            />
            <Chip
              label="演练"
              active={dryRun}
              color={colors.amber}
              onPress={() => setDryRun((current) => !current)}
            />
          </View>

          <View style={styles.dateRow}>
            <DateTimeField
              label="开始日期"
              mode="date"
              value={fromDate}
              onChange={setFromDate}
              maximumDate={new Date()}
              style={styles.dateField}
            />
            <DateTimeField
              label="结束日期"
              mode="date"
              value={toDate}
              onChange={setToDate}
              maximumDate={new Date()}
              style={styles.dateField}
            />
          </View>

          <View style={styles.quickRow}>
            {[7, 30, 90].map((value) => (
              <Chip
                key={value}
                label={`最近 ${value} 天`}
                color={colors.blue}
                onPress={() => applyRange(value)}
              />
            ))}
          </View>

          <Text style={[styles.helpText, mode === 'full' ? { color: colors.amber } : null]}>
            {mode === 'full'
              ? '全量复查会重新检查范围内全部活动；本地已同步的会跳过，本地无记录的活动会成为候选。全量默认开启演练，关闭演练后才会真实上传。'
              : '增量复查只处理尚未同步的活动；已同步的会跳过。'}
            {dryRun ? ' 当前为演练模式，只预览不上传。' : ''}
          </Text>

          <Button
            label={`${dryRun ? '演练' : '开始'}${mode === 'full' ? '全量' : '增量'}复查`}
            icon="play"
            loading={triggering}
            onPress={() => void trigger()}
          />

          {notice ? (
            <View
              style={[
                styles.notice,
                {
                  backgroundColor: tint(
                    notice.tone === 'success' ? colors.primary : colors.red,
                    '12',
                  ),
                  borderColor: tint(
                    notice.tone === 'success' ? colors.primary : colors.red,
                    '44',
                  ),
                },
              ]}
            >
              <Ionicons
                name={notice.tone === 'success' ? 'checkmark-circle' : 'alert-circle'}
                size={15}
                color={notice.tone === 'success' ? colors.primary : colors.red}
              />
              <Text
                style={[
                  styles.noticeText,
                  { color: notice.tone === 'success' ? colors.primary : colors.red },
                ]}
              >
                {notice.text}
              </Text>
            </View>
          ) : null}
        </Card>

        <SectionHeader
          title="自动同步"
          right={
            <Text style={styles.sectionHint}>
              {schedule?.schedule.timezone ?? 'Asia/Shanghai'}
            </Text>
          }
        />
        <Card style={styles.formCard}>
          <View style={styles.scheduleTop}>
            <View style={{ flex: 1 }}>
              <Text style={styles.scheduleTitle}>自动增量同步</Text>
              <Text style={styles.scheduleDescription}>
                按指定时间每天执行一次；默认 12:00。
              </Text>
            </View>
            <Switch
              value={draftEnabled}
              onValueChange={(value) => {
                scheduleDirty.current = true;
                setDraftEnabled(value);
                setScheduleNotice(null);
              }}
              trackColor={{ false: colors.borderStrong, true: tint(colors.primary, '66') }}
              thumbColor={draftEnabled ? colors.primary : colors.textSecondary}
              ios_backgroundColor={colors.borderStrong}
            />
          </View>

          <View style={styles.timeRow}>
            <DateTimeField
              label="执行时间"
              mode="time"
              value={draftTime}
              onChange={(value) => {
                scheduleDirty.current = true;
                setDraftTime(value);
                setScheduleNotice(null);
              }}
              style={styles.timeField}
            />
            <View style={{ flex: 1.4 }}>
              <Text style={styles.fieldLabel}>下次运行</Text>
              <Text style={styles.nextRun}>
                {schedule?.schedule.enabled && schedule.next_run
                  ? formatIsoDateTime(schedule.next_run)
                  : draftEnabled
                    ? '保存后由后端计算'
                    : '自动同步已关闭'}
              </Text>
            </View>
          </View>

          {schedule?.launch_agent ? (
            <View style={styles.agentRow}>
              <Ionicons name="hardware-chip-outline" size={14} color={colors.muted} />
              <Text style={styles.agentText}>
                调度器 {schedule.launch_agent.loaded ? '已加载' : '未加载'} ·{' '}
                {schedule.launch_agent.state ?? '—'}
                {schedule.launch_agent.runs !== null &&
                schedule.launch_agent.runs !== undefined
                  ? ` · runs ${schedule.launch_agent.runs}`
                  : ''}
                {schedule.local_fire_time
                  ? ` · 本机 ${schedule.local_fire_time} 触发`
                  : ''}
              </Text>
            </View>
          ) : null}

          <Text style={styles.helpText}>
            {scheduleError
              ? scheduleError
              : '保存后会调用 PUT /api/v1/sync/schedule，由后端按本机时区调度。'}
          </Text>

          {scheduleNotice ? (
            <View style={styles.noticeInline}>
              <Ionicons
                name={scheduleNotice.tone === 'success' ? 'checkmark-circle' : 'alert-circle'}
                size={15}
                color={scheduleNotice.tone === 'success' ? colors.primary : colors.red}
              />
              <Text
                style={[
                  styles.noticeText,
                  {
                    color:
                      scheduleNotice.tone === 'success' ? colors.primary : colors.red,
                  },
                ]}
              >
                {scheduleNotice.text}
              </Text>
            </View>
          ) : null}

          <Button
            label="保存自动同步设置"
            variant="secondary"
            icon="checkmark"
            loading={scheduleSaving}
            onPress={() => void saveSchedule()}
          />
        </Card>

        <SectionHeader
          title="数据层"
          right={<Text style={styles.sectionHint}>本机 SQLite 统计</Text>}
        />
        <Card style={styles.dataCard}>
          <DataCount
            label="活动"
            value={counts.activities}
            icon="walk-outline"
            color={colors.primary}
          />
          <DataCount
            label="分段"
            value={counts.laps}
            icon="layers-outline"
            color={colors.amber}
          />
          <DataCount
            label="记录点"
            value={counts.records}
            icon="pulse-outline"
            color={colors.blue}
          />
          <DataCount
            label="每日指标"
            value={counts.daily_metrics}
            icon="calendar-outline"
            color={colors.purple}
          />
          <Text style={styles.dataLegend}>
            活动=已入库活动主记录；分段=laps；记录点=逐点采样（心率/配速等）；
            每日指标=按日健康数据（HRV/睡眠/压力/Body Battery）。
          </Text>
        </Card>

        <SectionHeader
          title="最近运行"
          right={<Text style={styles.sectionHint}>最多 10 条</Text>}
        />
        <Card style={styles.runsCard}>
          {runs.length === 0 ? (
            <Text style={styles.emptyRuns}>暂无运行记录</Text>
          ) : (
            runs.map((run, index) => {
              const tone = runTone(run);
              const duration = runSeconds(run);
              const modeLabel = runModeLabel(run);
              const dayCount = runDayCount(run);
              return (
                <View
                  key={run.run_id}
                  style={[styles.runRow, index > 0 && styles.runRowBorder]}
                >
                  <View style={styles.runTop}>
                    <View
                      style={[
                        styles.runDot,
                        {
                          backgroundColor:
                            tone.tone === 'danger'
                              ? colors.red
                              : tone.tone === 'warning'
                                ? colors.amber
                                : colors.primary,
                        },
                      ]}
                    />
                    <Text style={styles.runTime}>
                      {formatIsoDateTime(run.started_at)}
                    </Text>
                    <StatusPill label={tone.label} tone={tone.tone} />
                  </View>
                  <Text style={styles.runMeta}>
                    {dayCount ? `${dayCount} 天 · ` : ''}
                    {formatWindow(run.window_from, run.window_to)} · {modeLabel} ·{' '}
                    {run.dry_run ? '演练' : '实际上传'} · 上传 {run.uploaded} / 跳过{' '}
                    {run.skipped}
                    {run.failed ? ` / 失败 ${run.failed}` : ''}
                    {duration !== null ? ` · ${formatDuration(duration)}` : ''}
                  </Text>
                  {run.stopped_reason ? (
                    <Text style={styles.runStop}>{run.stopped_reason}</Text>
                  ) : null}
                  {index === 0 && run.report_path ? (
                    <Text style={styles.runReport} numberOfLines={2} selectable>
                      {run.report_path}
                    </Text>
                  ) : null}
                </View>
              );
            })
          )}
        </Card>

        {latestRun?.report_path || service.report_path ? (
          <Card style={styles.pathCard}>
            <Text style={styles.pathLabel}>最近报告</Text>
            <Text style={styles.pathValue} selectable numberOfLines={2}>
              {latestRun?.report_path ?? service.report_path}
            </Text>
            {service.duration_s !== undefined ? (
              <Text style={styles.pathMeta}>
                定时服务耗时 {service.duration_s.toFixed(1)}s · 退出码{' '}
                {service.exit_code ?? '—'}
                {service.ingest?.files !== undefined
                  ? ` · ingest ${service.ingest.files} 个 FIT 文件`
                  : ''}
              </Text>
            ) : null}
          </Card>
        ) : null}
      </ScrollView>
    </Screen>
  );
}

const styles = StyleSheet.create({
  content: {
    paddingHorizontal: spacing.page,
    paddingBottom: 36,
  },
  syncMetaRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 5,
    marginBottom: 10,
    paddingHorizontal: 2,
  },
  syncMetaText: {
    color: colors.muted,
    fontSize: 10.5,
  },
  syncMetaLive: {
    color: colors.primary,
    fontSize: 10.5,
    fontWeight: '600',
  },
  progressBox: {
    backgroundColor: colors.cardAlt,
    borderRadius: radius.md,
    padding: 12,
    gap: 7,
  },
  progressHeader: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
  },
  progressTitleRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 7,
  },
  progressTitle: {
    color: colors.text,
    fontSize: 12.5,
    fontWeight: '700',
  },
  progressCount: {
    color: colors.textSecondary,
    fontSize: 11.5,
    fontWeight: '600',
    fontVariant: ['tabular-nums'],
  },
  progressTrack: {
    height: 6,
    borderRadius: 3,
    backgroundColor: colors.border,
    overflow: 'hidden',
  },
  progressFill: {
    height: 6,
    borderRadius: 3,
    backgroundColor: colors.primary,
  },
  progressCurrent: {
    color: colors.textSecondary,
    fontSize: 11,
  },
  progressHint: {
    color: colors.muted,
    fontSize: 9.5,
  },
  progressStopped: {
    color: colors.muted,
    fontSize: 9.5,
    textAlign: 'center',
  },
  hero: {
    gap: 15,
  },
  heroTop: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
  },
  heroIcon: {
    width: 46,
    height: 46,
    borderRadius: 23,
    alignItems: 'center',
    justifyContent: 'center',
  },
  heroTitle: {
    color: colors.text,
    fontSize: 17,
    fontWeight: '800',
  },
  heroSub: {
    color: colors.muted,
    fontSize: 11.5,
    marginTop: 3,
    lineHeight: 16,
  },
  pauseBox: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    backgroundColor: tint(colors.amber, '12'),
    borderRadius: radius.sm,
    padding: 10,
  },
  pauseText: {
    flex: 1,
    color: colors.amber,
    fontSize: 12,
  },
  windowBox: {
    backgroundColor: colors.cardAlt,
    borderRadius: radius.md,
    paddingHorizontal: 12,
    paddingVertical: 10,
    gap: 7,
  },
  windowRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 12,
  },
  windowLabel: {
    color: colors.muted,
    fontSize: 10.5,
  },
  windowValue: {
    color: colors.text,
    fontSize: 12,
    fontWeight: '700',
    textAlign: 'right',
    flexShrink: 1,
  },
  consistencyBox: {
    backgroundColor: colors.cardAlt,
    borderRadius: radius.md,
    paddingHorizontal: 12,
    paddingVertical: 9,
    gap: 4,
  },
  consistencyTop: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
  },
  consistencyLabel: {
    color: colors.muted,
    fontSize: 10.5,
  },
  consistencyValue: {
    flex: 1,
    color: colors.text,
    fontSize: 11.5,
    fontWeight: '700',
    textAlign: 'right',
  },
  consistencyWarning: {
    color: colors.amber,
    fontSize: 11,
  },
  consistencyMeta: {
    color: colors.muted,
    fontSize: 10.5,
  },
  statRow: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: colors.cardAlt,
    borderRadius: radius.md,
    paddingVertical: 12,
  },
  statBox: {
    flex: 1,
    alignItems: 'center',
    gap: 3,
  },
  statValue: {
    color: colors.text,
    fontSize: 20,
    fontWeight: '800',
  },
  statLabel: {
    color: colors.muted,
    fontSize: 10,
  },
  statDivider: {
    width: StyleSheet.hairlineWidth,
    height: 28,
    backgroundColor: colors.borderStrong,
  },
  serviceRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    paddingTop: 2,
  },
  serviceText: {
    color: colors.muted,
    fontSize: 10.5,
    flex: 1,
    lineHeight: 15,
  },
  sectionHint: {
    color: colors.muted,
    fontSize: 10.5,
  },
  formCard: {
    gap: 13,
  },
  modeRow: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    gap: 8,
  },
  dateRow: {
    flexDirection: 'row',
    gap: 10,
  },
  dateField: {
    flex: 1,
    gap: 6,
  },
  fieldLabel: {
    color: colors.textSecondary,
    fontSize: 11,
    fontWeight: '600',
  },
  dateInput: {
    backgroundColor: colors.cardAlt,
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: colors.borderStrong,
    borderRadius: radius.sm,
    paddingHorizontal: 12,
    paddingVertical: 11,
    color: colors.text,
    fontSize: 13,
  },
  timeInput: {
    backgroundColor: colors.cardAlt,
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: colors.borderStrong,
    borderRadius: radius.sm,
    paddingHorizontal: 12,
    paddingVertical: 11,
    color: colors.text,
    fontSize: 15,
    fontWeight: '700',
    width: 110,
  },
  quickRow: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    gap: 8,
  },
  helpText: {
    color: colors.muted,
    fontSize: 10.5,
    lineHeight: 16,
  },
  notice: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    borderWidth: StyleSheet.hairlineWidth,
    borderRadius: radius.sm,
    padding: 10,
  },
  noticeInline: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
  },
  noticeText: {
    flex: 1,
    fontSize: 11.5,
    lineHeight: 16,
  },
  scheduleTop: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 14,
  },
  scheduleTitle: {
    color: colors.text,
    fontSize: 14,
    fontWeight: '700',
  },
  scheduleDescription: {
    color: colors.muted,
    fontSize: 11,
    lineHeight: 16,
    marginTop: 3,
  },
  timeRow: {
    flexDirection: 'row',
    alignItems: 'flex-start',
    gap: 14,
  },
  timeField: {
    width: 122,
  },
  nextRun: {
    color: colors.textSecondary,
    fontSize: 12,
    lineHeight: 18,
    paddingTop: 10,
  },
  agentRow: {
    flexDirection: 'row',
    alignItems: 'flex-start',
    gap: 6,
  },
  agentText: {
    color: colors.muted,
    fontSize: 10.5,
    lineHeight: 15,
    flex: 1,
  },
  dataCard: {
    paddingVertical: 6,
    gap: 0,
  },
  dataRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    paddingVertical: 9,
  },
  dataIcon: {
    width: 28,
    height: 28,
    borderRadius: 8,
    alignItems: 'center',
    justifyContent: 'center',
  },
  dataLabel: {
    flex: 1,
    color: colors.textSecondary,
    fontSize: 12.5,
  },
  dataValue: {
    color: colors.text,
    fontSize: 14,
    fontWeight: '700',
  },
  dataLegend: {
    color: colors.muted,
    fontSize: 9.5,
    lineHeight: 15,
    borderTopWidth: StyleSheet.hairlineWidth,
    borderTopColor: colors.border,
    paddingTop: 9,
    marginTop: 3,
  },
  runsCard: {
    padding: 0,
    overflow: 'hidden',
  },
  runRow: {
    paddingHorizontal: 14,
    paddingVertical: 12,
    gap: 5,
  },
  runRowBorder: {
    borderTopWidth: StyleSheet.hairlineWidth,
    borderTopColor: colors.border,
  },
  runTop: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
  },
  runDot: {
    width: 7,
    height: 7,
    borderRadius: 4,
  },
  runTime: {
    flex: 1,
    color: colors.text,
    fontSize: 12.5,
    fontWeight: '600',
  },
  runMeta: {
    color: colors.muted,
    fontSize: 10.8,
    lineHeight: 15,
    paddingLeft: 15,
  },
  runStop: {
    color: colors.amber,
    fontSize: 10.5,
    paddingLeft: 15,
  },
  runReport: {
    color: colors.muted,
    fontSize: 9.5,
    paddingLeft: 15,
    paddingTop: 2,
  },
  emptyRuns: {
    color: colors.muted,
    fontSize: 12,
    textAlign: 'center',
    paddingVertical: 26,
  },
  pathCard: {
    marginTop: 14,
    gap: 5,
  },
  pathLabel: {
    color: colors.muted,
    fontSize: 10.5,
  },
  pathValue: {
    color: colors.textSecondary,
    fontSize: 10.5,
    lineHeight: 15,
  },
  pathMeta: {
    color: colors.muted,
    fontSize: 10,
  },
});
