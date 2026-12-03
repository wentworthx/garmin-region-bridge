import { Ionicons } from '@expo/vector-icons';
import { useRouter } from 'expo-router';
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  FlatList,
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import {
  Button,
  Card,
  Chip,
  DemoBadge,
  IconCircle,
  PageHeader,
  Screen,
  StateView,
  tint,
  type IoniconName,
} from '../../src/components/ui';
import { errorMessage } from '../../src/api/client';
import { activityMeta } from '../../src/lib/activity';
import {
  formatDateWithWeek,
  formatDistance,
  formatDuration,
  formatPace,
  formatRelative,
  formatTime,
  paceSeconds,
  shiftDateKey,
  todayKey,
} from '../../src/lib/format';
import { useDataClient, useSettings } from '../../src/store/settings';
import { colors, radius, spacing } from '../../src/theme';
import type { Activity, ActivityCounts } from '../../src/types';

const TYPE_FILTERS = [
  { key: 'all', label: '全部' },
  { key: 'running', label: '跑步' },
  { key: 'strength', label: '力量' },
  { key: 'cycling', label: '骑行' },
];

const RANGE_FILTERS = [
  { key: 30, label: '30 天' },
  { key: 90, label: '90 天' },
  { key: 365, label: '1 年' },
  { key: 0, label: '全部' },
];

const PAGE_SIZE = 50;

interface ActivityQuerySnapshot {
  from: string;
  to: string;
  type?: string;
}

function queryKey(query: ActivityQuerySnapshot): string {
  return `${query.from}|${query.to}|${query.type ?? ''}`;
}

function ActivityRow({
  activity,
  onPress,
}: {
  activity: Activity;
  onPress: () => void;
}) {
  const meta = activityMeta(activity.activity_type);
  const pace = paceSeconds(activity.duration_s, activity.distance_m);
  return (
    <Pressable
      onPress={onPress}
      style={({ pressed }) => [pressed && { opacity: 0.72 }]}
    >
      <Card style={styles.activityCard}>
        <View style={styles.activityTop}>
          <IconCircle icon={meta.icon as IoniconName} color={meta.color} />
          <View style={styles.activityInfo}>
            <Text style={styles.activityName} numberOfLines={1}>
              {activity.name ?? meta.label}
            </Text>
            <Text style={styles.activityMeta}>
              {formatDateWithWeek(activity.start_time_utc)}{' '}
              {formatTime(activity.start_time_utc)} · {meta.label}
            </Text>
          </View>
          <Ionicons name="chevron-forward" size={16} color={colors.muted} />
        </View>
        <View style={styles.statsRow}>
          <View style={styles.statCell}>
            <Text style={styles.statLabel}>距离</Text>
            <Text style={styles.statValue}>
              {formatDistance(activity.distance_m)}
              <Text style={styles.statUnit}> km</Text>
            </Text>
          </View>
          <View style={styles.statCell}>
            <Text style={styles.statLabel}>时长</Text>
            <Text style={styles.statValue}>{formatDuration(activity.duration_s)}</Text>
          </View>
          <View style={styles.statCell}>
            <Text style={styles.statLabel}>配速</Text>
            <Text style={styles.statValue}>{formatPace(pace)}</Text>
          </View>
          <View style={styles.statCell}>
            <Text style={styles.statLabel}>心率</Text>
            <Text style={styles.statValue}>
              {activity.avg_hr ? Math.round(activity.avg_hr) : '—'}
              {activity.avg_hr ? <Text style={styles.statUnit}> bpm</Text> : null}
            </Text>
          </View>
        </View>
      </Card>
    </Pressable>
  );
}

export default function ActivitiesScreen() {
  const router = useRouter();
  const client = useDataClient();
  const { demoMode, setDemoMode } = useSettings();
  const [typeFilter, setTypeFilter] = useState('all');
  const [range, setRange] = useState(30);
  const [items, setItems] = useState<Activity[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [counts, setCounts] = useState<ActivityCounts | null>(null);
  const [countsLoading, setCountsLoading] = useState(false);
  const [countsError, setCountsError] = useState<string | null>(null);
  const [lastUpdatedAt, setLastUpdatedAt] = useState<Date | null>(null);
  const [refreshNote, setRefreshNote] = useState<{
    tone: 'success' | 'warning' | 'error';
    text: string;
  } | null>(null);
  const activitiesRequest = useRef(0);
  const countsRequest = useRef(0);

  const currentQuery = useCallback(() => {
    const today = todayKey();
    return {
      from: range > 0 ? shiftDateKey(today, -(range - 1)) : '2000-01-01',
      to: today,
      type: typeFilter === 'all' ? undefined : typeFilter,
    };
  }, [range, typeFilter]);
  const latestQueryRef = useRef<ActivityQuerySnapshot>(currentQuery());
  latestQueryRef.current = currentQuery();

  const load = useCallback(
    async (mode: 'replace' | 'append' | 'refresh', offset = 0) => {
      const query = currentQuery();
      const key = queryKey(query);
      if (key !== queryKey(latestQueryRef.current)) return;
      const requestId = ++activitiesRequest.current;
      if (mode === 'replace') setLoading(true);
      if (mode === 'append') setLoadingMore(true);
      setError(null);
      try {
        const response = await client.getActivities({
          ...query,
          limit: PAGE_SIZE,
          offset,
        });
        if (
          requestId !== activitiesRequest.current ||
          key !== queryKey(latestQueryRef.current)
        ) {
          return;
        }
        setTotal(response.total);
        setItems((current) =>
          mode === 'append' ? [...current, ...response.activities] : response.activities,
        );
        setLastUpdatedAt(new Date());
      } catch (loadError) {
        if (
          requestId === activitiesRequest.current &&
          key === queryKey(latestQueryRef.current)
        ) {
          setError(errorMessage(loadError));
        }
      } finally {
        if (
          requestId === activitiesRequest.current &&
          key === queryKey(latestQueryRef.current)
        ) {
          setLoading(false);
          setLoadingMore(false);
        }
      }
    },
    [client, currentQuery],
  );

  const loadCounts = useCallback(async () => {
    const query = currentQuery();
    const key = queryKey(query);
    if (key !== queryKey(latestQueryRef.current)) return;
    const requestId = ++countsRequest.current;
    setCountsLoading(true);
    setCountsError(null);
    try {
      const result = await client.getActivityCounts({
        from: query.from,
        to: query.to,
        type: query.type,
      });
      if (
        requestId !== countsRequest.current ||
        key !== queryKey(latestQueryRef.current)
      ) {
        return;
      }
      setCounts(result);
    } catch (countsLoadError) {
      if (
        requestId === countsRequest.current &&
        key === queryKey(latestQueryRef.current)
      ) {
        setCountsError(errorMessage(countsLoadError));
      }
    } finally {
      if (
        requestId === countsRequest.current &&
        key === queryKey(latestQueryRef.current)
      ) {
        setCountsLoading(false);
      }
    }
  }, [client, currentQuery]);

  useEffect(() => {
    void load('replace', 0);
    void loadCounts();
  }, [load, loadCounts]);

  const onRefresh = async () => {
    if (refreshing) return;
    setRefreshing(true);
    setRefreshNote({ tone: 'warning', text: '正在检查 Garmin CN 新活动…' });
    const startedAt = Date.now();
    try {
      const result = await client.refreshRecentActivities(2);
      if (result.status === 'throttled') {
        setRefreshNote({
          tone: 'warning',
          text: `刚刚已检查过，约 ${result.retry_after_s ?? 0} 秒后可再次检查`,
        });
      } else if (result.status === 'ok' || result.status === 'partial') {
        setRefreshNote({
          tone: result.status === 'ok' ? 'success' : 'warning',
          text: `CN 检查完成：新下载 ${result.downloaded ?? 0} 条，已存在 ${
            result.existing ?? 0
          } 条${result.errors?.length ? `，${result.errors.length} 个错误` : ''}`,
        });
      } else {
        setRefreshNote({ tone: 'warning', text: 'CN 检查完成' });
      }
    } catch (refreshError) {
      setRefreshNote({
        tone: 'error',
        text: `CN 检查失败：${errorMessage(refreshError)}（已刷新本地列表）`,
      });
    }
    await load('refresh', 0);
    void loadCounts();
    const remaining = 800 - (Date.now() - startedAt);
    if (remaining > 0) {
      await new Promise((resolve) => setTimeout(resolve, remaining));
    }
    setRefreshing(false);
  };

  const goToDetail = (activity: Activity) => {
    router.push({
      pathname: '/activity/[id]',
      params: { id: String(activity.activity_id) },
    });
  };

  const emptyExtra = !demoMode ? (
    <Button
      label="使用演示数据"
      variant="ghost"
      onPress={() => {
        void setDemoMode(true);
      }}
    />
  ) : null;

  return (
    <Screen>
      <PageHeader
        title="活动"
        subtitle="按时间与类型筛选"
        right={demoMode ? <DemoBadge /> : undefined}
      />
      <View style={styles.filters}>
        <ScrollView
          horizontal
          showsHorizontalScrollIndicator={false}
          contentContainerStyle={styles.filterContent}
        >
          {TYPE_FILTERS.map((item) => (
            <Chip
              key={item.key}
              label={item.label}
              active={typeFilter === item.key}
              onPress={() => setTypeFilter(item.key)}
            />
          ))}
        </ScrollView>
        <View style={styles.filterBottom}>
          <ScrollView
            horizontal
            showsHorizontalScrollIndicator={false}
            contentContainerStyle={styles.filterContent}
          >
            {RANGE_FILTERS.map((item) => (
              <Chip
                key={item.key}
                label={item.label}
                active={range === item.key}
                color={colors.blue}
                onPress={() => setRange(item.key)}
              />
            ))}
          </ScrollView>
          <Text style={styles.totalText}>{total} 条</Text>
        </View>

        <View style={styles.sourceRow}>
          <View style={styles.sourceLeft}>
            <Ionicons name="server-outline" size={13} color={colors.muted} />
            <Text style={styles.sourceText}>数据源 Garmin CN · 本地数据层</Text>
          </View>
          <View style={styles.countsRow}>
            <Text style={styles.cnCount}>CN 本地 {counts?.cn ?? total}</Text>
            <Text style={styles.intlCount}>
              INTL {countsLoading ? '…' : counts?.intl ?? '—'}
            </Text>
          </View>
        </View>
        <View style={styles.refreshMetaRow}>
          <Text style={styles.refreshMeta} numberOfLines={1}>
            {lastUpdatedAt
              ? `列表更新于 ${formatTime(Math.floor(lastUpdatedAt.getTime() / 1000))}`
              : '尚未加载'}
            {counts?.intl_cached_at
              ? ` · INTL 缓存 ${formatRelative(counts.intl_cached_at)}`
              : ''}
            {counts?.intl_stale ? '（过期）' : ''}
            {range === 0 ? ' · INTL 最多回看 365 天' : ''}
          </Text>
          {refreshing ? (
            <Text style={styles.refreshingText}>检查 Garmin CN…</Text>
          ) : null}
        </View>
        {refreshNote ? (
          <View
            style={[
              styles.refreshNote,
              {
                borderColor: tint(
                  refreshNote.tone === 'success'
                    ? colors.primary
                    : refreshNote.tone === 'warning'
                      ? colors.amber
                      : colors.red,
                  '44',
                ),
                backgroundColor: tint(
                  refreshNote.tone === 'success'
                    ? colors.primary
                    : refreshNote.tone === 'warning'
                      ? colors.amber
                      : colors.red,
                  '0F',
                ),
              },
            ]}
          >
            <Ionicons
              name={
                refreshNote.tone === 'success'
                  ? 'checkmark-circle-outline'
                  : refreshNote.tone === 'warning'
                    ? 'time-outline'
                    : 'alert-circle-outline'
              }
              size={14}
              color={
                refreshNote.tone === 'success'
                  ? colors.primary
                  : refreshNote.tone === 'warning'
                    ? colors.amber
                    : colors.red
              }
            />
            <Text
              style={[
                styles.refreshNoteText,
                {
                  color:
                    refreshNote.tone === 'success'
                      ? colors.primary
                      : refreshNote.tone === 'warning'
                        ? colors.amber
                        : colors.red,
                },
              ]}
            >
              {refreshNote.text}
            </Text>
          </View>
        ) : null}
        {countsError ? (
          <Text style={styles.countsError} numberOfLines={2}>
            INTL 计数暂不可用：{countsError}
          </Text>
        ) : null}
      </View>

      {loading && items.length === 0 ? (
        <StateView loading />
      ) : error && items.length === 0 ? (
        <StateView
          error={error}
          onRetry={() => void load('replace', 0)}
          extra={
            <>
              <Button
                label="去设置"
                variant="secondary"
                onPress={() => router.push('/settings')}
              />
              {emptyExtra}
            </>
          }
        />
      ) : (
        <FlatList
          data={items}
          keyExtractor={(item) => String(item.activity_id)}
          renderItem={({ item }) => (
            <ActivityRow activity={item} onPress={() => goToDetail(item)} />
          )}
          contentContainerStyle={styles.listContent}
          ItemSeparatorComponent={() => <View style={{ height: 10 }} />}
          showsVerticalScrollIndicator={false}
          refreshControl={
            <RefreshControl
              refreshing={refreshing}
              onRefresh={() => void onRefresh()}
              tintColor={colors.primary}
            />
          }
          ListEmptyComponent={
            <StateView
              empty
              emptyText="该筛选条件下没有活动"
              extra={emptyExtra}
            />
          }
          ListFooterComponent={
            items.length > 0 ? (
              <View style={styles.footer}>
                {error ? (
                  <Text style={styles.footerError}>{error}</Text>
                ) : null}
                {items.length < total ? (
                  <Button
                    label={loadingMore ? '加载中…' : `加载更多（${items.length}/${total}）`}
                    variant="secondary"
                    loading={loadingMore}
                    onPress={() => void load('append', items.length)}
                  />
                ) : (
                  <Text style={styles.footerText}>共 {total} 条活动</Text>
                )}
              </View>
            ) : undefined
          }
        />
      )}
    </Screen>
  );
}

const styles = StyleSheet.create({
  filters: {
    paddingHorizontal: spacing.page,
    paddingBottom: 12,
    gap: 10,
  },
  filterContent: {
    gap: 8,
    paddingRight: 4,
  },
  filterBottom: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
  },
  totalText: {
    color: colors.muted,
    fontSize: 11.5,
    marginLeft: 'auto',
  },
  sourceRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 8,
    paddingTop: 2,
  },
  sourceLeft: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 5,
    flexShrink: 1,
  },
  sourceText: {
    color: colors.muted,
    fontSize: 10.5,
  },
  countsRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
  },
  cnCount: {
    color: colors.primary,
    fontSize: 10.5,
    fontWeight: '700',
  },
  intlCount: {
    color: colors.blue,
    fontSize: 10.5,
    fontWeight: '700',
  },
  refreshMetaRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 8,
  },
  refreshMeta: {
    flex: 1,
    color: colors.muted,
    fontSize: 9.5,
  },
  refreshingText: {
    color: colors.blue,
    fontSize: 9.5,
    fontWeight: '600',
  },
  refreshNote: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 7,
    borderWidth: StyleSheet.hairlineWidth,
    borderRadius: radius.sm,
    paddingHorizontal: 10,
    paddingVertical: 8,
  },
  refreshNoteText: {
    flex: 1,
    fontSize: 10.5,
    lineHeight: 15,
  },
  countsError: {
    color: colors.amber,
    fontSize: 9.5,
    lineHeight: 14,
  },
  listContent: {
    paddingHorizontal: spacing.page,
    paddingBottom: 36,
    flexGrow: 1,
  },
  activityCard: {
    paddingVertical: 14,
    paddingHorizontal: 14,
    gap: 14,
  },
  activityTop: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
  },
  activityInfo: {
    flex: 1,
    gap: 3,
  },
  activityName: {
    color: colors.text,
    fontSize: 15,
    fontWeight: '700',
  },
  activityMeta: {
    color: colors.muted,
    fontSize: 11.5,
  },
  statsRow: {
    flexDirection: 'row',
    backgroundColor: colors.cardAlt,
    borderRadius: radius.md,
    paddingVertical: 10,
    paddingHorizontal: 4,
  },
  statCell: {
    flex: 1,
    alignItems: 'center',
    gap: 3,
  },
  statLabel: {
    color: colors.muted,
    fontSize: 10,
  },
  statValue: {
    color: colors.text,
    fontSize: 13,
    fontWeight: '700',
  },
  statUnit: {
    color: colors.muted,
    fontSize: 9,
    fontWeight: '500',
  },
  footer: {
    paddingTop: 18,
    alignItems: 'center',
    gap: 10,
  },
  footerText: {
    color: colors.muted,
    fontSize: 11,
  },
  footerError: {
    color: colors.red,
    fontSize: 12,
    textAlign: 'center',
  },
});
