import { Ionicons, MaterialCommunityIcons } from '@expo/vector-icons';
import { useRouter } from 'expo-router';
import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import {
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { BarChart } from '../../src/components/charts/BarChart';
import { LineChart } from '../../src/components/charts/LineChart';
import {
  Button,
  Card,
  Chip,
  DemoBadge,
  IconCircle,
  PageHeader,
  Screen,
  SectionHeader,
  StateView,
  tint,
  type IoniconName,
} from '../../src/components/ui';
import { errorMessage } from '../../src/api/client';
import {
  activityMeta,
  currentWeekStartKey,
  currentWeekStrengthStats,
  weeklyRunStats,
  weeklyStrengthStats,
} from '../../src/lib/activity';
import {
  datesBack,
  seriesValues,
  averageOf,
  buildMetricIndex,
  latestOrToday,
  weekAverage,
} from '../../src/lib/metrics';
import {
  formatDateWithWeek,
  formatDistance,
  formatDuration,
  formatHours,
  formatInteger,
  formatPace,
  formatTime,
  paceSeconds,
  shortDateKey,
  shiftDateKey,
  todayKey,
} from '../../src/lib/format';
import { useDataClient, useSettings } from '../../src/store/settings';
import { colors, radius, spacing } from '../../src/theme';
import type { Activity, DailyMetric, StatsSummary } from '../../src/types';

type TrendKey = 'hrv' | 'sleep' | 'stress' | 'battery';

type RemoteRefreshOutcome = {
  status: string;
  retry_after_s?: number;
  errors?: string[];
};

async function collectRefreshNotice(
  tasks: Array<{ label: string; run: () => Promise<RemoteRefreshOutcome> }>,
): Promise<{ text: string; error: boolean } | null> {
  const notes: string[] = [];
  let hasError = false;
  for (const task of tasks) {
    try {
      const result = await task.run();
      if (result.status === 'throttled') {
        notes.push(`${task.label}冷却中，约 ${result.retry_after_s ?? 60}s 后可再试`);
      } else if (result.status === 'partial') {
        notes.push(`${task.label}部分未更新`);
      } else if (result.status !== 'ok') {
        notes.push(`${task.label}未完成（${result.status}）`);
      }
    } catch (taskError) {
      hasError = true;
      notes.push(`${task.label}失败：${errorMessage(taskError)}`);
    }
  }
  return notes.length > 0 ? { text: notes.join('；'), error: hasError } : null;
}

const TREND_OPTIONS: Array<{ key: TrendKey; label: string; color: string }> = [
  { key: 'hrv', label: 'HRV', color: colors.primary },
  { key: 'sleep', label: '睡眠', color: colors.purple },
  { key: 'stress', label: '压力', color: colors.amber },
  { key: 'battery', label: 'Body Battery', color: colors.blue },
];

function greeting(): string {
  const hour = new Date().getHours();
  if (hour < 6) return '夜深了';
  if (hour < 12) return '早上好';
  if (hour < 18) return '下午好';
  return '晚上好';
}

function rounded(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  return String(Math.round(value));
}

function MetricTile({
  label,
  value,
  unit,
  hint,
  color,
  spark,
}: {
  label: string;
  value: string;
  unit?: string;
  hint: string;
  color: string;
  spark: Array<number | null>;
}) {
  return (
    <Card style={styles.tile}>
      <View style={styles.tileLabelRow}>
        <View style={[styles.tileDot, { backgroundColor: color }]} />
        <Text style={styles.tileLabel}>{label}</Text>
      </View>
      <View style={styles.tileValueRow}>
        <Text style={styles.tileValue}>{value}</Text>
        {unit ? <Text style={styles.tileUnit}>{unit}</Text> : null}
      </View>
      <Text style={styles.tileHint} numberOfLines={2}>
        {hint}
      </Text>
      <LineChart
        compact
        height={38}
        series={[{ values: spark, color, fill: true }]}
      />
    </Card>
  );
}

function WeeklySummaryCard({
  icon,
  accent,
  title,
  value,
  unit,
  subline,
  delta,
  chartData,
  chartFormat,
}: {
  icon: ReactNode;
  accent: string;
  title: string;
  value: string;
  unit: string;
  subline: string;
  delta: number | null;
  chartData: Array<{
    label: string;
    value: number;
    color: string;
    highlight?: boolean;
  }>;
  chartFormat: (value: number) => string;
}) {
  return (
    <Card style={styles.weeklyCard}>
      <View style={styles.weeklyHeader}>
        <View style={[styles.weeklyIcon, { backgroundColor: tint(accent, '18') }]}>
          {icon}
        </View>
        <Text style={styles.weeklyTitle}>{title}</Text>
        {delta !== null ? (
          <View
            style={[
              styles.deltaPill,
              {
                backgroundColor: tint(
                  delta >= 0 ? colors.primary : colors.orange,
                  '1F',
                ),
              },
            ]}
          >
            <Ionicons
              name={delta >= 0 ? 'trending-up' : 'trending-down'}
              size={14}
              color={delta >= 0 ? colors.primary : colors.orange}
            />
            <Text
              style={[
                styles.deltaText,
                { color: delta >= 0 ? colors.primary : colors.orange },
              ]}
            >
              {delta >= 0 ? '+' : ''}
              {delta.toFixed(0)}%
            </Text>
          </View>
        ) : null}
      </View>
      <View style={styles.weeklyValueRow}>
        <Text style={styles.weeklyValue}>{value}</Text>
        <Text style={styles.weeklyUnit}>{unit}</Text>
      </View>
      <Text style={styles.weeklySub}>{subline}</Text>
      <BarChart
        data={chartData}
        height={104}
        showValues
        formatValue={chartFormat}
      />
    </Card>
  );
}

export default function DashboardScreen() {
  const router = useRouter();
  const client = useDataClient();
  const { demoMode, setDemoMode } = useSettings();
  const [metrics, setMetrics] = useState<DailyMetric[]>([]);
  const [activities, setActivities] = useState<Activity[]>([]);
  const [strengthSummary, setStrengthSummary] = useState<StatsSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [lastUpdatedAt, setLastUpdatedAt] = useState<Date | null>(null);
  const [refreshNotice, setRefreshNotice] = useState<{
    text: string;
    error: boolean;
  } | null>(null);
  const [trend, setTrend] = useState<TrendKey>('hrv');

  const load = useCallback(
    async (refresh: boolean) => {
      const startedAt = Date.now();
      if (refresh) setRefreshing(true);
      else setLoading(true);
      setError(null);
      try {
        if (refresh) {
          // 先只读拉取 CN 今天/昨天指标与活动（各自 60s 冷却），再重读本地概览。
          const notice = await collectRefreshNotice([
            {
              label: '今日指标',
              run: () => client.refreshDailyMetrics(2),
            },
            {
              label: '今日活动',
              run: () => client.refreshRecentActivities(2),
            },
          ]);
          setRefreshNotice(notice);
        }
        const today = todayKey();
        const strengthPromise = client
          .getStatsSummary({
            from: currentWeekStartKey(),
            to: today,
            type: 'strength',
          })
          .catch(() => null);
        const [metricsResponse, activitiesResponse, strengthResponse] =
          await Promise.all([
            client.getDailyMetrics({
              from: shiftDateKey(today, -34),
              to: today,
              limit: 5000,
            }),
            client.getActivities({
              from: shiftDateKey(today, -34),
              to: today,
              limit: 300,
            }),
            strengthPromise,
          ]);
        setMetrics(metricsResponse.metrics);
        setActivities(activitiesResponse.activities);
        setStrengthSummary(strengthResponse);
        setLastUpdatedAt(new Date());
      } catch (loadError) {
        setError(errorMessage(loadError));
      } finally {
        if (refresh) {
          const remaining = 750 - (Date.now() - startedAt);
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

  const index = useMemo(() => buildMetricIndex(metrics), [metrics]);
  const weekly = useMemo(() => weeklyRunStats(activities, 4), [activities]);
  const currentWeek = weekly[weekly.length - 1];
  const previousWeek = weekly[weekly.length - 2];

  const hrvPoint = latestOrToday(index, 'hrv_last_night_avg');
  const sleepPoint = latestOrToday(index, 'sleep_total_s');
  const stressPoint = latestOrToday(index, 'stress_overall');
  const batteryPoint = latestOrToday(index, 'body_battery_high');
  const batteryLowPoint = latestOrToday(index, 'body_battery_low');

  const hrvWeek = weekAverage(index, 'hrv_last_night_avg');
  const sleepWeek = weekAverage(index, 'sleep_total_s');
  const stressWeek = weekAverage(index, 'stress_overall');
  const batteryWeek = weekAverage(index, 'body_battery_high');

  const hrvSpark = seriesValues(index, 'hrv_last_night_avg', 14);
  const sleepSpark = seriesValues(index, 'sleep_total_s', 14, (value) => value / 3600);
  const stressSpark = seriesValues(index, 'stress_overall', 14);
  const batterySpark = seriesValues(index, 'body_battery_high', 14);

  const hrvValues = seriesValues(index, 'hrv_last_night_avg', 14);
  const sleepValues = seriesValues(index, 'sleep_total_s', 14, (value) => value / 3600);
  const stressValues = seriesValues(index, 'stress_overall', 14);
  const batteryHighValues = seriesValues(index, 'body_battery_high', 14);
  const batteryLowValues = seriesValues(index, 'body_battery_low', 14);
  const trendLabels = datesBack(14).map(shortDateKey);

  const trendMeta = {
    hrv: {
      latest: hrvPoint ? rounded(hrvPoint.value) : '—',
      unit: 'ms',
      average: averageOf(hrvValues),
    },
    sleep: {
      latest: sleepPoint ? (sleepPoint.value / 3600).toFixed(1) : '—',
      unit: 'h',
      average: averageOf(sleepValues),
    },
    stress: {
      latest: stressPoint ? rounded(stressPoint.value) : '—',
      unit: '',
      average: averageOf(stressValues),
    },
    battery: {
      latest: batteryPoint ? rounded(batteryPoint.value) : '—',
      unit: '',
      average: averageOf(batteryHighValues),
    },
  }[trend];

  const weekDelta =
    currentWeek && previousWeek && previousWeek.km > 0
      ? ((currentWeek.km - previousWeek.km) / previousWeek.km) * 100
      : null;

  const strengthWeekly = useMemo(
    () => weeklyStrengthStats(activities, 4),
    [activities],
  );
  const strengthFallback = useMemo(
    () => currentWeekStrengthStats(activities),
    [activities],
  );
  const strength = useMemo(() => {
    const fromApi = strengthSummary?.strength
      ? strengthSummary.strength
      : strengthSummary
        ? {
            count: strengthSummary.count,
            duration_s: strengthSummary.duration_s,
            calories: strengthSummary.calories,
            calories_count: strengthSummary.calories_count ?? 0,
            calories_missing: strengthSummary.calories_missing ?? 0,
          }
        : null;
    if (fromApi && fromApi.count >= strengthFallback.count) {
      return fromApi;
    }
    return strengthFallback;
  }, [strengthSummary, strengthFallback]);
  const previousStrengthWeek = strengthWeekly[strengthWeekly.length - 2];
  const strengthDelta =
    previousStrengthWeek && previousStrengthWeek.count > 0
      ? ((strength.count - previousStrengthWeek.count) /
          previousStrengthWeek.count) *
        100
      : null;
  const strengthSubline =
    strength.count === 0
      ? '本周暂无力量训练记录'
      : strength.calories_count === 0
        ? `${formatHours(strength.duration_s)} h · 热量暂无（${strength.count} 条均无 calories）`
        : `${formatHours(strength.duration_s)} h · ${formatInteger(
            strength.calories,
          )} kcal${
            strength.calories_missing > 0
              ? `（${strength.calories_count}/${strength.count} 条有热量）`
              : ''
          }`;
  const runSubline = `${currentWeek?.count ?? 0} 次跑步${
    previousWeek ? ` · 上周 ${previousWeek.km.toFixed(1)} km` : ''
  }`;

  const hasData = metrics.length > 0 || activities.length > 0;
  const demoExtra = !demoMode ? (
    <Button
      label="使用演示数据"
      variant="ghost"
      onPress={() => {
        void setDemoMode(true);
      }}
    />
  ) : null;

  if (loading && !hasData) {
    return (
      <Screen>
        <PageHeader title="概览" subtitle={greeting()} />
        <StateView loading />
      </Screen>
    );
  }

  if (error && !hasData) {
    return (
      <Screen>
        <PageHeader title="概览" subtitle={greeting()} />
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
              {demoExtra}
            </>
          }
        />
      </Screen>
    );
  }

  return (
    <Screen>
      <PageHeader
        title="概览"
        subtitle={`${formatDateWithWeek(Math.floor(Date.now() / 1000))} · ${greeting()}`}
        right={demoMode ? <DemoBadge /> : undefined}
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
        <View style={styles.refreshMetaRow}>
          <Ionicons
            name={refreshing ? 'sync-outline' : 'checkmark-circle-outline'}
            size={14}
            color={refreshing ? colors.blue : colors.muted}
          />
          <Text style={styles.refreshMeta}>
            {refreshing
              ? '正在刷新概览…'
              : lastUpdatedAt
                ? `更新于 ${formatTime(Math.floor(lastUpdatedAt.getTime() / 1000))}`
                : '尚未更新'}
          </Text>
        </View>
        {refreshNotice ? (
          <View style={styles.refreshNoticeRow}>
            <Ionicons
              name={refreshNotice.error ? 'warning-outline' : 'information-circle-outline'}
              size={14}
              color={refreshNotice.error ? colors.red : colors.amber}
            />
            <Text
              style={[
                styles.refreshNoticeText,
                { color: refreshNotice.error ? colors.red : colors.amber },
              ]}
            >
              {refreshNotice.text}
            </Text>
          </View>
        ) : null}
        {demoMode ? (
          <Pressable
            style={styles.demoBanner}
            onPress={() => router.push('/settings')}
          >
            <Ionicons name="flask-outline" size={16} color={colors.amber} />
            <Text style={styles.demoBannerText}>
              当前为演示数据，点此连接本地 Garmin Bridge API
            </Text>
            <Ionicons name="chevron-forward" size={16} color={colors.amber} />
          </Pressable>
        ) : null}

        {error ? (
          <View style={styles.inlineError}>
            <Ionicons name="warning-outline" size={15} color={colors.red} />
            <Text style={styles.inlineErrorText}>{error}</Text>
          </View>
        ) : null}

        <View style={styles.weeklyGroup}>
          <WeeklySummaryCard
            icon={<MaterialCommunityIcons name="run-fast" size={21} color={colors.primary} />}
            accent={colors.primary}
            title="本周跑量"
            value={currentWeek ? currentWeek.km.toFixed(1) : '0.0'}
            unit="km"
            subline={runSubline}
            delta={weekDelta}
            chartData={weekly.map((item) => ({
              label: item.label,
              value: item.km,
              color: item.isCurrent ? colors.primary : colors.borderStrong,
              highlight: item.isCurrent,
            }))}
            chartFormat={(value) => value.toFixed(1)}
          />
          <WeeklySummaryCard
            icon={<Ionicons name="barbell-outline" size={19} color={colors.amber} />}
            accent={colors.amber}
            title="本周力量训练"
            value={String(strength.count)}
            unit="次"
            subline={strengthSubline}
            delta={strengthDelta}
            chartData={strengthWeekly.map((item) => ({
              label: item.label,
              value: item.count,
              color: item.isCurrent ? colors.amber : colors.borderStrong,
              highlight: item.isCurrent,
            }))}
            chartFormat={(value) => String(Math.round(value))}
          />
        </View>

        <SectionHeader title="今日恢复" right={<Text style={styles.sectionHint}>今日 / 本周</Text>} />
        <View style={styles.tileGrid}>
          <MetricTile
            label="HRV"
            value={hrvPoint ? rounded(hrvPoint.value) : '—'}
            unit="ms"
            hint={`${hrvPoint?.isToday ? '今日' : hrvPoint ? `最近 ${shortDateKey(hrvPoint.date)}` : '暂无'} · 本周均值 ${
              hrvWeek === null ? '—' : Math.round(hrvWeek)
            } ms`}
            color={colors.primary}
            spark={hrvSpark}
          />
          <MetricTile
            label="睡眠"
            value={sleepPoint ? formatHours(sleepPoint.value) : '—'}
            unit="h"
            hint={`${sleepPoint?.isToday ? '今日' : sleepPoint ? `最近 ${shortDateKey(sleepPoint.date)}` : '暂无'} · 本周均值 ${
              sleepWeek === null ? '—' : formatHours(sleepWeek)
            } h`}
            color={colors.purple}
            spark={sleepSpark}
          />
          <MetricTile
            label="压力"
            value={stressPoint ? rounded(stressPoint.value) : '—'}
            hint={`${stressPoint?.isToday ? '今日' : stressPoint ? `最近 ${shortDateKey(stressPoint.date)}` : '暂无'} · 本周均值 ${
              stressWeek === null ? '—' : Math.round(stressWeek)
            }`}
            color={colors.amber}
            spark={stressSpark}
          />
          <MetricTile
            label="Body Battery"
            value={batteryPoint ? rounded(batteryPoint.value) : '—'}
            hint={`今日峰值 · 低值 ${batteryLowPoint ? rounded(batteryLowPoint.value) : '—'} · 本周均值 ${
              batteryWeek === null ? '—' : Math.round(batteryWeek)
            }`}
            color={colors.blue}
            spark={batterySpark}
          />
        </View>

        <SectionHeader title="趋势" right={<Text style={styles.sectionHint}>最近 14 天</Text>} />
        <Card>
          <View style={styles.chipRow}>
            {TREND_OPTIONS.map((option) => (
              <Chip
                key={option.key}
                label={option.label}
                active={trend === option.key}
                color={option.color}
                onPress={() => setTrend(option.key)}
              />
            ))}
          </View>
          <View style={styles.trendSummary}>
            <View style={styles.trendSummaryLeft}>
              <Text style={styles.trendValue}>{trendMeta.latest}</Text>
              {trendMeta.unit ? (
                <Text style={styles.trendUnit}>{trendMeta.unit}</Text>
              ) : null}
            </View>
            <Text style={styles.trendAvg}>
              14 天均值{' '}
              {trendMeta.average === null
                ? '—'
                : `${Math.round(trendMeta.average * 10) / 10}${trendMeta.unit}`}
            </Text>
          </View>

          {trend === 'sleep' ? (
            <BarChart
              data={sleepValues.map((value, itemIndex) => ({
                label: trendLabels[itemIndex],
                value: value ?? 0,
                color:
                  itemIndex === sleepValues.length - 1 ? colors.purple : tint(colors.purple, '55'),
                highlight: itemIndex === sleepValues.length - 1,
              }))}
              height={168}
              labelEvery={2}
              showValues={false}
            />
          ) : trend === 'battery' ? (
            <LineChart
              series={[
                {
                  values: batteryHighValues,
                  color: colors.blue,
                  name: '峰值',
                  fill: true,
                },
                {
                  values: batteryLowValues,
                  color: colors.textSecondary,
                  name: '低值',
                },
              ]}
              labels={trendLabels}
              height={190}
            />
          ) : (
            <LineChart
              series={[
                {
                  values: trend === 'hrv' ? hrvValues : stressValues,
                  color: trend === 'hrv' ? colors.primary : colors.amber,
                  fill: true,
                },
              ]}
              labels={trendLabels}
              height={182}
            />
          )}
        </Card>

        <SectionHeader
          title="最近活动"
          right={
            <Pressable onPress={() => router.push('/activities')} hitSlop={8}>
              <Text style={styles.link}>全部</Text>
            </Pressable>
          }
        />
        <Card style={styles.recentCard}>
          {activities.slice(0, 3).map((activity, itemIndex) => {
            const meta = activityMeta(activity.activity_type);
            const pace = paceSeconds(activity.duration_s, activity.distance_m);
            return (
              <Pressable
                key={activity.activity_id}
                onPress={() =>
                  router.push({
                    pathname: '/activity/[id]',
                    params: { id: String(activity.activity_id) },
                  })
                }
                style={({ pressed }) => [
                  styles.recentRow,
                  itemIndex > 0 && styles.recentRowBorder,
                  pressed && { opacity: 0.7 },
                ]}
              >
                <IconCircle
                  icon={meta.icon as IoniconName}
                  color={meta.color}
                  size={42}
                />
                <View style={styles.recentInfo}>
                  <Text style={styles.recentName} numberOfLines={1}>
                    {activity.name ?? meta.label}
                  </Text>
                  <Text style={styles.recentMeta}>
                    {formatDateWithWeek(activity.start_time_utc)}{' '}
                    {formatTime(activity.start_time_utc)} · {meta.label}
                  </Text>
                </View>
                <View style={styles.recentRight}>
                  <Text style={styles.recentDistance}>
                    {formatDistance(activity.distance_m)}{' '}
                    <Text style={styles.recentUnit}>km</Text>
                  </Text>
                  <Text style={styles.recentDuration}>
                    {activity.distance_m && activity.distance_m > 0
                      ? formatPace(pace)
                      : formatDuration(activity.duration_s)}
                  </Text>
                </View>
                <Ionicons name="chevron-forward" size={16} color={colors.muted} />
              </Pressable>
            );
          })}
        </Card>
      </ScrollView>
    </Screen>
  );
}

const styles = StyleSheet.create({
  content: {
    paddingHorizontal: spacing.page,
    paddingBottom: 36,
  },
  refreshMetaRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 5,
    marginBottom: 10,
    paddingHorizontal: 2,
  },
  refreshMeta: {
    color: colors.muted,
    fontSize: 10.5,
  },
  refreshNoticeRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    marginTop: -4,
    marginBottom: 10,
    paddingHorizontal: 2,
  },
  refreshNoticeText: {
    flex: 1,
    fontSize: 11.5,
    lineHeight: 16,
  },
  demoBanner: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    paddingHorizontal: 14,
    paddingVertical: 11,
    borderRadius: radius.md,
    backgroundColor: tint(colors.amber, '12'),
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: tint(colors.amber, '44'),
    marginBottom: 14,
  },
  demoBannerText: {
    flex: 1,
    color: colors.amber,
    fontSize: 12.5,
  },
  inlineError: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    backgroundColor: tint(colors.red, '12'),
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: tint(colors.red, '44'),
    borderRadius: radius.md,
    padding: 12,
    marginBottom: 14,
  },
  inlineErrorText: {
    flex: 1,
    color: colors.red,
    fontSize: 12,
  },
  weeklyGroup: {
    gap: 12,
  },
  weeklyCard: {
    gap: 9,
  },
  weeklyHeader: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 9,
  },
  weeklyIcon: {
    width: 38,
    height: 38,
    borderRadius: 12,
    alignItems: 'center',
    justifyContent: 'center',
  },
  weeklyTitle: {
    flex: 1,
    color: colors.text,
    fontSize: 14,
    fontWeight: '700',
    letterSpacing: 0.2,
  },
  weeklyValueRow: {
    flexDirection: 'row',
    alignItems: 'flex-end',
    gap: 6,
    marginTop: 1,
  },
  weeklyValue: {
    color: colors.text,
    fontSize: 42,
    fontWeight: '800',
    letterSpacing: -1.2,
    lineHeight: 46,
  },
  weeklyUnit: {
    color: colors.textSecondary,
    fontSize: 14,
    fontWeight: '600',
    paddingBottom: 6,
  },
  weeklySub: {
    color: colors.muted,
    fontSize: 12,
    lineHeight: 17,
    minHeight: 34,
  },
  hero: {
    overflow: 'hidden',
    paddingBottom: 6,
    backgroundColor: colors.card,
  },
  heroGlow: {
    position: 'absolute',
    width: 190,
    height: 190,
    borderRadius: 95,
    backgroundColor: tint(colors.primary, '12'),
    top: -80,
    right: -60,
  },
  heroTop: {
    flexDirection: 'row',
    alignItems: 'flex-start',
    justifyContent: 'space-between',
    gap: 12,
  },
  eyebrow: {
    color: colors.textSecondary,
    fontSize: 12,
    fontWeight: '600',
    letterSpacing: 0.4,
  },
  heroValueRow: {
    flexDirection: 'row',
    alignItems: 'flex-end',
    gap: 7,
    marginTop: 6,
  },
  heroValue: {
    color: colors.text,
    fontSize: 44,
    fontWeight: '800',
    letterSpacing: -1.4,
    lineHeight: 48,
  },
  heroUnit: {
    color: colors.textSecondary,
    fontSize: 15,
    fontWeight: '600',
    paddingBottom: 7,
  },
  heroSub: {
    color: colors.muted,
    fontSize: 12.5,
    marginTop: 3,
  },
  deltaPill: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 4,
    borderRadius: radius.pill,
    paddingHorizontal: 10,
    paddingVertical: 6,
  },
  deltaText: {
    fontSize: 12,
    fontWeight: '700',
  },
  strengthCard: {
    gap: 12,
    backgroundColor: colors.card,
  },
  strengthHeader: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
  },
  strengthIcon: {
    width: 38,
    height: 38,
    borderRadius: 12,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: tint(colors.amber, '18'),
  },
  strengthEyebrow: {
    color: colors.text,
    fontSize: 14,
    fontWeight: '700',
  },
  strengthSub: {
    color: colors.muted,
    fontSize: 10.5,
    marginTop: 3,
  },
  strengthRow: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: colors.cardAlt,
    borderRadius: radius.md,
    paddingVertical: 12,
  },
  strengthCell: {
    flex: 1,
    alignItems: 'center',
    gap: 3,
  },
  strengthValue: {
    color: colors.text,
    fontSize: 21,
    fontWeight: '800',
    fontVariant: ['tabular-nums'],
  },
  strengthLabel: {
    color: colors.muted,
    fontSize: 10,
  },
  strengthDivider: {
    width: StyleSheet.hairlineWidth,
    height: 28,
    backgroundColor: colors.borderStrong,
  },
  strengthHint: {
    color: colors.muted,
    fontSize: 10,
    lineHeight: 15,
  },
  sectionHint: {
    color: colors.muted,
    fontSize: 11.5,
  },
  tileGrid: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    justifyContent: 'space-between',
    gap: 12,
  },
  tile: {
    width: '48%',
    paddingVertical: 14,
    paddingHorizontal: 14,
  },
  tileLabelRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
  },
  tileDot: {
    width: 6,
    height: 6,
    borderRadius: 3,
  },
  tileLabel: {
    color: colors.textSecondary,
    fontSize: 12,
    fontWeight: '600',
  },
  tileValueRow: {
    flexDirection: 'row',
    alignItems: 'flex-end',
    gap: 4,
    marginTop: 8,
  },
  tileValue: {
    color: colors.text,
    fontSize: 27,
    fontWeight: '800',
    letterSpacing: -0.6,
    lineHeight: 30,
  },
  tileUnit: {
    color: colors.muted,
    fontSize: 12,
    fontWeight: '600',
    paddingBottom: 4,
  },
  tileHint: {
    color: colors.muted,
    fontSize: 10.5,
    lineHeight: 15,
    marginTop: 5,
    minHeight: 30,
  },
  chipRow: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    gap: 8,
  },
  trendSummary: {
    flexDirection: 'row',
    alignItems: 'flex-end',
    justifyContent: 'space-between',
    marginTop: 18,
    marginBottom: 4,
    gap: 12,
  },
  trendSummaryLeft: {
    flexDirection: 'row',
    alignItems: 'flex-end',
    gap: 5,
  },
  trendValue: {
    color: colors.text,
    fontSize: 30,
    fontWeight: '800',
    letterSpacing: -0.6,
    lineHeight: 33,
  },
  trendUnit: {
    color: colors.muted,
    fontSize: 12,
    fontWeight: '600',
    paddingBottom: 5,
  },
  trendAvg: {
    color: colors.muted,
    fontSize: 11.5,
    paddingBottom: 6,
  },
  link: {
    color: colors.primary,
    fontSize: 13,
    fontWeight: '600',
  },
  recentCard: {
    padding: 0,
    overflow: 'hidden',
  },
  recentRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    paddingHorizontal: 14,
    paddingVertical: 13,
  },
  recentRowBorder: {
    borderTopWidth: StyleSheet.hairlineWidth,
    borderTopColor: colors.border,
  },
  recentInfo: {
    flex: 1,
    gap: 3,
  },
  recentName: {
    color: colors.text,
    fontSize: 14.5,
    fontWeight: '600',
  },
  recentMeta: {
    color: colors.muted,
    fontSize: 11.5,
  },
  recentRight: {
    alignItems: 'flex-end',
    gap: 3,
  },
  recentDistance: {
    color: colors.text,
    fontSize: 14,
    fontWeight: '700',
  },
  recentUnit: {
    color: colors.muted,
    fontSize: 10,
    fontWeight: '500',
  },
  recentDuration: {
    color: colors.muted,
    fontSize: 11.5,
  },
});
