import { Ionicons } from '@expo/vector-icons';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { LineChart } from '../../src/components/charts/LineChart';
import {
  Button,
  Card,
  IconCircle,
  Screen,
  SectionHeader,
  StateView,
  StatusPill,
  type IoniconName,
} from '../../src/components/ui';
import { errorMessage } from '../../src/api/client';
import { activityMeta } from '../../src/lib/activity';
import {
  formatDateTime,
  formatDistance,
  formatDuration,
  formatElapsed,
  formatInteger,
  formatPace,
  formatSpeedKmh,
  paceSeconds,
} from '../../src/lib/format';
import { useDataClient } from '../../src/store/settings';
import { colors, radius, spacing } from '../../src/theme';
import type { Activity, TrackRecord } from '../../src/types';

function sampleRecords(records: TrackRecord[], maxPoints: number): TrackRecord[] {
  if (records.length <= maxPoints) return records;
  const step = (records.length - 1) / (maxPoints - 1);
  const sampled: TrackRecord[] = [];
  for (let i = 0; i < maxPoints; i += 1) {
    sampled.push(records[Math.round(i * step)]);
  }
  return sampled;
}

function MetricCell({
  label,
  value,
  unit,
  accent,
}: {
  label: string;
  value: string;
  unit?: string;
  accent?: string;
}) {
  return (
    <View style={styles.metricCell}>
      <Text style={styles.metricLabel}>{label}</Text>
      <Text style={[styles.metricValue, accent ? { color: accent } : null]}>
        {value}
        {unit ? <Text style={styles.metricUnit}> {unit}</Text> : null}
      </Text>
    </View>
  );
}

export default function ActivityDetailScreen() {
  const router = useRouter();
  const params = useLocalSearchParams<{ id?: string | string[] }>();
  const activityId = Array.isArray(params.id) ? params.id[0] : params.id;
  const client = useDataClient();
  const [activity, setActivity] = useState<Activity | null>(null);
  const [records, setRecords] = useState<TrackRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(
    async (refresh: boolean) => {
      if (!activityId) {
        setError('缺少活动 ID');
        setLoading(false);
        return;
      }
      if (refresh) setRefreshing(true);
      else setLoading(true);
      setError(null);
      try {
        const [activityResponse, recordsResponse] = await Promise.all([
          client.getActivity(activityId),
          client.getRecords(activityId, { limit: 10000 }),
        ]);
        setActivity(activityResponse);
        setRecords(recordsResponse.records);
      } catch (loadError) {
        setError(errorMessage(loadError));
      } finally {
        setLoading(false);
        setRefreshing(false);
      }
    },
    [activityId, client],
  );

  useEffect(() => {
    void load(false);
  }, [load]);

  const meta = activityMeta(activity?.activity_type);
  const pace = paceSeconds(activity?.duration_s, activity?.distance_m);
  const laps = activity?.laps ?? [];

  const sampled = useMemo(() => sampleRecords(records, 280), [records]);
  const startTime = activity?.start_time_utc ?? sampled[0]?.timestamp_utc ?? 0;

  const hrPoints = sampled.filter(
    (record) => record.heart_rate !== null && record.heart_rate > 30,
  );
  const hrValues = hrPoints.map((record) => record.heart_rate as number);
  const hrLabels = hrPoints.map((record) =>
    formatElapsed((record.timestamp_utc ?? startTime) - startTime),
  );

  const speedPoints = sampled.filter(
    (record) => record.speed_mps !== null && record.speed_mps >= 0.5,
  );
  const isCycling = activity?.activity_type === 'cycling';
  const speedValues = speedPoints.map((record) => {
    const speed = record.speed_mps as number;
    if (isCycling) return speed * 3.6;
    const paceValue = 1000 / speed;
    return paceValue >= 120 && paceValue <= 1200 ? paceValue : null;
  });
  const speedLabels = speedPoints.map((record) =>
    formatElapsed((record.timestamp_utc ?? startTime) - startTime),
  );

  const cadenceValues = records
    .map((record) => record.cadence)
    .filter((value): value is number => value !== null && value > 0);
  const avgCadence = cadenceValues.length
    ? cadenceValues.reduce((sum, value) => sum + value, 0) / cadenceValues.length
    : null;

  const showHrChart = hrValues.length >= 5;
  const showSpeedChart = speedValues.filter((value) => value !== null).length >= 10;

  if (loading && !activity) {
    return (
      <Screen>
        <View style={styles.navBar}>
          <Pressable onPress={() => router.back()} style={styles.navButton}>
            <Ionicons name="chevron-back" size={22} color={colors.text} />
          </Pressable>
          <Text style={styles.navTitle}>活动详情</Text>
          <View style={styles.navSpacer} />
        </View>
        <StateView loading />
      </Screen>
    );
  }

  if (error && !activity) {
    return (
      <Screen>
        <View style={styles.navBar}>
          <Pressable onPress={() => router.back()} style={styles.navButton}>
            <Ionicons name="chevron-back" size={22} color={colors.text} />
          </Pressable>
          <Text style={styles.navTitle}>活动详情</Text>
          <View style={styles.navSpacer} />
        </View>
        <StateView error={error} onRetry={() => void load(false)} />
      </Screen>
    );
  }

  if (!activity) return null;

  return (
    <Screen>
      <View style={styles.navBar}>
        <Pressable onPress={() => router.back()} style={styles.navButton}>
          <Ionicons name="chevron-back" size={22} color={colors.text} />
        </Pressable>
        <Text style={styles.navTitle}>活动详情</Text>
        <View style={styles.navSpacer} />
      </View>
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
        {error ? (
          <View style={styles.inlineError}>
            <Ionicons name="warning-outline" size={15} color={colors.red} />
            <Text style={styles.inlineErrorText}>{error}</Text>
          </View>
        ) : null}

        <Card style={styles.hero}>
          <View style={styles.heroTop}>
            <IconCircle icon={meta.icon as IoniconName} color={meta.color} size={46} />
            <View style={styles.heroInfo}>
              <Text style={styles.heroName}>{activity.name ?? meta.label}</Text>
              <Text style={styles.heroMeta}>
                {formatDateTime(activity.start_time_utc)} · {meta.label}
              </Text>
            </View>
            <StatusPill label="CN" tone="muted" />
          </View>
          <View style={styles.heroStats}>
            <View style={styles.heroStat}>
              <Text style={styles.heroStatValue}>
                {formatDistance(activity.distance_m)}
                <Text style={styles.heroStatUnit}> km</Text>
              </Text>
              <Text style={styles.heroStatLabel}>距离</Text>
            </View>
            <View style={styles.heroDivider} />
            <View style={styles.heroStat}>
              <Text style={styles.heroStatValue}>{formatDuration(activity.duration_s)}</Text>
              <Text style={styles.heroStatLabel}>时长</Text>
            </View>
            <View style={styles.heroDivider} />
            <View style={styles.heroStat}>
              <Text style={styles.heroStatValue}>
                {activity.activity_type === 'cycling'
                  ? formatSpeedKmh(activity.avg_speed_mps)
                  : formatPace(pace)}
              </Text>
              <Text style={styles.heroStatLabel}>
                {activity.activity_type === 'cycling' ? '平均速度' : '配速'}
              </Text>
            </View>
          </View>
        </Card>

        <SectionHeader title="核心指标" />
        <Card style={styles.metricGrid}>
          <MetricCell label="距离" value={formatDistance(activity.distance_m)} unit="km" />
          <MetricCell label="时长" value={formatDuration(activity.duration_s)} />
          <MetricCell
            label={activity.activity_type === 'cycling' ? '平均速度' : '配速'}
            value={
              activity.activity_type === 'cycling'
                ? `${formatSpeedKmh(activity.avg_speed_mps)}`
                : formatPace(pace)
            }
            unit={activity.activity_type === 'cycling' ? 'km/h' : undefined}
            accent={colors.primary}
          />
          <MetricCell
            label="平均心率"
            value={activity.avg_hr ? String(Math.round(activity.avg_hr)) : '—'}
            unit="bpm"
            accent={colors.pink}
          />
          <MetricCell
            label="最大心率"
            value={activity.max_hr ? String(Math.round(activity.max_hr)) : '—'}
            unit="bpm"
          />
          <MetricCell
            label="卡路里"
            value={activity.calories ? String(Math.round(activity.calories)) : '—'}
            unit="kcal"
          />
          <MetricCell
            label="累计爬升"
            value={activity.elevation_gain_m ? String(Math.round(activity.elevation_gain_m)) : '—'}
            unit="m"
          />
          <MetricCell
            label="累计下降"
            value={activity.elevation_loss_m ? String(Math.round(activity.elevation_loss_m)) : '—'}
            unit="m"
          />
          <MetricCell
            label={avgCadence ? '平均步频' : '记录点'}
            value={avgCadence ? String(Math.round(avgCadence)) : formatInteger(activity.record_count)}
            unit={avgCadence ? 'spm' : '点'}
          />
        </Card>

        {showHrChart ? (
          <>
            <SectionHeader
              title="心率曲线"
              right={
                <Text style={styles.sectionHint}>
                  平均 {activity.avg_hr ? Math.round(activity.avg_hr) : '—'} · 最大{' '}
                  {activity.max_hr ? Math.round(activity.max_hr) : '—'} bpm
                </Text>
              }
            />
            <Card>
              <LineChart
                series={[{ values: hrValues, color: colors.pink, fill: true }]}
                labels={hrLabels}
                height={196}
                min={Math.max(60, Math.min(...hrValues) - 12)}
                max={Math.max(...hrValues) + 8}
              />
            </Card>
          </>
        ) : null}

        {showSpeedChart ? (
          <>
            <SectionHeader
              title={isCycling ? '速度曲线' : '配速曲线'}
              right={
                <Text style={styles.sectionHint}>
                  {isCycling ? '越高越快' : '数值越低越快'}
                </Text>
              }
            />
            <Card>
              <LineChart
                series={[
                  {
                    values: speedValues,
                    color: colors.primary,
                    fill: true,
                  },
                ]}
                labels={speedLabels}
                height={196}
                formatValue={
                  isCycling ? (value) => value.toFixed(0) : (value) => formatPace(value)
                }
              />
            </Card>
          </>
        ) : null}

        {laps.length > 0 ? (
          <>
            <SectionHeader
              title="分段"
              right={<Text style={styles.sectionHint}>{laps.length} 圈</Text>}
            />
            <Card style={styles.table}>
              <View style={styles.tableHeader}>
                <Text style={[styles.tableHeaderText, styles.colIndex]}>圈</Text>
                <Text style={[styles.tableHeaderText, styles.colDistance]}>距离</Text>
                <Text style={[styles.tableHeaderText, styles.colDuration]}>用时</Text>
                <Text style={[styles.tableHeaderText, styles.colPace]}>配速</Text>
                <Text style={[styles.tableHeaderText, styles.colHr]}>心率</Text>
                <Text style={[styles.tableHeaderText, styles.colAscent]}>爬升</Text>
              </View>
              {laps.map((lap, index) => {
                const lapPace = paceSeconds(lap.duration_s, lap.distance_m);
                return (
                  <View
                    key={`${lap.lap_index}-${index}`}
                    style={[styles.tableRow, index > 0 && styles.tableRowBorder]}
                  >
                    <Text style={[styles.tableCell, styles.colIndex]}>
                      {lap.lap_index + 1}
                    </Text>
                    <Text style={[styles.tableCell, styles.colDistance]}>
                      {lap.distance_m ? formatDistance(lap.distance_m) : '—'}
                    </Text>
                    <Text style={[styles.tableCell, styles.colDuration]}>
                      {formatDuration(lap.duration_s)}
                    </Text>
                    <Text style={[styles.tableCell, styles.colPace]}>
                      {formatPace(lapPace)}
                    </Text>
                    <Text style={[styles.tableCell, styles.colHr]}>
                      {lap.avg_hr ? Math.round(lap.avg_hr) : '—'}
                    </Text>
                    <Text style={[styles.tableCell, styles.colAscent]}>
                      {lap.ascent_m ? Math.round(lap.ascent_m) : '—'}
                    </Text>
                  </View>
                );
              })}
            </Card>
          </>
        ) : null}

        <Text style={styles.source}>
          来源 Garmin CN · {formatInteger(activity.record_count)} 个记录点
          {activity.source_activity_id
            ? ` · CN #${activity.source_activity_id}${
                activity.intl_activity_id ? ` → INTL #${activity.intl_activity_id}` : ''
              }`
            : ''}
        </Text>
      </ScrollView>
    </Screen>
  );
}

const styles = StyleSheet.create({
  navBar: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: 12,
    paddingTop: 4,
    paddingBottom: 6,
  },
  navButton: {
    width: 38,
    height: 38,
    borderRadius: 19,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: colors.cardAlt,
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: colors.border,
  },
  navTitle: {
    color: colors.text,
    fontSize: 16,
    fontWeight: '700',
  },
  navSpacer: {
    width: 38,
  },
  content: {
    paddingHorizontal: spacing.page,
    paddingTop: 8,
    paddingBottom: 36,
  },
  inlineError: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    backgroundColor: colors.red + '12',
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: colors.red + '44',
    borderRadius: radius.md,
    padding: 12,
    marginBottom: 14,
  },
  inlineErrorText: {
    flex: 1,
    color: colors.red,
    fontSize: 12,
  },
  hero: {
    gap: 18,
  },
  heroTop: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
  },
  heroInfo: {
    flex: 1,
    gap: 4,
  },
  heroName: {
    color: colors.text,
    fontSize: 18,
    fontWeight: '800',
  },
  heroMeta: {
    color: colors.muted,
    fontSize: 11.5,
  },
  heroStats: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: colors.cardAlt,
    borderRadius: radius.md,
    paddingVertical: 14,
  },
  heroStat: {
    flex: 1,
    alignItems: 'center',
    gap: 4,
  },
  heroStatValue: {
    color: colors.text,
    fontSize: 20,
    fontWeight: '800',
    letterSpacing: -0.4,
  },
  heroStatUnit: {
    color: colors.muted,
    fontSize: 10,
    fontWeight: '500',
  },
  heroStatLabel: {
    color: colors.muted,
    fontSize: 10.5,
  },
  heroDivider: {
    width: StyleSheet.hairlineWidth,
    height: 30,
    backgroundColor: colors.borderStrong,
  },
  metricGrid: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    paddingVertical: 6,
    paddingHorizontal: 0,
  },
  metricCell: {
    width: '33.33%',
    paddingVertical: 11,
    paddingHorizontal: 14,
    gap: 4,
  },
  metricLabel: {
    color: colors.muted,
    fontSize: 10.5,
  },
  metricValue: {
    color: colors.text,
    fontSize: 16,
    fontWeight: '700',
  },
  metricUnit: {
    color: colors.muted,
    fontSize: 9.5,
    fontWeight: '500',
  },
  sectionHint: {
    color: colors.muted,
    fontSize: 11,
  },
  table: {
    padding: 0,
    overflow: 'hidden',
  },
  tableHeader: {
    flexDirection: 'row',
    backgroundColor: colors.cardAlt,
    paddingVertical: 9,
    paddingHorizontal: 12,
  },
  tableHeaderText: {
    color: colors.muted,
    fontSize: 10,
    fontWeight: '600',
  },
  tableRow: {
    flexDirection: 'row',
    paddingVertical: 10,
    paddingHorizontal: 12,
    alignItems: 'center',
  },
  tableRowBorder: {
    borderTopWidth: StyleSheet.hairlineWidth,
    borderTopColor: colors.border,
  },
  tableCell: {
    color: colors.textSecondary,
    fontSize: 11.5,
  },
  colIndex: { width: 28 },
  colDistance: { flex: 1 },
  colDuration: { flex: 1.15 },
  colPace: { flex: 1.15 },
  colHr: { flex: 0.9 },
  colAscent: { flex: 0.8, textAlign: 'right' },
  source: {
    color: colors.muted,
    fontSize: 10,
    textAlign: 'center',
    marginTop: 22,
    lineHeight: 16,
  },
});
