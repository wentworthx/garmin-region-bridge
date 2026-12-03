#!/usr/bin/env python3
"""CN 本地分析库与 CN 远端一致性检查 / FIT 补拉。

只做只读查询、FIT 下载和本地 ingest，不上传任何活动。

背景：sync 的 dedupe-skip 会在下载 FIT 前返回，而 garmin_data.ingest 只解析
artifacts/cn-*.fit，导致已同步但被跳过的 CN 活动缺失于 garmin.db。本模块以
sync.sqlite3（CN 活动清单）为准，补齐缺失 FIT，并缓存 CN 远端计数供 API 展示。

频率控制：
- 远端计数快照默认 7 天刷新一次，一次只拉 CN 活动列表（自动分页）。
- 补拉默认每次最多 20 条、每条间隔 2 秒；遇到 401/429/Cloudflare 立即停止。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

HOME = Path(os.environ.get("GARMIN_BRIDGE_HOME", "~/.garmin-bridge")).expanduser()
DATA_DB = HOME / "garmin.db"
SYNC_DB = HOME / "sync.sqlite3"
SNAPSHOT_PATH = HOME / "cn-remote-snapshot.json"
STATE_PATH = HOME / "consistency.json"
DEFAULT_DAYS = 365
DEFAULT_BACKFILL_LIMIT = 20
DEFAULT_REMOTE_MAX_AGE_DAYS = 7
BACKFILL_DELAY_S = 2.0


def now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    if tmp.exists() or tmp.is_symlink():
        tmp.unlink()
    tmp.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def _read_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _connect_ro(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def _window(days: int) -> tuple[dt.date, dt.date]:
    today = dt.datetime.now().astimezone().date()
    return today - dt.timedelta(days=max(days - 1, 0)), today


def _epoch_window(start: dt.date, end: dt.date) -> tuple[int, int]:
    tz = dt.datetime.now().astimezone().tzinfo
    return (
        int(dt.datetime.combine(start, dt.time.min, tzinfo=tz).timestamp()),
        int(dt.datetime.combine(end, dt.time.max, tzinfo=tz).timestamp()),
    )


def local_cn_rows(data_db: Path = DATA_DB) -> list[dict[str, Any]]:
    if not data_db.exists():
        return []
    conn = _connect_ro(data_db)
    try:
        return [
            dict(row)
            for row in conn.execute(
                """
                SELECT source_activity_id, start_time_utc, activity_type,
                       name, fit_path
                FROM activities WHERE source = 'garmin_cn'
                """
            )
        ]
    finally:
        conn.close()


def manifest_rows(sync_db: Path = SYNC_DB) -> list[dict[str, Any]]:
    if not sync_db.exists():
        return []
    conn = _connect_ro(sync_db)
    try:
        return [
            dict(row)
            for row in conn.execute(
                """
                SELECT cn_activity_id, intl_activity_id, start_time_utc,
                       activity_type, activity_name, status, last_report_path
                FROM activity_sync
                """
            )
        ]
    finally:
        conn.close()


def _filter_window(
    rows: list[dict[str, Any]], start_ts: int, end_ts: int, key: str
) -> list[dict[str, Any]]:
    return [
        row
        for row in rows
        if row.get(key) is not None and start_ts <= int(row[key]) <= end_ts
    ]


def missing_local_rows(
    days: int = DEFAULT_DAYS,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    start, end = _window(days)
    start_ts, end_ts = _epoch_window(start, end)
    local = local_cn_rows()
    manifest = manifest_rows()
    local_ids = {str(row.get("source_activity_id")) for row in local if row.get("source_activity_id")}
    manifest_window = _filter_window(manifest, start_ts, end_ts, "start_time_utc")
    missing = [
        row
        for row in manifest_window
        if str(row.get("cn_activity_id")) not in local_ids
    ]
    unknown = sum(1 for row in manifest if row.get("start_time_utc") is None)
    return missing, {
        "local_total": len(local),
        "local_in_window": len(_filter_window(local, start_ts, end_ts, "start_time_utc")),
        "manifest_total": len(manifest),
        "manifest_in_window": len(manifest_window),
        "manifest_unknown_start": unknown,
    }


def _snapshot_age_days(snapshot: dict[str, Any]) -> float | None:
    value = snapshot.get("generated_at")
    if not value:
        return None
    try:
        parsed = dt.datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()
    return (dt.datetime.now().astimezone() - parsed).total_seconds() / 86400


def read_remote_snapshot() -> dict[str, Any]:
    return _read_json(SNAPSHOT_PATH)


def fetch_remote_snapshot(days: int = DEFAULT_DAYS) -> dict[str, Any]:
    """拉取一次 CN 远端活动列表并缓存计数；只读，不上传。"""
    import garmin_bridge as gb

    start, end = _window(days)
    start_ts, end_ts = _epoch_window(start, end)
    paths = gb.Paths(home=HOME)
    client = gb._load_session(gb.REGIONS["cn"], paths)
    tz = gb._account_tz(client)
    activities = gb._activities_between(client, start, end)
    epochs: list[int] = []
    for activity in activities:
        epoch = gb._activity_epoch(activity, tz)
        if epoch is not None and start_ts <= epoch <= end_ts:
            epochs.append(epoch)
    snapshot = {
        "generated_at": now_iso(),
        "window": {
            "from": start.isoformat(),
            "to": end.isoformat(),
            "days": days,
        },
        "cn_remote_count": len(epochs),
        "min_start": min(epochs) if epochs else None,
        "max_start": max(epochs) if epochs else None,
        "source": "garmin_cn_activity_list",
        "request_estimate": len(activities) // 20 + 1,
    }
    _write_json(SNAPSHOT_PATH, snapshot)
    return snapshot


def ensure_remote_snapshot(
    days: int = DEFAULT_DAYS,
    max_age_days: int = DEFAULT_REMOTE_MAX_AGE_DAYS,
    *,
    force: bool = False,
) -> dict[str, Any]:
    previous = read_remote_snapshot()
    age = _snapshot_age_days(previous)
    same_window = (previous.get("window") or {}).get("days") == days
    if not force and previous and same_window and age is not None and age <= max_age_days:
        return {**previous, "stale": False, "age_days": round(age, 2)}
    try:
        snapshot = fetch_remote_snapshot(days)
        snapshot["stale"] = False
        snapshot["age_days"] = 0.0
        return snapshot
    except Exception as exc:
        fallback = dict(previous)
        fallback["stale"] = True
        fallback["age_days"] = round(age, 2) if age is not None else None
        fallback["error"] = f"{type(exc).__name__}: {exc}"
        return fallback


def backfill(
    *,
    days: int = DEFAULT_DAYS,
    limit: int = DEFAULT_BACKFILL_LIMIT,
    dry_run: bool = False,
) -> dict[str, Any]:
    missing, counts = missing_local_rows(days)
    result: dict[str, Any] = {
        "generated_at": now_iso(),
        "window_days": days,
        "dry_run": dry_run,
        "missing_count": len(missing),
        "counts_before": counts,
        "downloaded": [],
        "errors": [],
        "ingest": None,
        "stopped": None,
    }
    if dry_run or not missing:
        result["counts_after"] = counts
        result["missing_after"] = len(missing)
        return result

    import garmin_bridge as gb
    import garmin_data

    paths = gb.Paths(home=HOME)
    downloaded: list[str] = []
    try:
        cn = gb._load_session(gb.REGIONS["cn"], paths)
    except Exception as exc:
        result["errors"].append({"error": f"CN 会话失败: {exc}"})
        result["counts_after"] = counts
        return result

    for index, row in enumerate(missing[:limit]):
        cn_id = str(row.get("cn_activity_id"))
        try:
            gb._download_fit(cn, cn_id, paths)
            downloaded.append(cn_id)
            result["downloaded"].append(cn_id)
        except (gb.AuthError, gb.RateLimitError) as exc:
            result["stopped"] = f"{type(exc).__name__}: {exc}"
            result["errors"].append({"cn_activity_id": cn_id, "error": str(exc)})
            break
        except Exception as exc:
            result["errors"].append({"cn_activity_id": cn_id, "error": str(exc)})
        if index + 1 < min(len(missing), limit) and BACKFILL_DELAY_S > 0:
            time.sleep(BACKFILL_DELAY_S)

    if downloaded:
        try:
            result["ingest"] = garmin_data.ingest_all(cn_ids=set(downloaded))
        except Exception as exc:
            result["errors"].append({"error": f"ingest 失败: {exc}"})

    after_missing, after_counts = missing_local_rows(days)
    result["counts_after"] = after_counts
    result["missing_after"] = len(after_missing)
    return result


def consistency_report(
    *,
    days: int = DEFAULT_DAYS,
    remote_max_age_days: int = DEFAULT_REMOTE_MAX_AGE_DAYS,
) -> dict[str, Any]:
    start, end = _window(days)
    start_ts, end_ts = _epoch_window(start, end)
    local = local_cn_rows()
    manifest = manifest_rows()
    local_window = _filter_window(local, start_ts, end_ts, "start_time_utc")
    manifest_window = _filter_window(manifest, start_ts, end_ts, "start_time_utc")
    local_ids = {str(row.get("source_activity_id")) for row in local if row.get("source_activity_id")}
    missing = [
        row
        for row in manifest_window
        if str(row.get("cn_activity_id")) not in local_ids
    ]
    snapshot = read_remote_snapshot()
    age = _snapshot_age_days(snapshot)
    same_window = (snapshot.get("window") or {}).get("days") == days
    stale = not snapshot or age is None or age > remote_max_age_days or not same_window
    remote_count = snapshot.get("cn_remote_count") if same_window else None
    remote_count = int(remote_count) if isinstance(remote_count, (int, float)) else None
    local_count = len(local_window)
    manifest_count = len(manifest_window)
    remote_behind_manifest = (
        remote_count is not None and manifest_count > remote_count
    )
    if remote_behind_manifest:
        stale = True
    delta_remote_local = remote_count - local_count if remote_count is not None else None
    delta_remote_manifest = remote_count - manifest_count if remote_count is not None else None
    state = _read_json(STATE_PATH)
    report = {
        "generated_at": now_iso(),
        "window": {
            "from": start.isoformat(),
            "to": end.isoformat(),
            "days": days,
        },
        "local": {
            "count": local_count,
            "total": len(local),
            "db": str(DATA_DB),
        },
        "cn_manifest": {
            "count": manifest_count,
            "total": len(manifest),
            "db": str(SYNC_DB),
        },
        "cn_remote": {
            "count": remote_count,
            "checked_at": snapshot.get("generated_at"),
            "age_days": round(age, 2) if age is not None else None,
            "stale": stale,
            "behind_manifest": remote_behind_manifest,
            "source": snapshot.get("source"),
            "error": snapshot.get("error"),
        },
        "gap": {
            "remote_minus_local": delta_remote_local,
            "local_minus_remote": -delta_remote_local if delta_remote_local is not None else None,
            "remote_minus_manifest": delta_remote_manifest,
            "manifest_minus_local": len(missing),
            "missing_local_count": len(missing),
            "missing_local_ids": [
                str(row.get("cn_activity_id")) for row in missing[:20]
            ],
        },
        "last_auto": state.get("last_auto"),
        "notes": [
            "local 为 garmin.db 实际可分析条数；cn_manifest 为 sync.sqlite3 记录的 CN 活动清单。",
            "remote 为 CN 远端活动列表计数，默认 7 天刷新一次，stale=true 时仅供展示。",
            "若 cn_remote.count < cn_manifest.count，快照视为落后，App 不应把差值当成缺失。",
            "missing_local_count>0 时，下一次 sync 后会自动补拉缺失 FIT（限流 20 条/次）。",
        ],
    }
    return report


def consistency_summary(days: int = DEFAULT_DAYS) -> dict[str, Any]:
    report = consistency_report(days=days)
    return {
        "window": report["window"],
        "local_count": report["local"]["count"],
        "cn_manifest_count": report["cn_manifest"]["count"],
        "cn_remote_count": report["cn_remote"]["count"],
        "remote_stale": report["cn_remote"]["stale"],
        "remote_checked_at": report["cn_remote"]["checked_at"],
        "gap": {
            key: report["gap"][key]
            for key in (
                "remote_minus_local",
                "remote_minus_manifest",
                "manifest_minus_local",
                "missing_local_count",
            )
        },
    }


def auto(
    *,
    days: int = DEFAULT_DAYS,
    limit: int = DEFAULT_BACKFILL_LIMIT,
    remote_max_age_days: int = DEFAULT_REMOTE_MAX_AGE_DAYS,
    dry_run: bool = False,
) -> dict[str, Any]:
    if dry_run:
        remote = read_remote_snapshot()
        age = _snapshot_age_days(remote)
        remote = {
            **remote,
            "stale": not remote or age is None or age > remote_max_age_days,
            "age_days": round(age, 2) if age is not None else None,
        }
    else:
        remote = ensure_remote_snapshot(days, remote_max_age_days, force=False)
    backfill_result = backfill(days=days, limit=limit, dry_run=dry_run)
    report = consistency_report(days=days, remote_max_age_days=remote_max_age_days)
    state = {
        "generated_at": now_iso(),
        "dry_run": dry_run,
        "remote": remote,
        "backfill": backfill_result,
        "report": report,
        "last_auto": {
            "at": now_iso(),
            "dry_run": dry_run,
            "missing_before": backfill_result.get("missing_count"),
            "missing_after": backfill_result.get("missing_after"),
            "downloaded": len(backfill_result.get("downloaded") or []),
            "errors": len(backfill_result.get("errors") or []),
        },
    }
    if not dry_run:
        _write_json(STATE_PATH, state)
    return state


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="garmin-bridge CN 本地/远端一致性")
    sub = parser.add_subparsers(dest="command", required=True)

    status = sub.add_parser("status", help="查看本地/清单/远端计数与缺口（不联网）")
    status.add_argument("--days", type=int, default=DEFAULT_DAYS)
    status.add_argument("--remote-max-age-days", type=int, default=DEFAULT_REMOTE_MAX_AGE_DAYS)

    check = sub.add_parser("check-remote", help="强制刷新 CN 远端计数快照")
    check.add_argument("--days", type=int, default=DEFAULT_DAYS)

    fill = sub.add_parser("backfill", help="下载缺失 CN FIT 并 ingest（不上传）")
    fill.add_argument("--days", type=int, default=DEFAULT_DAYS)
    fill.add_argument("--limit", type=int, default=DEFAULT_BACKFILL_LIMIT)
    fill.add_argument("--dry-run", action="store_true")

    run = sub.add_parser("auto", help="刷新快照（按需）+ 自动补拉 + 写一致性状态")
    run.add_argument("--days", type=int, default=DEFAULT_DAYS)
    run.add_argument("--limit", type=int, default=DEFAULT_BACKFILL_LIMIT)
    run.add_argument("--remote-max-age-days", type=int, default=DEFAULT_REMOTE_MAX_AGE_DAYS)
    run.add_argument("--dry-run", action="store_true")

    args = parser.parse_args(argv)
    try:
        if args.command == "status":
            payload = consistency_report(
                days=args.days, remote_max_age_days=args.remote_max_age_days
            )
        elif args.command == "check-remote":
            payload = {
                "snapshot": fetch_remote_snapshot(args.days),
                "report": consistency_report(days=args.days),
            }
        elif args.command == "backfill":
            payload = backfill(
                days=args.days, limit=args.limit, dry_run=args.dry_run
            )
        else:
            payload = auto(
                days=args.days,
                limit=args.limit,
                remote_max_age_days=args.remote_max_age_days,
                dry_run=args.dry_run,
            )
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        print(f"错误: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
