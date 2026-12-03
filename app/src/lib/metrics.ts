import type { DailyMetric } from '../types';
import { shiftDateKey, todayKey } from './format';

export interface MetricPoint {
  date: string;
  value: number;
}

export type MetricIndex = Map<string, Map<string, number>>;

export const METRIC_META: Record<
  string,
  { label: string; unit: string; color: string; decimals: number }
> = {
  hrv_last_night_avg: { label: 'HRV', unit: 'ms', color: '#2DE1A7', decimals: 0 },
  hrv_weekly_avg: { label: 'HRV 周均', unit: 'ms', color: '#2DE1A7', decimals: 0 },
  sleep_total_s: { label: '睡眠', unit: 'h', color: '#A78BFA', decimals: 1 },
  sleep_score: { label: '睡眠评分', unit: '分', color: '#A78BFA', decimals: 0 },
  stress_overall: { label: '压力', unit: '', color: '#F5B750', decimals: 0 },
  body_battery_high: { label: 'Body Battery 峰值', unit: '', color: '#38BDF8', decimals: 0 },
  body_battery_low: { label: 'Body Battery 低值', unit: '', color: '#38BDF8', decimals: 0 },
  resting_hr: { label: '静息心率', unit: 'bpm', color: '#F472B6', decimals: 0 },
  steps: { label: '步数', unit: '步', color: '#A3E635', decimals: 0 },
};

export function buildMetricIndex(metrics: DailyMetric[]): MetricIndex {
  const index: MetricIndex = new Map();
  for (const metric of metrics) {
    if (metric.value === null || !Number.isFinite(metric.value)) continue;
    let byDate = index.get(metric.metric);
    if (!byDate) {
      byDate = new Map();
      index.set(metric.metric, byDate);
    }
    byDate.set(metric.date, metric.value);
  }
  return index;
}

export function datesBack(days: number, endKey = todayKey()): string[] {
  const result: string[] = [];
  for (let offset = days - 1; offset >= 0; offset -= 1) {
    result.push(shiftDateKey(endKey, -offset));
  }
  return result;
}

export function weekDates(endKey = todayKey()): string[] {
  const anchor = new Date(`${endKey}T12:00:00`);
  const day = anchor.getDay();
  const mondayOffset = day === 0 ? -6 : 1 - day;
  const monday = new Date(anchor);
  monday.setDate(anchor.getDate() + mondayOffset);
  const result: string[] = [];
  for (let i = 0; i < 7; i += 1) {
    const date = new Date(monday);
    date.setDate(monday.getDate() + i);
    const key = `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(
      date.getDate(),
    ).padStart(2, '0')}`;
    if (key > endKey) break;
    result.push(key);
  }
  return result;
}

export function valueOn(
  index: MetricIndex,
  metric: string,
  date: string,
): number | null {
  const value = index.get(metric)?.get(date);
  return value === undefined ? null : value;
}

export function latestPoint(index: MetricIndex, metric: string): MetricPoint | null {
  const byDate = index.get(metric);
  if (!byDate || byDate.size === 0) return null;
  const dates = Array.from(byDate.keys()).sort();
  const date = dates[dates.length - 1];
  return { date, value: byDate.get(date) as number };
}

export function latestOrToday(
  index: MetricIndex,
  metric: string,
): { value: number; date: string; isToday: boolean } | null {
  const today = todayKey();
  const todayValue = valueOn(index, metric, today);
  if (todayValue !== null) return { value: todayValue, date: today, isToday: true };
  const latest = latestPoint(index, metric);
  if (!latest) return null;
  return { ...latest, isToday: false };
}

export function averageForDates(
  index: MetricIndex,
  metric: string,
  dates: string[],
): number | null {
  const byDate = index.get(metric);
  if (!byDate) return null;
  const values: number[] = [];
  for (const date of dates) {
    const value = byDate.get(date);
    if (value !== undefined && Number.isFinite(value)) values.push(value);
  }
  if (values.length === 0) return null;
  return values.reduce((sum, value) => sum + value, 0) / values.length;
}

export function weekAverage(index: MetricIndex, metric: string): number | null {
  return averageForDates(index, metric, weekDates());
}

export function averageOf(values: Array<number | null | undefined>): number | null {
  const filtered = values.filter(
    (value): value is number => typeof value === 'number' && Number.isFinite(value),
  );
  if (filtered.length === 0) return null;
  return filtered.reduce((sum, value) => sum + value, 0) / filtered.length;
}

export function seriesValues(
  index: MetricIndex,
  metric: string,
  days: number,
  transform?: (value: number) => number,
): Array<number | null> {
  return datesBack(days).map((date) => {
    const value = valueOn(index, metric, date);
    if (value === null) return null;
    return transform ? transform(value) : value;
  });
}

export function seriesPoints(
  index: MetricIndex,
  metric: string,
  days: number,
): MetricPoint[] {
  return datesBack(days)
    .map((date) => {
      const value = valueOn(index, metric, date);
      return value === null ? null : { date, value };
    })
    .filter((point): point is MetricPoint => point !== null);
}
