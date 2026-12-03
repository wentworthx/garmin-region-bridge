#!/usr/bin/env python3
"""M5 只读探测：HRV/睡眠/压力/Body Battery/静息心率/步数等。

只读 Garmin 接口；默认把 CN 的日级指标写入 garmin.db 的 daily_metrics。
不打印具体健康数值，报告只记录字段结构、可用性和计数。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Callable

from garminconnect import Garmin

import garmin_bridge as gb
import garmin_data

UTC = dt.timezone.utc
HOME = Path(os.environ.get("GARMIN_BRIDGE_HOME", "~/.garmin-bridge")).expanduser()
TOKEN_FILES = {"cn": HOME / "cn.json", "intl": HOME / "intl.json"}
REPORT_PATH = Path("reports/m5-probe.json")


def now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def shape(value: Any) -> dict[str, Any]:
    """只描述结构，不输出健康数值。"""
    if value is None:
        return {"type": "null", "empty": True}
    if isinstance(value, dict):
        result: dict[str, Any] = {
            "type": "dict",
            "keys": sorted(value.keys()),
            "empty": len(value) == 0,
        }
        nested: dict[str, Any] = {}
        for key, item in value.items():
            if isinstance(item, dict):
                nested[key] = {
                    "type": "dict",
                    "keys": sorted(item.keys()),
                    "empty": len(item) == 0,
                }
            elif isinstance(item, list):
                nested[key] = {
                    "type": "list",
                    "count": len(item),
                    "first_keys": sorted(item[0].keys())
                    if item and isinstance(item[0], dict)
                    else None,
                }
        if nested:
            result["nested"] = nested
        return result
    if isinstance(value, list):
        return {
            "type": "list",
            "count": len(value),
            "empty": len(value) == 0,
            "first_keys": sorted(value[0].keys())
            if value and isinstance(value[0], dict)
            else None,
        }
    return {"type": type(value).__name__, "empty": value in (None, "", 0)}


def client_for(region: str) -> Garmin:
    token = TOKEN_FILES[region]
    if not token.exists():
        raise RuntimeError(f"缺少 token: {token}")
    client = Garmin(is_cn=(region == "cn"), retry_attempts=0)
    client.client.load(str(token))
    client.client._tokenstore_path = None
    return client


def _chunks(start: str, end: str):
    """Garmin 部分 range API 最多允许 28 天差，拆成不超过 28 个日期的块。"""
    current = dt.date.fromisoformat(start)
    last = dt.date.fromisoformat(end)
    while current <= last:
        chunk_end = min(last, current + dt.timedelta(days=27))
        yield current.isoformat(), chunk_end.isoformat()
        current = chunk_end + dt.timedelta(days=1)


def _merge_list(fn: Callable[[str, str], Any], start: str, end: str) -> list[Any]:
    merged: list[Any] = []
    for chunk_start, chunk_end in _chunks(start, end):
        value = fn(chunk_start, chunk_end)
        if isinstance(value, list):
            merged.extend(value)
    return merged


def _merge_hrv(fn: Callable[[str, str], Any], start: str, end: str) -> dict[str, Any]:
    summaries: list[Any] = []
    other: dict[str, Any] = {}
    for chunk_start, chunk_end in _chunks(start, end):
        value = fn(chunk_start, chunk_end)
        if isinstance(value, dict):
            summaries.extend(value.get("hrvSummaries") or [])
            for key, item in value.items():
                if key != "hrvSummaries":
                    other.setdefault(key, item)
    return {"hrvSummaries": summaries, **other}


def _merge_daily_values(
    fn: Callable[[str, str], Any], start: str, end: str
) -> dict[str, Any]:
    values: list[Any] = []
    for chunk_start, chunk_end in _chunks(start, end):
        value = fn(chunk_start, chunk_end)
        if isinstance(value, dict):
            values.extend(value.get("values") or [])
    return {"values": values}


def probe_region(
    region: str, start: str, end: str, delay: float
) -> tuple[dict[str, Any], dict[str, Any]]:
    client = client_for(region)
    methods: list[tuple[str, Callable[[], Any]]] = [
        ("hrv_range", lambda: _merge_hrv(client.get_hrv_data_range, start, end)),
        ("sleep_daily", lambda: _merge_list(client.get_sleep_daily, start, end)),
        (
            "daily_stress",
            lambda: _merge_list(client.get_daily_stress_stats, start, end),
        ),
        (
            "daily_body_battery",
            lambda: _merge_list(client.get_daily_body_battery_stats, start, end),
        ),
        (
            "daily_heart_rate",
            lambda: _merge_list(client.get_daily_heart_rate_stats, start, end),
        ),
        (
            "daily_steps",
            lambda: _merge_daily_values(
                lambda s, e: client.get_daily_stats(s, e, stats_type="STEPS"),
                start,
                end,
            ),
        ),
        (
            "daily_calories",
            lambda: _merge_daily_values(
                lambda s, e: client.get_daily_stats(s, e, stats_type="CALORIES"),
                start,
                end,
            ),
        ),
        ("respiration", lambda: client.get_respiration_data(end)),
        ("spo2", lambda: client.get_spo2_data(end)),
        # 范围接口为空时，单日接口仍可能可拿（尤其 INTL）
        ("hrv_single", lambda: client.get_hrv_data(end)),
        ("sleep_single", lambda: client.get_sleep_data(end)),
        ("stress_single", lambda: client.get_stress_data(end)),
        ("body_battery_single", lambda: client.get_body_battery(end, end)),
    ]
    results: dict[str, Any] = {}
    raw: dict[str, Any] = {}
    fatal = False
    for name, fn in methods:
        if fatal:
            results[name] = {"status": "skipped", "reason": "previous fatal error"}
            continue
        try:
            value = fn()
            results[name] = {
                "status": "empty" if value in (None, [], {}) else "ok",
                "shape": shape(value),
            }
            raw[name] = value
        except Exception as exc:
            if gb._is_rate_error(exc):
                results[name] = {
                    "status": "rate_limited",
                    "error": gb._short_error(exc),
                }
                fatal = True
            elif gb._is_auth_error(exc):
                results[name] = {
                    "status": "auth_error",
                    "error": gb._short_error(exc),
                }
                fatal = True
            else:
                results[name] = {
                    "status": "error",
                    "error": gb._short_error(exc),
                }
        if delay > 0:
            time.sleep(delay)
    return results, raw


def ingest_cn_metrics(
    raw: dict[str, Any], db_path: Path, source: str = "garmin_cn"
) -> dict[str, int]:
    conn = garmin_data.open_db(db_path)
    count = 0
    try:
        hrv = raw.get("hrv_range") or {}
        for item in hrv.get("hrvSummaries") or []:
            date = item.get("calendarDate")
            if not date:
                continue
            for metric, key, unit in (
                ("hrv_last_night_avg", "lastNightAvg", "ms"),
                ("hrv_weekly_avg", "weeklyAvg", "ms"),
                ("hrv_baseline", "baseline", "ms"),
                ("hrv_status", "status", None),
            ):
                value = item.get(key)
                if isinstance(value, (int, float)):
                    garmin_data.upsert_daily_metric(
                        conn, date=date, metric=metric, value=float(value),
                        unit=unit, source=source,
                    )
                    count += 1

        for item in raw.get("sleep_daily") or []:
            date = item.get("calendarDate")
            values = item.get("values") or {}
            if not date or not isinstance(values, dict):
                continue
            for metric, key, unit in (
                ("sleep_total_s", "totalSleepTimeInSeconds", "s"),
                ("sleep_score", "sleepScore", "score"),
                ("sleep_deep_s", "deepTime", "s"),
                ("sleep_light_s", "lightTime", "s"),
                ("sleep_rem_s", "remTime", "s"),
                ("sleep_awake_s", "awakeTime", "s"),
                ("sleep_avg_hr", "avgHeartRate", "bpm"),
                ("sleep_avg_hrv", "avgOvernightHrv", "ms"),
                ("sleep_respiration", "respiration", "breaths/min"),
                ("sleep_spo2", "spO2", "%"),
                ("sleep_body_battery_change", "bodyBatteryChange", None),
            ):
                value = values.get(key)
                if isinstance(value, (int, float)):
                    garmin_data.upsert_daily_metric(
                        conn, date=date, metric=metric, value=float(value),
                        unit=unit, source=source,
                    )
                    count += 1

        for item in raw.get("daily_stress") or []:
            date = item.get("calendarDate")
            values = item.get("values") or {}
            if not date or not isinstance(values, dict):
                continue
            for metric, key, unit in (
                ("stress_overall", "overallStressLevel", None),
                ("stress_high_s", "highStressDuration", "s"),
                ("stress_medium_s", "mediumStressDuration", "s"),
                ("stress_low_s", "lowStressDuration", "s"),
                ("stress_rest_s", "restStressDuration", "s"),
            ):
                value = values.get(key)
                if isinstance(value, (int, float)):
                    garmin_data.upsert_daily_metric(
                        conn, date=date, metric=metric, value=float(value),
                        unit=unit, source=source,
                    )
                    count += 1

        for item in raw.get("daily_body_battery") or []:
            date = item.get("calendarDate")
            values = item.get("values") or {}
            if not date or not isinstance(values, dict):
                continue
            for metric, key in (
                ("body_battery_high", "highBodyBattery"),
                ("body_battery_low", "lowBodyBattery"),
            ):
                value = values.get(key)
                if isinstance(value, (int, float)):
                    garmin_data.upsert_daily_metric(
                        conn, date=date, metric=metric, value=float(value),
                        unit=None, source=source,
                    )
                    count += 1

        for item in raw.get("daily_heart_rate") or []:
            date = item.get("calendarDate")
            values = item.get("values") or {}
            if not date or not isinstance(values, dict):
                continue
            for metric, key in (
                ("resting_hr", "restingHR"),
                ("hr_max_avg", "wellnessMaxAvgHR"),
                ("hr_min_avg", "wellnessMinAvgHR"),
            ):
                value = values.get(key)
                if isinstance(value, (int, float)):
                    garmin_data.upsert_daily_metric(
                        conn, date=date, metric=metric, value=float(value),
                        unit="bpm", source=source,
                    )
                    count += 1

        for name, source_key in (("daily_steps", "steps"), ("daily_calories", "calories")):
            payload = raw.get(name) or {}
            for item in payload.get("values") or []:
                date = item.get("calendarDate")
                values = item.get("values") or {}
                if not date or not isinstance(values, dict):
                    continue
                if source_key == "steps":
                    mapping = (
                        ("steps", "totalSteps", "count"),
                        ("step_goal", "stepGoal", "count"),
                        ("step_distance_m", "totalDistance", "m"),
                    )
                else:
                    mapping = (
                        ("calories_total", "totalCalories", "kcal"),
                        ("calories_active", "activeCalories", "kcal"),
                        ("calories_resting", "restingCalories", "kcal"),
                    )
                for metric, key, unit in mapping:
                    value = values.get(key)
                    if isinstance(value, (int, float)):
                        garmin_data.upsert_daily_metric(
                            conn, date=date, metric=metric, value=float(value),
                            unit=unit, source=source,
                        )
                        count += 1
        conn.commit()
    finally:
        conn.close()
    return {"upserted": count}


def refresh_cn_recent(days: int = 2) -> dict[str, Any]:
    """只读刷新 CN 今天/昨天的核心日指标并入库。"""
    days = max(1, min(int(days), 3))
    today = dt.datetime.now().astimezone().date()
    start = today - dt.timedelta(days=days - 1)
    start_key, end_key = start.isoformat(), today.isoformat()
    client = client_for("cn")
    raw: dict[str, Any] = {}
    errors: list[str] = []
    calls: list[tuple[str, Callable[[], Any]]] = [
        ("hrv_range", lambda: _merge_hrv(client.get_hrv_data_range, start_key, end_key)),
        ("sleep_daily", lambda: _merge_list(client.get_sleep_daily, start_key, end_key)),
        (
            "daily_stress",
            lambda: _merge_list(client.get_daily_stress_stats, start_key, end_key),
        ),
        (
            "daily_body_battery",
            lambda: _merge_list(
                client.get_daily_body_battery_stats, start_key, end_key
            ),
        ),
    ]
    for name, fn in calls:
        try:
            raw[name] = fn()
        except Exception as exc:
            errors.append(f"{name}: {gb._short_error(exc)}")
            if gb._is_auth_error(exc) or gb._is_rate_error(exc):
                break
        time.sleep(0.2)
    ingest = (
        ingest_cn_metrics(raw, garmin_data.DEFAULT_DATA_DB)
        if raw
        else {"upserted": 0}
    )
    dates: set[str] = set()
    for item in (raw.get("hrv_range") or {}).get("hrvSummaries") or []:
        if item.get("calendarDate"):
            dates.add(item["calendarDate"])
    for key in ("sleep_daily", "daily_stress", "daily_body_battery"):
        for item in raw.get(key) or []:
            if item.get("calendarDate"):
                dates.add(item["calendarDate"])
    status = "ok" if not errors else ("partial" if raw else "error")
    return {
        "status": status,
        "window": {"from": start_key, "to": end_key, "days": days},
        "upserted": ingest.get("upserted", 0),
        "dates": sorted(dates),
        "errors": errors,
        "fetched_at": now_iso(),
        "source": "garmin_cn",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M5 健康指标只读探测")
    parser.add_argument("--region", choices=["cn", "intl", "both"], default="both")
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--delay", type=float, default=1.0)
    parser.add_argument("--no-ingest", action="store_true")
    parser.add_argument("--recent", action="store_true", help="只刷新 CN 今天/昨天核心指标")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--report", default=str(REPORT_PATH))
    args = parser.parse_args(argv)
    if not 1 <= args.days <= 30:
        parser.error("--days 必须在 1..30")
    if args.recent:
        result = refresh_cn_recent(args.days)
        if args.json:
            print(json.dumps(result, ensure_ascii=False))
        else:
            print(
                f"CN 最近指标: {result['status']} · "
                f"日期 {','.join(result['dates']) or '—'} · "
                f"upserted {result['upserted']}"
            )
            for item in result["errors"]:
                print(f"- {item}", file=sys.stderr)
        return 0 if result["status"] != "error" else 1

    today = dt.datetime.now().astimezone().date()
    end_date = today - dt.timedelta(days=1)
    start_date = end_date - dt.timedelta(days=args.days - 1)
    start, end = start_date.isoformat(), end_date.isoformat()
    regions = ["cn", "intl"] if args.region == "both" else [args.region]
    report: dict[str, Any] = {
        "generated_at": now_iso(),
        "window": {"from": start, "to": end, "days": args.days},
        "regions": {},
        "ingest": {},
        "notes": [
            "只读探测；不打印健康数值，只记录可用性和字段结构。",
            "CN 作为 daily_metrics 的主来源；INTL 只做可用性对照。",
        ],
    }
    all_raw: dict[str, dict[str, Any]] = {}
    for index, region in enumerate(regions):
        try:
            results, raw = probe_region(region, start, end, args.delay)
            report["regions"][region] = results
            all_raw[region] = raw
        except Exception as exc:
            report["regions"][region] = {
                "status": "error",
                "error": gb._short_error(exc),
            }
        if index + 1 < len(regions) and args.delay > 0:
            time.sleep(args.delay)

    if not args.no_ingest and "cn" in all_raw:
        try:
            report["ingest"]["cn"] = ingest_cn_metrics(
                all_raw["cn"], garmin_data.DEFAULT_DATA_DB
            )
        except Exception as exc:
            report["ingest"]["cn"] = {"error": gb._short_error(exc)}

    out = Path(args.report)
    out.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(out.parent, 0o700)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    os.chmod(out, 0o600)
    print(f"probe report: {out}")
    for region, methods in report["regions"].items():
        if isinstance(methods, dict) and "status" in methods:
            print(f"{region}: {methods['status']}")
            continue
        available = [
            name
            for name, info in methods.items()
            if isinstance(info, dict) and info.get("status") == "ok"
        ]
        print(f"{region}: available={available}")
    if report.get("ingest"):
        print(f"ingest: {report['ingest']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
