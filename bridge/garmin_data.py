#!/usr/bin/env python3
"""统一数据层：把 CN FIT + sync SQLite 落到 activities/laps/records/daily_metrics。

只做本地数据整理，不联网、不上传。API 服务读取同一个 garmin.db。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any

import fitdecode

UTC = dt.timezone.utc
STRENGTH_TYPE_KEYS = ("strength_training", "training")
DEFAULT_HOME = Path(os.environ.get("GARMIN_BRIDGE_HOME", "~/.garmin-bridge")).expanduser()
DEFAULT_SYNC_DB = DEFAULT_HOME / "sync.sqlite3"
DEFAULT_DATA_DB = DEFAULT_HOME / "garmin.db"
DEFAULT_ARTIFACTS = DEFAULT_HOME / "artifacts"

SCHEMA = """
CREATE TABLE IF NOT EXISTS activities (
    activity_id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    source_activity_id TEXT NOT NULL,
    intl_activity_id TEXT,
    name TEXT,
    activity_type TEXT,
    start_time_utc INTEGER,
    start_time_local TEXT,
    distance_m REAL,
    duration_s REAL,
    elapsed_s REAL,
    moving_s REAL,
    avg_hr REAL,
    max_hr REAL,
    calories REAL,
    elevation_gain_m REAL,
    elevation_loss_m REAL,
    avg_speed_mps REAL,
    max_speed_mps REAL,
    device_name TEXT,
    fit_path TEXT,
    fit_mtime_ns INTEGER,
    fit_size INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(source, source_activity_id)
);
CREATE INDEX IF NOT EXISTS idx_activities_start
    ON activities(start_time_utc);
CREATE INDEX IF NOT EXISTS idx_activities_type
    ON activities(activity_type);

CREATE TABLE IF NOT EXISTS laps (
    lap_id INTEGER PRIMARY KEY AUTOINCREMENT,
    activity_id INTEGER NOT NULL REFERENCES activities(activity_id) ON DELETE CASCADE,
    lap_index INTEGER NOT NULL,
    start_time_utc INTEGER,
    distance_m REAL,
    duration_s REAL,
    elapsed_s REAL,
    avg_hr REAL,
    max_hr REAL,
    avg_speed_mps REAL,
    ascent_m REAL,
    descent_m REAL,
    UNIQUE(activity_id, lap_index)
);
CREATE INDEX IF NOT EXISTS idx_laps_activity ON laps(activity_id, lap_index);

CREATE TABLE IF NOT EXISTS records (
    record_id INTEGER PRIMARY KEY AUTOINCREMENT,
    activity_id INTEGER NOT NULL REFERENCES activities(activity_id) ON DELETE CASCADE,
    record_index INTEGER NOT NULL,
    timestamp_utc INTEGER,
    lat REAL,
    lon REAL,
    altitude_m REAL,
    distance_m REAL,
    heart_rate REAL,
    cadence REAL,
    speed_mps REAL,
    power_w REAL,
    temperature_c REAL,
    UNIQUE(activity_id, record_index)
);
CREATE INDEX IF NOT EXISTS idx_records_activity
    ON records(activity_id, record_index);

CREATE TABLE IF NOT EXISTS daily_metrics (
    date TEXT NOT NULL,
    metric TEXT NOT NULL,
    value REAL,
    unit TEXT,
    source TEXT NOT NULL,
    raw_json TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (date, metric, source)
);
CREATE INDEX IF NOT EXISTS idx_daily_metrics_date
    ON daily_metrics(date, metric);
"""


def now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def open_db(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    conn = sqlite3.connect(str(path), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    conn.commit()
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return conn


def _epoch(value: Any) -> int | None:
    if isinstance(value, dt.datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return int(value.timestamp())
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return int(value)
    return None


def _degrees(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value) * (180.0 / (2**31))
    except (TypeError, ValueError):
        return None


def _num(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _frame_values(frame: fitdecode.FitDataMessage) -> dict[str, Any]:
    return {field.name: field.value for field in frame.fields if field.value is not None}


def parse_fit(path: Path) -> dict[str, Any]:
    session: dict[str, Any] = {}
    laps: list[dict[str, Any]] = []
    records: list[dict[str, Any]] = []
    with fitdecode.FitReader(str(path)) as fit:
        for frame in fit:
            if frame.frame_type != fitdecode.FIT_FRAME_DATA:
                continue
            if frame.name == "session":
                if not session:
                    session = _frame_values(frame)
            elif frame.name == "lap":
                values = _frame_values(frame)
                laps.append(
                    {
                        "lap_index": len(laps),
                        "start_time_utc": _epoch(values.get("start_time")),
                        "distance_m": _num(values.get("total_distance")),
                        "duration_s": _num(values.get("total_timer_time")),
                        "elapsed_s": _num(values.get("total_elapsed_time")),
                        "avg_hr": _num(values.get("avg_heart_rate")),
                        "max_hr": _num(values.get("max_heart_rate")),
                        "avg_speed_mps": _num(
                            values.get("enhanced_avg_speed", values.get("avg_speed"))
                        ),
                        "ascent_m": _num(values.get("total_ascent")),
                        "descent_m": _num(values.get("total_descent")),
                    }
                )
            elif frame.name == "record":
                values = _frame_values(frame)
                timestamp = _epoch(values.get("timestamp"))
                if timestamp is None:
                    continue
                records.append(
                    {
                        "record_index": len(records),
                        "timestamp_utc": timestamp,
                        "lat": _degrees(values.get("position_lat")),
                        "lon": _degrees(values.get("position_long")),
                        "altitude_m": _num(
                            values.get("enhanced_altitude", values.get("altitude"))
                        ),
                        "distance_m": _num(values.get("distance")),
                        "heart_rate": _num(values.get("heart_rate")),
                        "cadence": _num(values.get("cadence")),
                        "speed_mps": _num(
                            values.get("enhanced_speed", values.get("speed"))
                        ),
                        "power_w": _num(values.get("power")),
                        "temperature_c": _num(values.get("temperature")),
                    }
                )
    return {"session": session, "laps": laps, "records": records}


def _sync_meta(sync_conn: sqlite3.Connection, cn_id: str) -> dict[str, Any]:
    row = sync_conn.execute(
        "SELECT * FROM activity_sync WHERE cn_activity_id = ?", (cn_id,)
    ).fetchone()
    return dict(row) if row else {}


def upsert_activity(
    conn: sqlite3.Connection,
    *,
    cn_id: str,
    intl_id: str | None,
    sync_meta: dict[str, Any],
    fit_path: Path,
    parsed: dict[str, Any],
    fit_mtime_ns: int,
    fit_size: int,
) -> int:
    session = parsed.get("session") or {}
    start = _epoch(session.get("start_time"))
    start = sync_meta.get("start_time_utc") or start
    sport = session.get("sport")
    activity_type = sync_meta.get("activity_type") or (
        str(sport) if sport else None
    )
    start_local = sync_meta.get("start_time_local")
    if not start_local and start:
        start_local = dt.datetime.fromtimestamp(start).astimezone().isoformat(
            timespec="seconds"
        )
    now = now_iso()
    values = {
        "intl_activity_id": intl_id,
        "name": sync_meta.get("activity_name"),
        "activity_type": activity_type,
        "start_time_utc": start,
        "start_time_local": start_local,
        "distance_m": sync_meta.get("distance_m")
        if sync_meta.get("distance_m") is not None
        else _num(session.get("total_distance")),
        "duration_s": sync_meta.get("duration_s")
        if sync_meta.get("duration_s") is not None
        else _num(session.get("total_timer_time")),
        "elapsed_s": _num(session.get("total_elapsed_time")),
        "moving_s": _num(session.get("total_moving_time")),
        "avg_hr": sync_meta.get("avg_hr")
        if sync_meta.get("avg_hr") is not None
        else _num(session.get("avg_heart_rate")),
        "max_hr": _num(session.get("max_heart_rate")),
        "calories": _num(session.get("total_calories")),
        "elevation_gain_m": _num(session.get("total_ascent")),
        "elevation_loss_m": _num(session.get("total_descent")),
        "avg_speed_mps": _num(
            session.get("enhanced_avg_speed", session.get("avg_speed"))
        ),
        "max_speed_mps": _num(
            session.get("enhanced_max_speed", session.get("max_speed"))
        ),
        "device_name": None,
        "fit_path": str(fit_path),
        "fit_mtime_ns": fit_mtime_ns,
        "fit_size": fit_size,
    }
    row = conn.execute(
        """
        SELECT activity_id FROM activities
        WHERE source = 'garmin_cn' AND source_activity_id = ?
        """,
        (cn_id,),
    ).fetchone()
    if row:
        activity_id = int(row["activity_id"])
        conn.execute(
            """
            UPDATE activities SET
                intl_activity_id = ?, name = ?, activity_type = ?,
                start_time_utc = ?, start_time_local = ?, distance_m = ?,
                duration_s = ?, elapsed_s = ?, moving_s = ?, avg_hr = ?,
                max_hr = ?, calories = ?, elevation_gain_m = ?,
                elevation_loss_m = ?, avg_speed_mps = ?, max_speed_mps = ?,
                device_name = ?, fit_path = ?, fit_mtime_ns = ?, fit_size = ?,
                updated_at = ?
            WHERE activity_id = ?
            """,
            (
                values["intl_activity_id"],
                values["name"],
                values["activity_type"],
                values["start_time_utc"],
                values["start_time_local"],
                values["distance_m"],
                values["duration_s"],
                values["elapsed_s"],
                values["moving_s"],
                values["avg_hr"],
                values["max_hr"],
                values["calories"],
                values["elevation_gain_m"],
                values["elevation_loss_m"],
                values["avg_speed_mps"],
                values["max_speed_mps"],
                values["device_name"],
                values["fit_path"],
                values["fit_mtime_ns"],
                values["fit_size"],
                now,
                activity_id,
            ),
        )
    else:
        cursor = conn.execute(
            """
            INSERT INTO activities (
                source, source_activity_id, intl_activity_id, name,
                activity_type, start_time_utc, start_time_local, distance_m,
                duration_s, elapsed_s, moving_s, avg_hr, max_hr, calories,
                elevation_gain_m, elevation_loss_m, avg_speed_mps,
                max_speed_mps, device_name, fit_path, fit_mtime_ns, fit_size,
                created_at, updated_at
            ) VALUES (
                'garmin_cn', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?, ?, ?
            )
            """,
            (
                cn_id,
                values["intl_activity_id"],
                values["name"],
                values["activity_type"],
                values["start_time_utc"],
                values["start_time_local"],
                values["distance_m"],
                values["duration_s"],
                values["elapsed_s"],
                values["moving_s"],
                values["avg_hr"],
                values["max_hr"],
                values["calories"],
                values["elevation_gain_m"],
                values["elevation_loss_m"],
                values["avg_speed_mps"],
                values["max_speed_mps"],
                values["device_name"],
                values["fit_path"],
                values["fit_mtime_ns"],
                values["fit_size"],
                now,
                now,
            ),
        )
        activity_id = int(cursor.lastrowid)
    return activity_id


def replace_laps(conn: sqlite3.Connection, activity_id: int, laps: list[dict]) -> None:
    conn.execute("DELETE FROM laps WHERE activity_id = ?", (activity_id,))
    conn.executemany(
        """
        INSERT INTO laps (
            activity_id, lap_index, start_time_utc, distance_m, duration_s,
            elapsed_s, avg_hr, max_hr, avg_speed_mps, ascent_m, descent_m
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                activity_id,
                lap["lap_index"],
                lap["start_time_utc"],
                lap["distance_m"],
                lap["duration_s"],
                lap["elapsed_s"],
                lap["avg_hr"],
                lap["max_hr"],
                lap["avg_speed_mps"],
                lap["ascent_m"],
                lap["descent_m"],
            )
            for lap in laps
        ],
    )


def replace_records(
    conn: sqlite3.Connection, activity_id: int, records: list[dict]
) -> None:
    conn.execute("DELETE FROM records WHERE activity_id = ?", (activity_id,))
    conn.executemany(
        """
        INSERT INTO records (
            activity_id, record_index, timestamp_utc, lat, lon, altitude_m,
            distance_m, heart_rate, cadence, speed_mps, power_w, temperature_c
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                activity_id,
                record["record_index"],
                record["timestamp_utc"],
                record["lat"],
                record["lon"],
                record["altitude_m"],
                record["distance_m"],
                record["heart_rate"],
                record["cadence"],
                record["speed_mps"],
                record["power_w"],
                record["temperature_c"],
            )
            for record in records
        ],
    )


def ingest_all(
    *,
    artifacts_dir: Path = DEFAULT_ARTIFACTS,
    sync_db: Path = DEFAULT_SYNC_DB,
    data_db: Path = DEFAULT_DATA_DB,
    cn_ids: set[str] | None = None,
) -> dict[str, Any]:
    if not sync_db.exists():
        raise FileNotFoundError(f"sync 数据库不存在: {sync_db}")
    sync_conn = sqlite3.connect(str(sync_db))
    sync_conn.row_factory = sqlite3.Row
    conn = open_db(data_db)
    files = sorted(artifacts_dir.glob("cn-*.fit"))
    if cn_ids is not None:
        files = [
            path
            for path in files
            if (match := re.match(r"cn-(.+)\.fit$", path.name))
            and match.group(1) in cn_ids
        ]
    parsed_count = 0
    skipped_count = 0
    errors: list[dict[str, str]] = []
    records_total = 0
    laps_total = 0
    try:
        for fit_path in files:
            match = re.match(r"cn-(.+)\.fit$", fit_path.name)
            if not match:
                continue
            cn_id = match.group(1)
            meta = _sync_meta(sync_conn, cn_id)
            stat = fit_path.stat()
            existing = conn.execute(
                """
                SELECT activity_id, fit_mtime_ns, fit_size, activity_type,
                       start_time_local
                FROM activities
                WHERE source = 'garmin_cn' AND source_activity_id = ?
                """,
                (cn_id,),
            ).fetchone()
            if (
                existing
                and existing["fit_mtime_ns"] == stat.st_mtime_ns
                and existing["fit_size"] == stat.st_size
                and existing["activity_type"] is not None
                and existing["start_time_local"] is not None
            ):
                # 文件未变：只在有同步元数据时刷新元数据，不重复解析 records/laps
                if meta:
                    upsert_activity(
                        conn,
                        cn_id=cn_id,
                        intl_id=meta.get("intl_activity_id"),
                        sync_meta=meta,
                        fit_path=fit_path,
                        parsed={},
                        fit_mtime_ns=stat.st_mtime_ns,
                        fit_size=stat.st_size,
                    )
                skipped_count += 1
                continue
            try:
                parsed = parse_fit(fit_path)
            except Exception as exc:
                errors.append({"file": fit_path.name, "error": str(exc)})
                continue
            activity_id = upsert_activity(
                conn,
                cn_id=cn_id,
                intl_id=meta.get("intl_activity_id"),
                sync_meta=meta,
                fit_path=fit_path,
                parsed=parsed,
                fit_mtime_ns=stat.st_mtime_ns,
                fit_size=stat.st_size,
            )
            replace_laps(conn, activity_id, parsed["laps"])
            replace_records(conn, activity_id, parsed["records"])
            records_total += len(parsed["records"])
            laps_total += len(parsed["laps"])
            parsed_count += 1
        conn.commit()
        counts = data_counts(conn)
    finally:
        conn.close()
        sync_conn.close()
    return {
        "files": len(files),
        "parsed": parsed_count,
        "unchanged": skipped_count,
        "records_ingested": records_total,
        "laps_ingested": laps_total,
        "errors": errors,
        "counts": counts,
    }


def data_counts(conn: sqlite3.Connection) -> dict[str, int]:
    return {
        "activities": conn.execute("SELECT COUNT(*) FROM activities").fetchone()[0],
        "laps": conn.execute("SELECT COUNT(*) FROM laps").fetchone()[0],
        "records": conn.execute("SELECT COUNT(*) FROM records").fetchone()[0],
        "daily_metrics": conn.execute(
            "SELECT COUNT(*) FROM daily_metrics"
        ).fetchone()[0],
    }


def _date_epoch_range(from_date: str | None, to_date: str | None) -> tuple[int | None, int | None]:
    start = (
        int(dt.datetime.fromisoformat(from_date).replace(tzinfo=UTC).timestamp())
        if from_date
        else None
    )
    end = (
        int(
            (
                dt.datetime.fromisoformat(to_date).replace(tzinfo=UTC)
                + dt.timedelta(days=1)
            ).timestamp()
        )
        if to_date
        else None
    )
    return start, end


def list_activities(
    conn: sqlite3.Connection,
    *,
    from_date: str | None = None,
    to_date: str | None = None,
    activity_type: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    where = ["1=1"]
    params: list[Any] = []
    start, end = _date_epoch_range(from_date, to_date)
    if start is not None:
        where.append("start_time_utc >= ?")
        params.append(start)
    if end is not None:
        where.append("start_time_utc < ?")
        params.append(end)
    if activity_type in ("strength", *STRENGTH_TYPE_KEYS):
        where.append("activity_type IN (?, ?)")
        params.extend(STRENGTH_TYPE_KEYS)
    elif activity_type:
        where.append("activity_type = ?")
        params.append(activity_type)
    clause = " AND ".join(where)
    total = conn.execute(
        f"SELECT COUNT(*) FROM activities WHERE {clause}", params
    ).fetchone()[0]
    rows = conn.execute(
        f"""
        SELECT * FROM activities WHERE {clause}
        ORDER BY start_time_utc DESC
        LIMIT ? OFFSET ?
        """,
        [*params, limit, offset],
    ).fetchall()
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "activities": [dict(row) for row in rows],
    }


def get_activity(
    conn: sqlite3.Connection, identifier: str
) -> dict[str, Any] | None:
    row = conn.execute(
        """
        SELECT * FROM activities
        WHERE source_activity_id = ? OR CAST(activity_id AS TEXT) = ?
        """,
        (identifier, identifier),
    ).fetchone()
    if not row:
        return None
    activity = dict(row)
    laps = conn.execute(
        "SELECT * FROM laps WHERE activity_id = ? ORDER BY lap_index",
        (row["activity_id"],),
    ).fetchall()
    activity["laps"] = [dict(lap) for lap in laps]
    activity["record_count"] = conn.execute(
        "SELECT COUNT(*) FROM records WHERE activity_id = ?",
        (row["activity_id"],),
    ).fetchone()[0]
    return activity


def get_records(
    conn: sqlite3.Connection,
    identifier: str,
    *,
    limit: int = 1000,
    offset: int = 0,
) -> dict[str, Any] | None:
    row = conn.execute(
        """
        SELECT activity_id, source_activity_id FROM activities
        WHERE source_activity_id = ? OR CAST(activity_id AS TEXT) = ?
        """,
        (identifier, identifier),
    ).fetchone()
    if not row:
        return None
    total = conn.execute(
        "SELECT COUNT(*) FROM records WHERE activity_id = ?", (row["activity_id"],)
    ).fetchone()[0]
    records = conn.execute(
        """
        SELECT record_index, timestamp_utc, lat, lon, altitude_m, distance_m,
               heart_rate, cadence, speed_mps, power_w, temperature_c
        FROM records WHERE activity_id = ?
        ORDER BY record_index LIMIT ? OFFSET ?
        """,
        (row["activity_id"], limit, offset),
    ).fetchall()
    return {
        "activity_id": row["source_activity_id"],
        "total": total,
        "limit": limit,
        "offset": offset,
        "records": [dict(record) for record in records],
    }


def stats_summary(
    conn: sqlite3.Connection,
    *,
    from_date: str | None = None,
    to_date: str | None = None,
    activity_type: str | None = None,
) -> dict[str, Any]:
    where = ["1=1"]
    params: list[Any] = []
    start, end = _date_epoch_range(from_date, to_date)
    if start is not None:
        where.append("start_time_utc >= ?")
        params.append(start)
    if end is not None:
        where.append("start_time_utc < ?")
        params.append(end)
    strength_types = STRENGTH_TYPE_KEYS
    if activity_type in ("strength", *strength_types):
        where.append(
            "activity_type IN (?, ?)"
        )
        params.extend(strength_types)
    elif activity_type:
        where.append("activity_type = ?")
        params.append(activity_type)
    clause = " AND ".join(where)
    row = conn.execute(
        f"""
        SELECT COUNT(*) AS count,
               COALESCE(SUM(distance_m), 0) AS distance_m,
               COALESCE(SUM(duration_s), 0) AS duration_s,
               COALESCE(AVG(avg_hr), 0) AS average_hr,
               COALESCE(MAX(max_hr), 0) AS max_hr,
               COALESCE(SUM(calories), 0) AS calories,
               COALESCE(SUM(
                   CASE WHEN calories IS NOT NULL AND calories > 0 THEN 1 ELSE 0 END
               ), 0) AS calories_count,
               COALESCE(SUM(elevation_gain_m), 0) AS elevation_gain_m,
               MIN(start_time_utc) AS first_start,
               MAX(start_time_utc) AS last_start
        FROM activities WHERE {clause}
        """,
        params,
    ).fetchone()
    result = dict(row)
    result["from"] = from_date
    result["to"] = to_date
    result["type"] = activity_type
    result["distance_km"] = (result.get("distance_m") or 0) / 1000.0
    result["calories_missing"] = max(
        0, int(result["count"]) - int(result.get("calories_count") or 0)
    )

    strength_where = ["activity_type IN (?, ?)"]
    strength_params: list[Any] = list(strength_types)
    if start is not None:
        strength_where.append("start_time_utc >= ?")
        strength_params.append(start)
    if end is not None:
        strength_where.append("start_time_utc < ?")
        strength_params.append(end)
    strength_row = conn.execute(
        f"""
        SELECT COUNT(*) AS count,
               COALESCE(SUM(duration_s), 0) AS duration_s,
               COALESCE(SUM(calories), 0) AS calories,
               COALESCE(SUM(
                   CASE WHEN calories IS NOT NULL AND calories > 0 THEN 1 ELSE 0 END
               ), 0) AS calories_count
        FROM activities WHERE {' AND '.join(strength_where)}
        """,
        strength_params,
    ).fetchone()
    strength = dict(strength_row)
    strength["calories_missing"] = max(
        0, int(strength["count"]) - int(strength.get("calories_count") or 0)
    )
    result["strength"] = strength
    return result


def list_daily_metrics(
    conn: sqlite3.Connection,
    *,
    from_date: str | None = None,
    to_date: str | None = None,
    metric: str | None = None,
    limit: int = 1000,
) -> dict[str, Any]:
    where = ["1=1"]
    params: list[Any] = []
    if from_date:
        where.append("date >= ?")
        params.append(from_date)
    if to_date:
        where.append("date <= ?")
        params.append(to_date)
    if metric:
        where.append("metric = ?")
        params.append(metric)
    clause = " AND ".join(where)
    total = conn.execute(
        f"SELECT COUNT(*) FROM daily_metrics WHERE {clause}", params
    ).fetchone()[0]
    rows = conn.execute(
        f"""
        SELECT date, metric, value, unit, source
        FROM daily_metrics WHERE {clause}
        ORDER BY date DESC, metric LIMIT ?
        """,
        [*params, limit],
    ).fetchall()
    return {
        "total": total,
        "limit": limit,
        "metrics": [dict(row) for row in rows],
    }


def upsert_daily_metric(
    conn: sqlite3.Connection,
    *,
    date: str,
    metric: str,
    value: float | None,
    unit: str | None = None,
    source: str = "garmin_intl",
    raw: Any = None,
) -> None:
    conn.execute(
        """
        INSERT INTO daily_metrics (date, metric, value, unit, source, raw_json, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(date, metric, source) DO UPDATE SET
            value = excluded.value,
            unit = excluded.unit,
            raw_json = excluded.raw_json,
            updated_at = excluded.updated_at
        """,
        (
            date,
            metric,
            value,
            unit,
            source,
            json.dumps(raw, ensure_ascii=False) if raw is not None else None,
            now_iso(),
        ),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="garmin-bridge 统一数据层")
    sub = parser.add_subparsers(dest="command", required=True)
    ingest = sub.add_parser("ingest", help="从 CN FIT + sync DB 灌入数据")
    ingest.add_argument("--artifacts", default=str(DEFAULT_ARTIFACTS))
    ingest.add_argument("--sync-db", default=str(DEFAULT_SYNC_DB))
    ingest.add_argument("--data-db", default=str(DEFAULT_DATA_DB))
    ingest.add_argument(
        "--cn-id",
        action="append",
        dest="cn_ids",
        help="只 ingest 指定国区活动 ID，可重复",
    )
    stats = sub.add_parser("stats", help="查看数据层计数")
    stats.add_argument("--data-db", default=str(DEFAULT_DATA_DB))
    args = parser.parse_args(argv)
    if args.command == "ingest":
        result = ingest_all(
            artifacts_dir=Path(args.artifacts).expanduser(),
            sync_db=Path(args.sync_db).expanduser(),
            data_db=Path(args.data_db).expanduser(),
            cn_ids=set(args.cn_ids) if args.cn_ids else None,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if not result["errors"] else 1
    if args.command == "stats":
        conn = open_db(Path(args.data_db).expanduser())
        try:
            print(json.dumps(data_counts(conn), ensure_ascii=False, indent=2))
        finally:
            conn.close()
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
