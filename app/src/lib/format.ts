const WEEKDAYS = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];

export function pad2(value: number): string {
  return value < 10 ? `0${value}` : String(value);
}

export function toDate(value: string | number | null | undefined): Date | null {
  if (value === null || value === undefined || value === '') return null;
  if (typeof value === 'number') {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? null : date;
  }
  const normalized = value.length === 10 ? `${value}T12:00:00` : value;
  const date = new Date(normalized);
  return Number.isNaN(date.getTime()) ? null : date;
}

export function localDateKey(date: Date): string {
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}`;
}

export function todayKey(): string {
  return localDateKey(new Date());
}

export function shiftDateKey(key: string, deltaDays: number): string {
  const date = new Date(`${key}T12:00:00`);
  date.setDate(date.getDate() + deltaDays);
  return localDateKey(date);
}

export function shortDateKey(key: string): string {
  const [, month, day] = key.split('-');
  return `${Number(month)}/${Number(day)}`;
}

export function formatDuration(totalSeconds: number | null | undefined): string {
  if (totalSeconds === null || totalSeconds === undefined || !Number.isFinite(totalSeconds)) {
    return '—';
  }
  const total = Math.max(0, Math.round(totalSeconds));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const seconds = total % 60;
  if (hours > 0) return `${hours}:${pad2(minutes)}:${pad2(seconds)}`;
  return `${minutes}:${pad2(seconds)}`;
}

export function formatElapsed(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || seconds < 0) return '';
  const total = Math.round(seconds);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  if (hours > 0) return `${hours}:${pad2(minutes)}:${pad2(secs)}`;
  return `${minutes}:${pad2(secs)}`;
}

export function formatHours(seconds: number | null | undefined, digits = 1): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return '—';
  return (seconds / 3600).toFixed(digits);
}

export function formatDistance(meters: number | null | undefined, digits = 2): string {
  if (meters === null || meters === undefined || !Number.isFinite(meters)) return '—';
  const km = meters / 1000;
  if (km >= 100) return km.toFixed(0);
  return km.toFixed(digits);
}

export function paceSeconds(
  durationSeconds: number | null | undefined,
  distanceMeters: number | null | undefined,
): number | null {
  if (!durationSeconds || !distanceMeters || distanceMeters <= 0) return null;
  return durationSeconds / (distanceMeters / 1000);
}

export function formatPace(secondsPerKm: number | null | undefined): string {
  if (secondsPerKm === null || secondsPerKm === undefined || !Number.isFinite(secondsPerKm)) {
    return '—';
  }
  if (secondsPerKm <= 0 || secondsPerKm > 3599) return '—';
  const total = Math.round(secondsPerKm);
  const minutes = Math.floor(total / 60);
  const seconds = total % 60;
  return `${minutes}'${pad2(seconds)}"`;
}

export function paceFromSpeed(metersPerSecond: number | null | undefined): number | null {
  if (!metersPerSecond || metersPerSecond <= 0) return null;
  return 1000 / metersPerSecond;
}

export function formatSpeedKmh(metersPerSecond: number | null | undefined): string {
  if (!metersPerSecond || !Number.isFinite(metersPerSecond)) return '—';
  return (metersPerSecond * 3.6).toFixed(1);
}

export function formatNumber(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  return value.toFixed(digits);
}

export function formatInteger(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  return Math.round(value)
    .toString()
    .replace(/\B(?=(\d{3})+(?!\d))/g, ',');
}

export function formatDateWithWeek(epochSeconds: number | null | undefined): string {
  if (!epochSeconds) return '日期未知';
  const date = new Date(epochSeconds * 1000);
  return `${date.getMonth() + 1}月${date.getDate()}日 ${WEEKDAYS[date.getDay()]}`;
}

export function formatTime(epochSeconds: number | null | undefined): string {
  if (!epochSeconds) return '';
  const date = new Date(epochSeconds * 1000);
  return `${pad2(date.getHours())}:${pad2(date.getMinutes())}`;
}

export function formatDateTime(epochSeconds: number | null | undefined): string {
  if (!epochSeconds) return '日期未知';
  return `${formatDateWithWeek(epochSeconds)} ${formatTime(epochSeconds)}`;
}

export function formatIsoDateTime(value: string | number | null | undefined): string {
  const date = toDate(value);
  if (!date) return '—';
  return `${date.getMonth() + 1}月${date.getDate()}日 ${WEEKDAYS[date.getDay()]} ${pad2(
    date.getHours(),
  )}:${pad2(date.getMinutes())}`;
}

export function formatRelative(value: string | number | null | undefined): string {
  const date = toDate(value);
  if (!date) return '—';
  const diff = Date.now() - date.getTime();
  if (diff < 0) return '刚刚';
  const minutes = Math.floor(diff / 60000);
  if (minutes < 1) return '刚刚';
  if (minutes < 60) return `${minutes} 分钟前`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} 小时前`;
  const days = Math.floor(hours / 24);
  if (days < 30) return `${days} 天前`;
  return formatIsoDateTime(value);
}

export function formatWindow(from?: string | null, to?: string | null): string {
  if (!from && !to) return '—';
  if (from && to && from === to) return shortDateKey(from);
  return `${from ? shortDateKey(from) : '—'} – ${to ? shortDateKey(to) : '—'}`;
}
