#!/usr/bin/env python3
"""M6 分析层：只读数据库生成自包含 HTML 报告、CSV 导出。

分析只使用 SQLite 只读连接（mode=ro），不写 sync/api 数据库，也不触碰服务配置。
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import html
import json
import math
import os
import sqlite3
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable

import fitdecode

HOME = Path(os.environ.get("GARMIN_BRIDGE_HOME", "~/.garmin-bridge")).expanduser()
SYNC_DB = HOME / "sync.sqlite3"
DATA_DB = HOME / "garmin.db"
RUN_TYPES = {"running", "trail_running", "treadmill_running", "track_running", "virtual_run"}
ZONE_LABELS = ["<60%", "60-70%", "70-80%", "80-90%", "≥90%"]


def now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def connect_ro(path: Path) -> sqlite3.Connection:
    if not path.exists():
        raise FileNotFoundError(f"数据库不存在: {path}")
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only=ON")
    return conn


def resolve_range(
    days: int, from_date: str | None, to_date: str | None
) -> tuple[dt.date, dt.date]:
    today = dt.datetime.now().astimezone().date()
    if from_date or to_date:
        end = dt.date.fromisoformat(to_date) if to_date else today
        start = (
            dt.date.fromisoformat(from_date)
            if from_date
            else end - dt.timedelta(days=max(days - 1, 0))
        )
    else:
        end = today
        start = end - dt.timedelta(days=max(days - 1, 0))
    if start > end:
        raise ValueError("--from 不能晚于 --to")
    return start, end


def epoch_range(start: dt.date, end: dt.date) -> tuple[int, int]:
    start_dt = dt.datetime.combine(start, dt.time.min).replace(tzinfo=dt.timezone.utc)
    end_dt = dt.datetime.combine(end + dt.timedelta(days=1), dt.time.min).replace(
        tzinfo=dt.timezone.utc
    )
    return int(start_dt.timestamp()), int(end_dt.timestamp())


def fmt_seconds(seconds: Any) -> str:
    if seconds is None:
        return "-"
    total = int(round(float(seconds)))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


def fmt_pace(distance_m: float | None, duration_s: float | None) -> str:
    if not distance_m or duration_s is None or distance_m <= 0:
        return "-"
    seconds_per_km = duration_s / (distance_m / 1000.0)
    minutes = int(seconds_per_km // 60)
    seconds = int(round(seconds_per_km % 60))
    if seconds == 60:
        minutes += 1
        seconds = 0
    return f"{minutes}:{seconds:02d}/km"


def fmt_num(value: Any, digits: int = 1, suffix: str = "") -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "-"
    try:
        return f"{float(value):.{digits}f}{suffix}"
    except (TypeError, ValueError):
        return str(value)


def _fit_load(fit_path: str | None) -> tuple[float | None, str | None]:
    if not fit_path:
        return None, None
    path = Path(fit_path)
    if not path.exists():
        return None, None
    try:
        with fitdecode.FitReader(str(path)) as fit:
            for frame in fit:
                if frame.frame_type != fitdecode.FIT_FRAME_DATA or frame.name != "session":
                    continue
                values = {
                    field.name: field.value
                    for field in frame.fields
                    if field.value is not None
                }
                for key in ("training_load_peak", "activity_training_load", "total_training_effect"):
                    value = values.get(key)
                    if isinstance(value, (int, float)) and value > 0:
                        return float(value), key
                break
    except Exception:
        return None, None
    return None, None


def load_activities(
    sync_conn: sqlite3.Connection,
    data_conn: sqlite3.Connection | None,
    start: dt.date,
    end: dt.date,
) -> list[dict[str, Any]]:
    start_epoch, end_epoch = epoch_range(start, end)
    sync_rows = {
        str(row["cn_activity_id"]): dict(row)
        for row in sync_conn.execute("SELECT * FROM activity_sync").fetchall()
    }
    activities: list[dict[str, Any]] = []
    if data_conn is not None:
        for row in data_conn.execute(
            "SELECT * FROM activities ORDER BY start_time_utc"
        ).fetchall():
            item = dict(row)
            if item.get("start_time_utc") is None:
                continue
            if not (start_epoch <= int(item["start_time_utc"]) < end_epoch):
                continue
            sync = sync_rows.get(str(item.get("source_activity_id")), {})
            item["sync_status"] = sync.get("status")
            item["intl_activity_id"] = sync.get("intl_activity_id") or item.get(
                "intl_activity_id"
            )
            item["activity_id_internal"] = item.get("activity_id")
            activities.append(item)
    if activities:
        return activities

    # data 层不可用时的降级：只用 sync DB
    for cn_id, sync in sync_rows.items():
        epoch = sync.get("start_time_utc")
        if epoch is None or not (start_epoch <= int(epoch) < end_epoch):
            continue
        activities.append(
            {
                "source_activity_id": cn_id,
                "intl_activity_id": sync.get("intl_activity_id"),
                "name": sync.get("activity_name"),
                "activity_type": sync.get("activity_type"),
                "start_time_utc": epoch,
                "start_time_local": sync.get("start_time_local"),
                "distance_m": sync.get("distance_m"),
                "duration_s": sync.get("duration_s"),
                "avg_hr": sync.get("avg_hr"),
                "max_hr": None,
                "calories": None,
                "fit_path": None,
                "sync_status": sync.get("status"),
                "activity_id_internal": None,
            }
        )
    return activities


def load_daily_metrics(
    data_conn: sqlite3.Connection | None, start: dt.date, end: dt.date
) -> dict[str, dict[str, float]]:
    if data_conn is None:
        return {}
    result: dict[str, dict[str, float]] = defaultdict(dict)
    for row in data_conn.execute(
        """
        SELECT date, metric, value FROM daily_metrics
        WHERE date >= ? AND date <= ? AND source = 'garmin_cn'
        """,
        (start.isoformat(), end.isoformat()),
    ).fetchall():
        if row["value"] is not None:
            result[row["metric"]][row["date"]] = float(row["value"])
    return result


def load_hr_zones(
    data_conn: sqlite3.Connection | None, activities: list[dict[str, Any]]
) -> tuple[dict[str, float], dict[str, dict[str, float]]]:
    aggregate = {label: 0.0 for label in ZONE_LABELS}
    per_activity: dict[str, dict[str, float]] = {}
    if data_conn is None:
        return aggregate, per_activity
    for activity in activities:
        if not _is_run(activity.get("activity_type")):
            continue
        internal_id = activity.get("activity_id_internal")
        if not internal_id:
            continue
        rows = data_conn.execute(
            "SELECT timestamp_utc, heart_rate FROM records WHERE activity_id = ? ORDER BY record_index",
            (internal_id,),
        ).fetchall()
        if len(rows) < 2:
            continue
        record_max = max(
            (float(row["heart_rate"]) for row in rows if row["heart_rate"] is not None),
            default=None,
        )
        max_hr = activity.get("max_hr") or record_max
        if not max_hr:
            continue
        activity["max_hr"] = max_hr
        zones = {label: 0.0 for label in ZONE_LABELS}
        for index in range(len(rows) - 1):
            hr = rows[index]["heart_rate"]
            if hr is None:
                continue
            delta = (rows[index + 1]["timestamp_utc"] or 0) - (rows[index]["timestamp_utc"] or 0)
            if delta <= 0:
                continue
            delta = min(delta, 30)
            ratio = float(hr) / float(max_hr)
            if ratio < 0.60:
                zone = ZONE_LABELS[0]
            elif ratio < 0.70:
                zone = ZONE_LABELS[1]
            elif ratio < 0.80:
                zone = ZONE_LABELS[2]
            elif ratio < 0.90:
                zone = ZONE_LABELS[3]
            else:
                zone = ZONE_LABELS[4]
            zones[zone] += delta
            aggregate[zone] += delta
        per_activity[str(activity.get("source_activity_id"))] = zones
    return aggregate, per_activity


def _is_run(activity_type: str | None) -> bool:
    return bool(activity_type and activity_type in RUN_TYPES)


def _local_date(activity: dict[str, Any]) -> dt.date:
    local = activity.get("start_time_local")
    if isinstance(local, str) and len(local) >= 10:
        try:
            return dt.date.fromisoformat(local[:10])
        except ValueError:
            pass
    epoch = activity.get("start_time_utc")
    if epoch is not None:
        return dt.datetime.fromtimestamp(int(epoch), dt.timezone.utc).date()
    return dt.date.today()


def _week_start(date: dt.date) -> dt.date:
    return date - dt.timedelta(days=date.weekday())


def _date_list(start: dt.date, end: dt.date) -> list[str]:
    dates = []
    current = start
    while current <= end:
        dates.append(current.isoformat())
        current += dt.timedelta(days=1)
    return dates


def pearson(pairs: Iterable[tuple[float, float]]) -> tuple[float | None, int]:
    values = [(float(a), float(b)) for a, b in pairs]
    n = len(values)
    if n < 3:
        return None, n
    mean_x = sum(a for a, _ in values) / n
    mean_y = sum(b for _, b in values) / n
    cov = sum((a - mean_x) * (b - mean_y) for a, b in values)
    var_x = sum((a - mean_x) ** 2 for a, _ in values)
    var_y = sum((b - mean_y) ** 2 for _, b in values)
    denom = math.sqrt(var_x * var_y)
    if denom == 0:
        return None, n
    return cov / denom, n


def build_analysis(start: dt.date, end: dt.date) -> dict[str, Any]:
    sync_conn = connect_ro(SYNC_DB)
    data_conn: sqlite3.Connection | None = None
    try:
        if DATA_DB.exists():
            data_conn = connect_ro(DATA_DB)
        activities = load_activities(sync_conn, data_conn, start, end)
        metrics = load_daily_metrics(data_conn, start, end)
        zones, zones_by_activity = load_hr_zones(data_conn, activities)

        for activity in activities:
            load, source = _fit_load(activity.get("fit_path"))
            if load is None:
                duration = activity.get("duration_s")
                avg_hr = activity.get("avg_hr")
                if duration and avg_hr:
                    load = (float(duration) / 60.0) * (float(avg_hr) / 140.0)
                    source = "estimate(duration×HR)"
            activity["training_load"] = round(load, 1) if load is not None else None
            activity["load_source"] = source
            activity["is_run"] = _is_run(activity.get("activity_type"))
            activity["pace"] = (
                fmt_pace(activity.get("distance_m"), activity.get("duration_s"))
                if activity["is_run"]
                else "-"
            )
            activity["local_date"] = _local_date(activity).isoformat()

        runs = [activity for activity in activities if activity["is_run"]]
        total_distance = sum(float(a.get("distance_m") or 0) for a in runs)
        total_duration = sum(float(a.get("duration_s") or 0) for a in runs)
        avg_hr_values = [float(a["avg_hr"]) for a in runs if a.get("avg_hr") is not None]
        avg_pace_seconds = (
            total_duration / (total_distance / 1000.0) if total_distance > 0 else None
        )
        avg_pace_text = (
            f"{int(avg_pace_seconds // 60)}:{int(round(avg_pace_seconds % 60)):02d}/km"
            if avg_pace_seconds
            else "-"
        )

        weekly: dict[str, dict[str, float]] = defaultdict(
            lambda: {"distance_m": 0.0, "duration_s": 0.0, "runs": 0, "load": 0.0}
        )
        weekly_load: dict[str, float] = defaultdict(float)
        daily_load: dict[str, float] = defaultdict(float)
        for activity in activities:
            load = activity.get("training_load") or 0.0
            week = _week_start(_local_date(activity)).isoformat()
            weekly_load[week] += float(load)
            daily_load[activity["local_date"]] += float(load)
            if activity["is_run"]:
                weekly[week]["distance_m"] += float(activity.get("distance_m") or 0)
                weekly[week]["duration_s"] += float(activity.get("duration_s") or 0)
                weekly[week]["runs"] += 1
                weekly[week]["load"] += float(load)

        dates = _date_list(start, end)
        metric_series: dict[str, list[float | None]] = {}
        for name, values in metrics.items():
            metric_series[name] = [values.get(date) for date in dates]

        sleep_total = metrics.get("sleep_total_s", {})
        sleep_awake = metrics.get("sleep_awake_s", {})
        sleep_efficiency: dict[str, float] = {}
        for date, total in sleep_total.items():
            awake = sleep_awake.get(date, 0.0) or 0.0
            denom = total + awake
            if denom > 0:
                sleep_efficiency[date] = total / denom * 100.0

        correlations = []
        def add_correlation(label: str, pairs: list[tuple[float, float]]) -> None:
            r, n = pearson(pairs)
            if r is not None and n >= 5:
                correlations.append(
                    {"label": label, "r": round(r, 3), "n": n}
                )

        hrv = metrics.get("hrv_last_night_avg", {})
        resting = metrics.get("resting_hr", {})
        stress = metrics.get("stress_overall", {})
        bb_low = metrics.get("body_battery_low", {})
        add_correlation(
            "睡眠时长 vs 夜间 HRV",
            [
                (sleep_total[d], hrv[d])
                for d in sleep_total.keys() & hrv.keys()
            ],
        )
        add_correlation(
            "静息心率 vs 夜间 HRV",
            [(resting[d], hrv[d]) for d in resting.keys() & hrv.keys()],
        )
        add_correlation(
            "压力 vs Body Battery 低值",
            [(stress[d], bb_low[d]) for d in stress.keys() & bb_low.keys()],
        )
        add_correlation(
            "睡眠时长 vs 睡眠评分",
            [
                (sleep_total[d], metrics["sleep_score"][d])
                for d in sleep_total.keys() & metrics.get("sleep_score", {}).keys()
            ],
        )
        next_hrv_pairs = []
        next_sleep_pairs = []
        for date, load in daily_load.items():
            current = dt.date.fromisoformat(date)
            next_date = (current + dt.timedelta(days=1)).isoformat()
            if next_date in hrv:
                next_hrv_pairs.append((load, hrv[next_date]))
            if next_date in sleep_total:
                next_sleep_pairs.append((load, sleep_total[next_date]))
        add_correlation("当日训练负荷 vs 次日 HRV", next_hrv_pairs)
        add_correlation("当日训练负荷 vs 次日睡眠时长", next_sleep_pairs)

        def avg(series: dict[str, float]) -> float | None:
            values = [v for v in series.values() if v is not None]
            return sum(values) / len(values) if values else None

        summary = {
            "generated_at": now_iso(),
            "range": {"from": start.isoformat(), "to": end.isoformat()},
            "source": {
                "sync_db": str(SYNC_DB),
                "data_db": str(DATA_DB),
                "read_only": True,
            },
            "counts": {
                "activities": len(activities),
                "runs": len(runs),
                "other": len(activities) - len(runs),
            },
            "kpis": {
                "running_distance_km": round(total_distance / 1000.0, 2),
                "running_duration_s": round(total_duration),
                "avg_pace": avg_pace_text,
                "avg_run_hr": round(sum(avg_hr_values) / len(avg_hr_values), 1)
                if avg_hr_values
                else None,
                "avg_sleep_h": round((avg(sleep_total) or 0) / 3600.0, 2)
                if sleep_total
                else None,
                "avg_sleep_efficiency_pct": round(avg(sleep_efficiency), 1)
                if sleep_efficiency
                else None,
                "avg_hrv_ms": round(avg(hrv), 1) if hrv else None,
                "avg_stress": round(avg(stress), 1) if stress else None,
                "avg_body_battery_low": round(avg(bb_low), 1) if bb_low else None,
            },
            "weekly_running": [
                {
                    "week_start": week,
                    "runs": int(values["runs"]),
                    "distance_km": round(values["distance_m"] / 1000.0, 2),
                    "duration_s": round(values["duration_s"]),
                }
                for week, values in sorted(weekly.items())
            ],
            "weekly_training_load": [
                {"week_start": week, "load": round(value, 1)}
                for week, value in sorted(weekly_load.items())
            ],
            "runs": [
                {
                    "activity_id": str(a.get("source_activity_id")),
                    "date": a["local_date"],
                    "name": a.get("name"),
                    "distance_km": round(float(a.get("distance_m") or 0) / 1000.0, 2),
                    "duration_s": round(float(a.get("duration_s") or 0)),
                    "pace": a["pace"],
                    "avg_hr": a.get("avg_hr"),
                    "max_hr": a.get("max_hr"),
                    "training_load": a.get("training_load"),
                    "load_source": a.get("load_source"),
                }
                for a in sorted(runs, key=lambda x: x.get("start_time_utc") or 0, reverse=True)
            ],
            "hr_zones_seconds": {label: round(value) for label, value in zones.items()},
            "hr_zones_pct": (
                {
                    label: round(value / sum(zones.values()) * 100.0, 1)
                    for label, value in zones.items()
                }
                if sum(zones.values()) > 0
                else {}
            ),
            "daily_metrics": {
                name: {
                    date: value
                    for date, value in values.items()
                }
                for name, values in metrics.items()
            },
            "sleep_efficiency": sleep_efficiency,
            "correlations": correlations,
            "notes": [
                "分析只读 sync.sqlite3 + garmin.db（SQLite mode=ro），不写服务数据库。",
                "心率区间按每条活动 maxHR 的百分比，用 FIT records 时间加权计算。",
                "训练负荷优先取 FIT session.training_load_peak；缺失时用 duration×avgHR 估算。",
                "睡眠效率 = 总睡眠 / (总睡眠 + 清醒) × 100。",
                "相关性为 Pearson r，样本 n 很小，仅作探索，不代表因果。",
            ],
        }
        summary["daily_series"] = {
            "dates": dates,
            "hrv": metric_series.get("hrv_last_night_avg", []),
            "sleep_hours": [
                round(v / 3600.0, 2) if v is not None else None
                for v in metric_series.get("sleep_total_s", [])
            ],
            "sleep_score": metric_series.get("sleep_score", []),
            "sleep_efficiency": [
                round(sleep_efficiency.get(d), 1) if sleep_efficiency.get(d) is not None else None
                for d in dates
            ],
            "stress": metric_series.get("stress_overall", []),
            "body_battery_high": metric_series.get("body_battery_high", []),
            "body_battery_low": metric_series.get("body_battery_low", []),
            "resting_hr": metric_series.get("resting_hr", []),
            "steps": metric_series.get("steps", []),
        }
        return summary
    finally:
        if data_conn is not None:
            data_conn.close()
        sync_conn.close()


def svg_bars(
    items: list[tuple[str, float | None]],
    *,
    color: str = "#5eead4",
    value_suffix: str = "",
    y_label: str = "",
) -> str:
    width, height = 760, 220
    pad_left, pad_right, pad_top, pad_bottom = 48, 16, 16, 34
    values = [value for _, value in items if value is not None]
    max_value = max(values) if values else 1.0
    max_value = max(max_value, 1.0)
    plot_w = width - pad_left - pad_right
    plot_h = height - pad_top - pad_bottom
    bar_slot = plot_w / max(len(items), 1)
    bar_w = max(4.0, bar_slot * 0.62)
    parts = [f'<svg viewBox="0 0 {width} {height}" role="img">']
    for tick in range(4):
        value = max_value * tick / 3
        y = pad_top + plot_h - (value / max_value) * plot_h
        parts.append(
            f'<line x1="{pad_left}" y1="{y:.1f}" x2="{width-pad_right}" y2="{y:.1f}" class="grid"/>'
        )
        parts.append(
            f'<text x="{pad_left-8}" y="{y+4:.1f}" class="axis" text-anchor="end">{value:.0f}</text>'
        )
    for index, (label, value) in enumerate(items):
        x = pad_left + index * bar_slot + (bar_slot - bar_w) / 2
        if value is None:
            continue
        bar_h = max(1.0, (value / max_value) * plot_h)
        y = pad_top + plot_h - bar_h
        parts.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" height="{bar_h:.1f}" rx="3" fill="{color}">'
            f"<title>{html.escape(label)}: {value:.1f}{value_suffix}</title></rect>"
        )
        if index % max(1, len(items) // 10) == 0:
            parts.append(
                f'<text x="{x+bar_w/2:.1f}" y="{height-12}" class="axis" text-anchor="middle">{html.escape(label)}</text>'
            )
    if y_label:
        parts.append(f'<text x="12" y="{pad_top+12}" class="axis">{html.escape(y_label)}</text>')
    parts.append("</svg>")
    return "".join(parts)


def svg_line(
    items: list[tuple[str, float | None]],
    *,
    color: str = "#818cf8",
    unit: str = "",
) -> str:
    width, height = 760, 220
    pad_left, pad_right, pad_top, pad_bottom = 48, 16, 16, 34
    values = [value for _, value in items if value is not None]
    if not values:
        return '<p class="muted">无数据</p>'
    min_value, max_value = min(values), max(values)
    if max_value == min_value:
        max_value += 1
        min_value -= 1
    padding = (max_value - min_value) * 0.12
    min_value -= padding
    max_value += padding
    plot_w = width - pad_left - pad_right
    plot_h = height - pad_top - pad_bottom

    def point(index: int, value: float) -> tuple[float, float]:
        x = pad_left + (index / max(len(items) - 1, 1)) * plot_w
        y = pad_top + plot_h - ((value - min_value) / (max_value - min_value)) * plot_h
        return x, y

    parts = [f'<svg viewBox="0 0 {width} {height}" role="img">']
    for tick in range(4):
        value = min_value + (max_value - min_value) * tick / 3
        y = pad_top + plot_h - (tick / 3) * plot_h
        parts.append(
            f'<line x1="{pad_left}" y1="{y:.1f}" x2="{width-pad_right}" y2="{y:.1f}" class="grid"/>'
        )
        parts.append(
            f'<text x="{pad_left-8}" y="{y+4:.1f}" class="axis" text-anchor="end">{value:.1f}</text>'
        )
    segment: list[str] = []
    for index, (label, value) in enumerate(items):
        if value is None:
            if len(segment) > 1:
                parts.append(
                    f'<polyline points="{" ".join(segment)}" fill="none" stroke="{color}" stroke-width="2.5"/>'
                )
            segment = []
            continue
        x, y = point(index, value)
        segment.append(f"{x:.1f},{y:.1f}")
        parts.append(
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3" fill="{color}"><title>{html.escape(label)}: {value:.1f}{unit}</title></circle>'
        )
    if len(segment) > 1:
        parts.append(
            f'<polyline points="{" ".join(segment)}" fill="none" stroke="{color}" stroke-width="2.5"/>'
        )
    if items:
        parts.append(
            f'<text x="{pad_left}" y="{height-12}" class="axis">{html.escape(items[0][0])}</text>'
        )
        parts.append(
            f'<text x="{width-pad_right}" y="{height-12}" class="axis" text-anchor="end">{html.escape(items[-1][0])}</text>'
        )
    parts.append("</svg>")
    return "".join(parts)


def svg_multi_line(
    series: list[tuple[str, str, list[float | None]]],
    dates: list[str],
) -> str:
    width, height = 760, 220
    pad_left, pad_right, pad_top, pad_bottom = 48, 16, 16, 34
    values = [v for _, _, values in series for v in values if v is not None]
    if not values or not dates:
        return '<p class="muted">无数据</p>'
    min_value, max_value = min(values), max(values)
    if max_value == min_value:
        max_value += 1
        min_value -= 1
    padding = (max_value - min_value) * 0.12
    min_value -= padding
    max_value += padding
    plot_w = width - pad_left - pad_right
    plot_h = height - pad_top - pad_bottom
    parts = [f'<svg viewBox="0 0 {width} {height}" role="img">']
    for tick in range(4):
        value = min_value + (max_value - min_value) * tick / 3
        y = pad_top + plot_h - (tick / 3) * plot_h
        parts.append(
            f'<line x1="{pad_left}" y1="{y:.1f}" x2="{width-pad_right}" y2="{y:.1f}" class="grid"/>'
        )
        parts.append(
            f'<text x="{pad_left-8}" y="{y+4:.1f}" class="axis" text-anchor="end">{value:.0f}</text>'
        )
    for name, color, values in series:
        segment: list[str] = []
        for index, value in enumerate(values):
            if value is None:
                if len(segment) > 1:
                    parts.append(
                        f'<polyline points="{" ".join(segment)}" fill="none" stroke="{color}" stroke-width="2.5"/>'
                    )
                segment = []
                continue
            x = pad_left + (index / max(len(dates) - 1, 1)) * plot_w
            y = pad_top + plot_h - ((value - min_value) / (max_value - min_value)) * plot_h
            segment.append(f"{x:.1f},{y:.1f}")
        if len(segment) > 1:
            parts.append(
                f'<polyline points="{" ".join(segment)}" fill="none" stroke="{color}" stroke-width="2.5"/>'
            )
    legend_x = pad_left
    for name, color, _ in series:
        parts.append(f'<circle cx="{legend_x+8}" cy="12" r="4" fill="{color}"/>')
        parts.append(f'<text x="{legend_x+18}" y="16" class="axis">{html.escape(name)}</text>')
        legend_x += 120
    parts.append(
        f'<text x="{pad_left}" y="{height-12}" class="axis">{html.escape(dates[0])}</text>'
    )
    parts.append(
        f'<text x="{width-pad_right}" y="{height-12}" class="axis" text-anchor="end">{html.escape(dates[-1])}</text>'
    )
    parts.append("</svg>")
    return "".join(parts)


def render_html(summary: dict[str, Any]) -> str:
    kpis = summary["kpis"]
    dates = summary["daily_series"]["dates"]
    weekly = summary["weekly_running"]
    weekly_labels = [item["week_start"][5:] for item in weekly]
    weekly_values = [item["distance_km"] for item in weekly]
    load_items = [
        (item["week_start"][5:], item["load"]) for item in summary["weekly_training_load"]
    ]
    hrv = summary["daily_series"]["hrv"]
    sleep_hours = summary["daily_series"]["sleep_hours"]
    sleep_eff = summary["daily_series"]["sleep_efficiency"]
    stress = summary["daily_series"]["stress"]
    bb_high = summary["daily_series"]["body_battery_high"]
    bb_low = summary["daily_series"]["body_battery_low"]

    def series_items(values: list[float | None]) -> list[tuple[str, float | None]]:
        return list(zip(dates, values))

    zone_pct = summary["hr_zones_pct"]
    zone_total = sum(zone_pct.values()) or 1.0
    zone_colors = ["#64748b", "#38bdf8", "#34d399", "#fbbf24", "#fb7185"]
    zone_segments = "".join(
        f'<span class="zone" style="width:{zone_pct.get(label,0)/zone_total*100:.1f}%;background:{zone_colors[index]}" '
        f'title="{html.escape(label)}: {zone_pct.get(label,0):.1f}%"></span>'
        for index, label in enumerate(ZONE_LABELS)
    )
    zone_legend = "".join(
        f'<span><i style="background:{zone_colors[index]}"></i>{html.escape(label)} {zone_pct.get(label,0):.1f}%</span>'
        for index, label in enumerate(ZONE_LABELS)
    )
    run_rows = "".join(
        f"<tr><td>{html.escape(str(run.get('date') or ''))}</td>"
        f"<td>{html.escape(str(run.get('name') or ''))}</td>"
        f"<td>{run.get('distance_km')} km</td><td>{fmt_seconds(run.get('duration_s'))}</td>"
        f"<td>{html.escape(str(run.get('pace') or '-'))}</td>"
        f"<td>{fmt_num(run.get('avg_hr'),0)}</td><td>{fmt_num(run.get('max_hr'),0)}</td>"
        f"<td>{fmt_num(run.get('training_load'),1)}</td></tr>"
        for run in summary["runs"]
    )
    corr_rows = "".join(
        f"<tr><td>{html.escape(item['label'])}</td>"
        f"<td class=\"{'pos' if item['r']>=0 else 'neg'}\">{item['r']:+.3f}</td>"
        f"<td>{item['n']}</td></tr>"
        for item in summary["correlations"]
    )
    notes = "".join(f"<li>{html.escape(note)}</li>" for note in summary["notes"])

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Garmin 训练与健康分析 {summary['range']['from']}..{summary['range']['to']}</title>
<style>
:root {{
  --bg:#080d1a; --card:#10182b; --card2:#0d1424; --text:#e8eefc; --muted:#8fa0c0;
  --line:#22304d; --accent:#5eead4; --accent2:#818cf8; --warn:#fbbf24; --bad:#fb7185;
}}
* {{ box-sizing:border-box; }}
body {{ margin:0; background:radial-gradient(1200px 600px at 20% -10%, #172554 0%, var(--bg) 60%);
  color:var(--text); font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Hiragino Sans GB",sans-serif; }}
.wrap {{ max-width:1180px; margin:0 auto; padding:34px 22px 60px; }}
.hero {{ padding:30px; border:1px solid var(--line); border-radius:22px;
  background:linear-gradient(135deg, rgba(94,234,212,.12), rgba(129,140,248,.12)), var(--card); }}
h1 {{ margin:0 0 8px; font-size:30px; letter-spacing:-.02em; }}
.sub {{ color:var(--muted); font-size:14px; }}
.badge {{ display:inline-block; padding:4px 9px; border:1px solid var(--line); border-radius:999px;
  color:var(--accent); font-size:12px; margin-right:6px; }}
.grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(215px,1fr)); gap:14px; margin:18px 0; }}
.kpi {{ background:var(--card); border:1px solid var(--line); border-radius:16px; padding:16px 18px; }}
.kpi .label {{ color:var(--muted); font-size:12px; }}
.kpi .value {{ font-size:26px; font-weight:700; margin-top:6px; }}
.kpi .hint {{ color:var(--muted); font-size:12px; margin-top:4px; }}
.section {{ background:var(--card); border:1px solid var(--line); border-radius:18px; padding:20px; margin:18px 0; }}
.section h2 {{ margin:0 0 6px; font-size:19px; }}
.section p {{ color:var(--muted); font-size:13px; margin:0 0 14px; }}
.grid2 {{ display:grid; grid-template-columns:1fr 1fr; gap:16px; }}
@media (max-width:800px) {{ .grid2 {{ grid-template-columns:1fr; }} }}
svg {{ width:100%; height:auto; display:block; }}
.grid-line, .grid {{ stroke:#22304d; stroke-width:1; }}
.axis {{ fill:var(--muted); font-size:10px; }}
.muted {{ color:var(--muted); }}
table {{ width:100%; border-collapse:collapse; font-size:13px; }}
th,td {{ text-align:left; padding:8px 7px; border-bottom:1px solid var(--line); white-space:nowrap; }}
th {{ color:var(--muted); font-weight:600; font-size:12px; }}
.pos {{ color:var(--accent); }} .neg {{ color:var(--bad); }}
.zoneline {{ display:flex; height:22px; border-radius:999px; overflow:hidden; background:var(--card2); }}
.zone {{ display:block; height:100%; }}
.legend {{ display:flex; gap:14px; flex-wrap:wrap; color:var(--muted); font-size:12px; margin-top:10px; }}
.legend i {{ display:inline-block; width:9px; height:9px; border-radius:50%; margin-right:5px; }}
.note {{ color:var(--muted); font-size:12px; line-height:1.7; }}
.footer {{ color:var(--muted); font-size:12px; margin-top:28px; }}
</style>
</head>
<body><div class="wrap">
<div class="hero">
  <div><span class="badge">M6 分析层</span><span class="badge">只读 SQLite</span><span class="badge">自包含报告</span></div>
  <h1>Garmin 训练与健康分析</h1>
  <div class="sub">{summary['range']['from']} .. {summary['range']['to']} · 生成于 {summary['generated_at']} ·
  来源 sync.sqlite3 + garmin.db（mode=ro）</div>
</div>

<div class="grid">
  <div class="kpi"><div class="label">活动 / 跑步</div><div class="value">{summary['counts']['activities']} / {summary['counts']['runs']}</div><div class="hint">其余 {summary['counts']['other']} 条力量等</div></div>
  <div class="kpi"><div class="label">跑步里程</div><div class="value">{kpis['running_distance_km']} km</div><div class="hint">平均配速 {html.escape(str(kpis['avg_pace']))}</div></div>
  <div class="kpi"><div class="label">平均跑步心率</div><div class="value">{fmt_num(kpis['avg_run_hr'],0,' bpm')}</div><div class="hint">按每条活动平均</div></div>
  <div class="kpi"><div class="label">平均睡眠</div><div class="value">{fmt_num(kpis['avg_sleep_h'],1,' h')}</div><div class="hint">效率 {fmt_num(kpis['avg_sleep_efficiency_pct'],1,'%')}</div></div>
  <div class="kpi"><div class="label">平均夜间 HRV</div><div class="value">{fmt_num(kpis['avg_hrv_ms'],1,' ms')}</div><div class="hint">仅实际返回天数</div></div>
  <div class="kpi"><div class="label">平均压力</div><div class="value">{fmt_num(kpis['avg_stress'],1)}</div><div class="hint">Body Battery 低值均值 {fmt_num(kpis['avg_body_battery_low'],1)}</div></div>
</div>

<div class="section">
  <h2>周跑量</h2>
  <p>按跑步活动本地日期归到周一。{len(weekly)} 个有跑步的周。</p>
  {svg_bars(list(zip(weekly_labels, weekly_values)), color="#5eead4", value_suffix=" km", y_label="km")}
</div>

<div class="section">
  <h2>跑步明细与配速</h2>
  <p>配速 = 时长 / 距离；训练负荷优先取 FIT 的 training_load_peak。</p>
  <table><thead><tr><th>日期</th><th>名称</th><th>距离</th><th>时长</th><th>配速</th><th>均心率</th><th>最大心率</th><th>负荷</th></tr></thead>
  <tbody>{run_rows or '<tr><td colspan="8" class="muted">无跑步数据</td></tr>'}</tbody></table>
</div>

<div class="section">
  <h2>心率区间</h2>
  <p>按每条活动 maxHR 的百分比，用 records 时间加权；共 {sum(summary['hr_zones_seconds'].values())/60:.0f} 分钟有 HR 记录。</p>
  <div class="zoneline">{zone_segments}</div>
  <div class="legend">{zone_legend}</div>
</div>

<div class="section">
  <h2>HRV 趋势</h2>
  <p>夜间平均 HRV（ms），缺失日期保留断点。</p>
  {svg_line(series_items(hrv), color="#818cf8", unit=" ms")}
</div>

<div class="section grid2">
  <div>
    <h2>睡眠时长</h2>
    <p>每天总睡眠小时。</p>
    {svg_line(series_items(sleep_hours), color="#38bdf8", unit=" h")}
  </div>
  <div>
    <h2>睡眠效率</h2>
    <p>总睡眠 / (总睡眠 + 清醒) × 100。</p>
    {svg_line(series_items(sleep_eff), color="#5eead4", unit="%")}
  </div>
</div>

<div class="section grid2">
  <div>
    <h2>压力</h2>
    <p>Garmin 日均压力（越低越好）。</p>
    {svg_line(series_items(stress), color="#fbbf24")}
  </div>
  <div>
    <h2>Body Battery</h2>
    <p>每日高/低值。</p>
    {svg_multi_line([("高", "#5eead4", bb_high), ("低", "#fb7185", bb_low)], dates)}
  </div>
</div>

<div class="section">
  <h2>周训练负荷</h2>
  <p>FIT training_load_peak；缺失时用 duration×avgHR 估算。不同运动类型的绝对负荷不可直接比较。</p>
  {svg_bars(load_items, color="#818cf8", y_label="load")}
</div>

<div class="section">
  <h2>基础相关性</h2>
  <p>Pearson r，样本天数 n；仅探索，不代表因果。</p>
  <table><thead><tr><th>关系</th><th>r</th><th>n</th></tr></thead>
  <tbody>{corr_rows or '<tr><td colspan="3" class="muted">样本不足，未计算</td></tr>'}</tbody></table>
</div>

<div class="section">
  <h2>数据说明</h2>
  <ul class="note">{notes}</ul>
</div>

<div class="footer">garmin-bridge M6 · 本报告为单文件自包含 HTML，无外部脚本/图片/字体依赖。</div>
</div></body></html>"""


def write_report(summary: dict[str, Any], output: Path) -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(output.parent, 0o700)
    output.write_text(render_html(summary), encoding="utf-8")
    os.chmod(output, 0o600)
    summary_path = output.with_suffix(".summary.json")
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    os.chmod(summary_path, 0o600)
    return output


def export_csv(start: dt.date, end: dt.date, output_dir: Path) -> dict[str, str]:
    sync_conn = connect_ro(SYNC_DB)
    data_conn = connect_ro(DATA_DB) if DATA_DB.exists() else None
    output_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(output_dir, 0o700)
    try:
        activities = load_activities(sync_conn, data_conn, start, end)
        for activity in activities:
            load, source = _fit_load(activity.get("fit_path"))
            activity["training_load"] = load
            activity["load_source"] = source
        activity_path = output_dir / f"activities-{start.isoformat()}-{end.isoformat()}.csv"
        with activity_path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(
                [
                    "source_activity_id",
                    "intl_activity_id",
                    "sync_status",
                    "name",
                    "activity_type",
                    "start_time_utc",
                    "start_time_local",
                    "distance_m",
                    "duration_s",
                    "avg_hr",
                    "max_hr",
                    "calories",
                    "training_load",
                    "load_source",
                ]
            )
            for item in activities:
                writer.writerow(
                    [
                        item.get("source_activity_id"),
                        item.get("intl_activity_id"),
                        item.get("sync_status"),
                        item.get("name"),
                        item.get("activity_type"),
                        item.get("start_time_utc"),
                        item.get("start_time_local"),
                        item.get("distance_m"),
                        item.get("duration_s"),
                        item.get("avg_hr"),
                        item.get("max_hr"),
                        item.get("calories"),
                        item.get("training_load"),
                        item.get("load_source"),
                    ]
                )
        os.chmod(activity_path, 0o600)

        metrics_path = output_dir / f"daily-metrics-{start.isoformat()}-{end.isoformat()}.csv"
        with metrics_path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["date", "metric", "value", "unit", "source"])
            if data_conn is not None:
                for row in data_conn.execute(
                    """
                    SELECT date, metric, value, unit, source FROM daily_metrics
                    WHERE date >= ? AND date <= ?
                    ORDER BY date, metric
                    """,
                    (start.isoformat(), end.isoformat()),
                ).fetchall():
                    writer.writerow(
                        [row["date"], row["metric"], row["value"], row["unit"], row["source"]]
                    )
        os.chmod(metrics_path, 0o600)
        return {
            "activities_csv": str(activity_path),
            "daily_metrics_csv": str(metrics_path),
        }
    finally:
        if data_conn is not None:
            data_conn.close()
        sync_conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Garmin M6 分析层（只读）")
    sub = parser.add_subparsers(dest="command", required=True)
    report = sub.add_parser("report", help="生成自包含 HTML 报告")
    report.add_argument("--days", type=int, default=30)
    report.add_argument("--from", dest="from_date")
    report.add_argument("--to", dest="to_date")
    report.add_argument("--output", default=None)
    export = sub.add_parser("export", help="导出 activities/daily metrics CSV")
    export.add_argument("--days", type=int, default=30)
    export.add_argument("--from", dest="from_date")
    export.add_argument("--to", dest="to_date")
    export.add_argument("--output", default="exports")
    args = parser.parse_args(argv)
    start, end = resolve_range(args.days, args.from_date, args.to_date)
    if args.command == "report":
        summary = build_analysis(start, end)
        output = Path(
            args.output
            or f"reports/analysis-{start.isoformat()}-{end.isoformat()}.html"
        )
        written = write_report(summary, output)
        print(f"report: {written}")
        print(f"summary: {written.with_suffix('.summary.json')}")
        print(
            f"activities={summary['counts']['activities']} runs={summary['counts']['runs']} "
            f"distance_km={summary['kpis']['running_distance_km']} "
            f"correlations={len(summary['correlations'])}"
        )
        return 0
    if args.command == "export":
        result = export_csv(start, end, Path(args.output))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
