import type { Activity } from '../types';

export interface ActivityMeta {
  label: string;
  color: string;
  icon: string;
}

const ACTIVITY_META: Record<string, ActivityMeta> = {
  running: { label: '跑步', color: '#2DE1A7', icon: 'walk-outline' },
  trail_running: { label: '越野跑', color: '#A3E635', icon: 'trail-sign-outline' },
  training: { label: '力量训练', color: '#F5B750', icon: 'barbell-outline' },
  treadmill_running: { label: '跑步机', color: '#2DE1A7', icon: 'walk-outline' },
  indoor_cycling: { label: '室内骑行', color: '#38BDF8', icon: 'bicycle-outline' },
  strength_training: { label: '力量训练', color: '#F5B750', icon: 'barbell-outline' },
  cycling: { label: '骑行', color: '#38BDF8', icon: 'bicycle-outline' },
  walking: { label: '步行', color: '#A3E635', icon: 'walk-outline' },
  hiking: { label: '徒步', color: '#FB923C', icon: 'trail-sign-outline' },
  swimming: { label: '游泳', color: '#22D3EE', icon: 'water-outline' },
  yoga: { label: '瑜伽', color: '#A78BFA', icon: 'body-outline' },
};

export function activityMeta(type: string | null | undefined): ActivityMeta {
  if (!type) return { label: '运动', color: '#9FB0C0', icon: 'fitness-outline' };
  return (
    ACTIVITY_META[type] ?? {
      label: type.replace(/_/g, ' '),
      color: '#9FB0C0',
      icon: 'fitness-outline',
    }
  );
}

export interface WeeklyMileage {
  label: string;
  km: number;
  count: number;
  isCurrent: boolean;
}

export interface WeeklyStrength {
  count: number;
  duration_s: number;
  calories: number;
  calories_count: number;
  calories_missing: number;
}

export interface WeeklyStrengthEntry extends WeeklyStrength {
  label: string;
  isCurrent: boolean;
}

const STRENGTH_TYPES = new Set(['strength_training', 'training']);

function startOfWeek(date: Date): Date {
  const result = new Date(date);
  result.setHours(0, 0, 0, 0);
  const day = result.getDay();
  result.setDate(result.getDate() + (day === 0 ? -6 : 1 - day));
  return result;
}

export function currentWeekStartKey(date = new Date()): string {
  const start = startOfWeek(date);
  const pad = (value: number) => String(value).padStart(2, '0');
  return `${start.getFullYear()}-${pad(start.getMonth() + 1)}-${pad(start.getDate())}`;
}

export function weeklyStrengthStats(
  activities: Activity[],
  weeks = 4,
): WeeklyStrengthEntry[] {
  const monday = startOfWeek(new Date());
  const result: WeeklyStrengthEntry[] = [];
  for (let offset = weeks - 1; offset >= 0; offset -= 1) {
    const start = new Date(monday);
    start.setDate(monday.getDate() - offset * 7);
    const end = new Date(start);
    end.setDate(start.getDate() + 7);
    const from = Math.floor(start.getTime() / 1000);
    const to = Math.floor(end.getTime() / 1000);
    const sessions = activities.filter((activity) => {
      if (!activity.activity_type || !STRENGTH_TYPES.has(activity.activity_type)) {
        return false;
      }
      const time = activity.start_time_utc;
      return time !== null && time >= from && time < to;
    });
    const caloriesSessions = sessions.filter(
      (activity) => (activity.calories ?? 0) > 0,
    );
    result.push({
      label: offset === 0 ? '本周' : offset === 1 ? '上周' : `${offset}周前`,
      count: sessions.length,
      duration_s: sessions.reduce(
        (sum, activity) => sum + (activity.duration_s ?? 0),
        0,
      ),
      calories: caloriesSessions.reduce(
        (sum, activity) => sum + (activity.calories ?? 0),
        0,
      ),
      calories_count: caloriesSessions.length,
      calories_missing: sessions.length - caloriesSessions.length,
      isCurrent: offset === 0,
    });
  }
  return result;
}

export function currentWeekStrengthStats(activities: Activity[]): WeeklyStrength {
  const current = weeklyStrengthStats(activities, 1)[0];
  return {
    count: current.count,
    duration_s: current.duration_s,
    calories: current.calories,
    calories_count: current.calories_count,
    calories_missing: current.calories_missing,
  };
}

export function weeklyRunStats(activities: Activity[], weeks = 4): WeeklyMileage[] {
  const monday = startOfWeek(new Date());
  const result: WeeklyMileage[] = [];
  for (let offset = weeks - 1; offset >= 0; offset -= 1) {
    const start = new Date(monday);
    start.setDate(monday.getDate() - offset * 7);
    const end = new Date(start);
    end.setDate(start.getDate() + 7);
    const from = Math.floor(start.getTime() / 1000);
    const to = Math.floor(end.getTime() / 1000);
    const runs = activities.filter((activity) => {
      if (activity.activity_type !== 'running') return false;
      const time = activity.start_time_utc;
      return time !== null && time >= from && time < to;
    });
    const distance = runs.reduce((sum, activity) => sum + (activity.distance_m ?? 0), 0);
    result.push({
      label: offset === 0 ? '本周' : offset === 1 ? '上周' : `${offset}周前`,
      km: distance / 1000,
      count: runs.length,
      isCurrent: offset === 0,
    });
  }
  return result;
}

export function currentWeekMileage(activities: Activity[]): WeeklyMileage {
  return weeklyRunStats(activities, 1)[0];
}
