#!/usr/bin/env python3
"""garmin-bridge M3 REST API（标准库实现，Bearer 鉴权，OpenAPI 契约）。"""

from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import json
import logging
import os
import re
import secrets
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

import garmin_bridge
import garmin_data
import garmin_reconcile
import garmin_schedule

UTC = dt.timezone.utc
HOME = Path(os.environ.get("GARMIN_BRIDGE_HOME", "~/.garmin-bridge")).expanduser()
DATA_DB = HOME / "garmin.db"
SYNC_DB = HOME / "sync.sqlite3"
TOKEN_FILE = HOME / "api-token"
LOG_DIR = HOME / "logs"
API_DIR = Path(__file__).resolve().parent
OPENAPI_FILE = API_DIR / "openapi.json"
LOG_PATH = LOG_DIR / "api.log"
INTL_INDEX_PATH = HOME / "intl-activity-index.json"
INTL_INDEX_INVALIDATE_PATH = HOME / "intl-index-invalidate.json"
INTL_INDEX_TTL = 600
INTL_ERROR_RETRY = 300
RECENT_UPLOAD_WINDOW_S = 1800
ACTIVITY_REFRESH_STATE = HOME / "activity-refresh-state.json"
ACTIVITY_REFRESH_COOLDOWN = 60
METRICS_REFRESH_STATE = HOME / "metrics-refresh-state.json"
METRICS_REFRESH_COOLDOWN = 60
_intl_index_lock = threading.Lock()
_activity_refresh_lock = threading.Lock()
_metrics_refresh_lock = threading.Lock()
RUNTIME_DIR = Path(
    os.environ.get(
        "GARMIN_BRIDGE_RUNTIME",
        "~/Library/Application Support/garmin-region-bridge-runtime",
    )
).expanduser()


def now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def ensure_private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)


def ensure_token(path: Path) -> str:
    ensure_private_dir(path.parent)
    if path.exists():
        if path.is_symlink():
            raise RuntimeError(f"token 文件是符号链接，拒绝使用: {path}")
        os.chmod(path, 0o600)
        token = path.read_text(encoding="utf-8").strip()
        if token:
            return token
    token = secrets.token_urlsafe(32)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(token + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(path)
    return token


def build_logger() -> logging.Logger:
    ensure_private_dir(LOG_DIR)
    logger = logging.getLogger("garmin-bridge-api")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        handler = RotatingFileHandler(
            LOG_PATH, maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8"
        )
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(message)s")
        )
        logger.addHandler(handler)
    for log_file in [LOG_PATH, *[LOG_PATH.with_name(f"{LOG_PATH.name}.{i}") for i in range(1, 6)]]:
        if log_file.exists():
            try:
                os.chmod(log_file, 0o600)
            except OSError:
                pass
    return logger


def read_json(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def write_json_private(path: Path, payload: dict[str, Any]) -> None:
    ensure_private_dir(path.parent)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def _intl_index_invalidated(cache: dict[str, Any]) -> bool:
    """上传成功后 sync 会写标记；标记晚于缓存即视为过期。"""
    marker = read_json(INTL_INDEX_INVALIDATE_PATH)
    at = marker.get("at")
    if not isinstance(at, (int, float)):
        return False
    fetched = cache.get("fetched_at")
    if not isinstance(fetched, (int, float)) or not fetched:
        return True
    return float(at) > float(fetched)


def _intl_index_fresh(
    cache: dict[str, Any], now: float, require_items: bool = False
) -> bool:
    fetched = cache.get("fetched_at")
    if not isinstance(fetched, (int, float)) or not fetched:
        return False
    if not isinstance(cache.get("times"), list):
        return False
    if require_items and not cache.get("items"):
        return False
    if _intl_index_invalidated(cache):
        return False
    return now - float(fetched) < INTL_INDEX_TTL


def _sync_lock_busy() -> bool:
    lock_path = HOME / "sync.lock"
    if not lock_path.exists():
        return False
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
        return False
    finally:
        os.close(fd)


def refresh_intl_index(
    force: bool = False, require_items: bool = False
) -> dict[str, Any]:
    """读取国际区最近一年活动索引；默认 10 分钟缓存，避免频繁调用 Garmin。"""
    now = time.time()
    cache = read_json(INTL_INDEX_PATH)
    if not force and _intl_index_fresh(cache, now, require_items):
        return cache
    retry_after = cache.get("retry_after_epoch")
    if (
        not force
        and isinstance(retry_after, (int, float))
        and float(retry_after) > now
    ):
        return cache
    if _sync_lock_busy():
        return cache
    if not _intl_index_lock.acquire(blocking=False):
        return cache
    try:
        now = time.time()
        cache = read_json(INTL_INDEX_PATH)
        if not force and _intl_index_fresh(cache, now, require_items):
            return cache
        paths = garmin_bridge.Paths(HOME)
        try:
            client = garmin_bridge._load_session(
                garmin_bridge.REGIONS["intl"], paths
            )
            tz = garmin_bridge._account_tz(client)
            today = dt.datetime.now().astimezone().date()
            start = today - dt.timedelta(days=364)
            activities = garmin_bridge._activities_between(client, start, today)
            items: list[dict[str, Any]] = []
            for activity in activities:
                epoch = garmin_bridge._activity_epoch(activity, tz)
                if epoch is not None:
                    items.append(
                        {
                            "t": int(epoch),
                            "type": garmin_bridge._type_key(activity),
                        }
                    )
            times = [item["t"] for item in items]
            payload = {
                "fetched_at": now,
                "fetched_at_iso": now_iso(),
                "from": start.isoformat(),
                "to": today.isoformat(),
                "times": times,
                "items": items,
                "error": None,
                "retry_after_epoch": 0,
            }
        except Exception as exc:
            message = f"{type(exc).__name__}: {str(exc)[:180]}"
            logging.getLogger("garmin-bridge-api").warning(
                "国际区活动计数刷新失败: %s", message
            )
            payload = {
                **cache,
                "times": cache.get("times") or [],
                "items": cache.get("items") or [],
                "error": message,
                "retry_after_epoch": now + INTL_ERROR_RETRY,
                "last_attempt_at": now_iso(),
            }
            payload.setdefault("fetched_at", 0)
            payload.setdefault("fetched_at_iso", None)
        write_json_private(INTL_INDEX_PATH, payload)
        return payload
    finally:
        _intl_index_lock.release()


def intl_count_for_range(
    start_epoch: int, end_epoch: int, type_key: str | None = None
) -> dict[str, Any]:
    cache = refresh_intl_index(require_items=bool(type_key))
    fetched = cache.get("fetched_at")
    items = cache.get("items")
    times = cache.get("times")
    if isinstance(fetched, (int, float)) and fetched and items:
        count = sum(
            1
            for item in items
            if isinstance(item, dict)
            and isinstance(item.get("t"), (int, float))
            and start_epoch <= int(item["t"]) < end_epoch
            and _type_matches(item.get("type"), type_key)
        )
    elif (
        isinstance(fetched, (int, float))
        and fetched
        and isinstance(times, list)
        and not type_key
    ):
        count = sum(
            1
            for value in times
            if isinstance(value, (int, float)) and start_epoch <= int(value) < end_epoch
        )
    else:
        count = None
    cached_at = cache.get("fetched_at_iso")
    stale = (
        not isinstance(fetched, (int, float))
        or not fetched
        or time.time() - float(fetched) > INTL_INDEX_TTL
        or bool(cache.get("error"))
        or _intl_index_invalidated(cache)
    )
    return {
        "intl": count,
        "intl_cached_at": cached_at,
        "intl_stale": stale,
        "intl_error": cache.get("error"),
    }


def _type_matches(activity_type: Any, type_key: str | None) -> bool:
    if not type_key:
        return True
    value = str(activity_type or "")
    if type_key == "strength" or type_key in garmin_data.STRENGTH_TYPE_KEYS:
        return value in garmin_data.STRENGTH_TYPE_KEYS
    return value == type_key


def recent_uploaded_activities(
    start_epoch: int, end_epoch: int, type_key: str | None = None
) -> list[dict[str, Any]]:
    """最近 30 分钟内 status=uploaded 且落在计数窗口内的活动。"""
    if not SYNC_DB.exists():
        return []
    cutoff = time.time() - RECENT_UPLOAD_WINDOW_S
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(f"file:{SYNC_DB}?mode=ro", uri=True, timeout=5)
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT cn_activity_id, intl_activity_id, start_time_utc,
                   activity_type, last_sync_at
            FROM activity_sync
            WHERE status = 'uploaded' AND last_sync_at IS NOT NULL
            """
        ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        if conn is not None:
            conn.close()
    recent: list[dict[str, Any]] = []
    for row in rows:
        start = row["start_time_utc"]
        if start is None or not (start_epoch <= int(start) < end_epoch):
            continue
        if not _type_matches(row["activity_type"], type_key):
            continue
        try:
            synced = dt.datetime.fromisoformat(str(row["last_sync_at"]))
        except ValueError:
            continue
        if synced.tzinfo is None:
            synced = synced.astimezone()
        if synced.timestamp() >= cutoff:
            recent.append(
                {
                    "cn_activity_id": row["cn_activity_id"],
                    "intl_activity_id": row["intl_activity_id"],
                    "start_time_utc": int(start),
                    "activity_type": row["activity_type"],
                    "last_sync_at": row["last_sync_at"],
                }
            )
    return recent


def intl_index_has_epoch(epoch: int, tolerance: int = 180) -> bool:
    cache = read_json(INTL_INDEX_PATH)
    for item in cache.get("items") or []:
        if not isinstance(item, dict):
            continue
        value = item.get("t")
        if isinstance(value, (int, float)) and abs(int(value) - epoch) <= tolerance:
            return True
    for value in cache.get("times") or []:
        if isinstance(value, (int, float)) and abs(int(value) - epoch) <= tolerance:
            return True
    return False


def parse_date_query(value: str | None, fallback: dt.date) -> dt.date:
    if not value:
        return fallback
    try:
        return dt.date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"日期必须是 YYYY-MM-DD: {value}") from exc


def open_data_db() -> sqlite3.Connection:
    conn = garmin_data.open_db(DATA_DB)
    return conn


def _window_days(window_from: Any, window_to: Any) -> int | None:
    try:
        start = dt.date.fromisoformat(str(window_from))
        end = dt.date.fromisoformat(str(window_to))
    except (TypeError, ValueError):
        return None
    return max((end - start).days + 1, 1)


def _report_full(report_path: Any) -> bool | None:
    """旧记录没有 full 列时，从同步报告 JSON 的 window.full 回填。"""
    if not report_path:
        return None
    try:
        payload = json.loads(
            Path(str(report_path)).read_text(encoding="utf-8")
        )
    except (OSError, json.JSONDecodeError):
        return None
    value = (payload.get("window") or {}).get("full")
    return value if isinstance(value, bool) else None


def _sync_run_view(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    item = dict(row)
    legacy_days = item.get("days")
    requested_days = item.get("requested_days")
    if requested_days is None:
        requested_days = legacy_days
    effective_days = _window_days(item.get("window_from"), item.get("window_to"))
    full = item.get("full")
    if full is None:
        full = _report_full(item.get("report_path"))
    elif not isinstance(full, bool):
        full = bool(full)
    return {
        **item,
        "mode": item.get("mode") or "sync",
        "days": effective_days if effective_days is not None else requested_days,
        "requested_days": requested_days,
        "full": full,
        "incremental": bool(item.get("incremental")),
        "dry_run": bool(item.get("dry_run")),
        "phase": item.get("phase"),
        "progress_processed": int(item.get("progress_processed") or 0),
        "progress_total": int(item.get("progress_total") or 0),
        "progress_current": item.get("progress_current"),
        "progress_updated_at": item.get("progress_updated_at"),
    }


def sync_db_summary(include_runs: bool = True) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "db_path": str(SYNC_DB),
        "exists": SYNC_DB.exists(),
        "counts": {},
        "latest_runs": [],
    }
    if not SYNC_DB.exists():
        return summary
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(str(SYNC_DB))
        conn.row_factory = sqlite3.Row
        summary["counts"] = {
            row["status"]: row["cnt"]
            for row in conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM activity_sync GROUP BY status"
            )
        }
        summary["total_activities"] = conn.execute(
            "SELECT COUNT(*) FROM activity_sync"
        ).fetchone()[0]
        if not include_runs:
            return summary
        columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(sync_runs)")
        }
        full_expr = "full" if "full" in columns else "NULL AS full"
        requested_expr = (
            "requested_days"
            if "requested_days" in columns
            else "NULL AS requested_days"
        )
        progress_fields = (
            "phase",
            "progress_processed",
            "progress_total",
            "progress_current",
            "progress_updated_at",
        )
        progress_expr = ",\n                       ".join(
            name if name in columns else f"NULL AS {name}"
            for name in progress_fields
        )
        summary["latest_runs"] = [
            _sync_run_view(row)
            for row in conn.execute(
                f"""
                SELECT run_id, mode, started_at, finished_at, window_from,
                       window_to, days, {requested_expr}, activity_type, max_limit,
                       incremental, dry_run, {full_expr}, {progress_expr}, candidates,
                       uploaded, skipped, failed, unconfirmed, would_upload, retried,
                       stopped_reason, report_path
                FROM sync_runs ORDER BY started_at DESC LIMIT 10
                """
            )
        ]
    except Exception as exc:
        summary["error"] = str(exc)
    finally:
        if conn is not None:
            conn.close()
    return summary


def _epoch_iso(epoch: Any) -> str | None:
    if epoch is None:
        return None
    try:
        return dt.datetime.fromtimestamp(float(epoch), UTC).isoformat(timespec="seconds")
    except Exception:
        return None


def activity_view(row: dict[str, Any]) -> dict[str, Any]:
    payload = dict(row)
    payload["start_time_iso"] = _epoch_iso(payload.get("start_time_utc"))
    return payload


def parse_int(value: str | None, default: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value) if value is not None else default
    except ValueError:
        parsed = default
    return max(minimum, min(maximum, parsed))


def parse_date_payload(value: Any, name: str) -> dt.date | None:
    """严格解析 YYYY-MM-DD；空值返回 None。"""
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError(f"{name} must be YYYY-MM-DD")
    try:
        return dt.date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{name} must be YYYY-MM-DD") from exc


class ApiHandler(BaseHTTPRequestHandler):
    server_version = "garmin-bridge-api/1.1"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        # 不记录 Authorization 或 query 中的敏感信息
        self.server.logger.info("%s - %s", self.client_address[0], fmt % args)

    def _cors_origin(self) -> str | None:
        origin = self.headers.get("Origin")
        if not origin:
            return None
        allowed = getattr(self.server, "cors_origins", set())
        return origin if origin in allowed else None

    def _send_cors_headers(self) -> None:
        origin = self._cors_origin()
        if not origin:
            return
        self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, OPTIONS")
        self.send_header("Vary", "Origin")

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status: int, message: str) -> None:
        self._send_json(status, {"error": message, "status": status})

    def _authorized(self) -> bool:
        header = self.headers.get("Authorization", "")
        if not header.startswith("Bearer "):
            return False
        supplied = header[7:].strip()
        return secrets.compare_digest(supplied, self.server.api_token)

    def _require_auth(self) -> bool:
        if self._authorized():
            return True
        self._send_json(
            401,
            {"error": "unauthorized", "status": 401},
        )
        return False

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self._send_cors_headers()
        self.end_headers()

    def do_GET(self) -> None:
        if not self._require_auth():
            return
        try:
            self._route_get()
        except Exception as exc:
            self.server.logger.exception("GET failed: %s", exc)
            self._error(500, "internal error")

    def do_POST(self) -> None:
        if not self._require_auth():
            return
        try:
            self._route_post()
        except Exception as exc:
            self.server.logger.exception("POST failed: %s", exc)
            self._error(500, "internal error")

    def do_PUT(self) -> None:
        if not self._require_auth():
            return
        try:
            self._route_put()
        except Exception as exc:
            self.server.logger.exception("PUT failed: %s", exc)
            self._error(500, "internal error")

    def _route_get(self) -> None:
        parsed = urlsplit(self.path)
        path = parsed.path.rstrip("/") or "/"
        query = parse_qs(parsed.query)

        if path == "/health":
            conn = open_data_db()
            try:
                counts = garmin_data.data_counts(conn)
            finally:
                conn.close()
            self._send_json(
                200,
                {
                    "status": "ok",
                    "service": "garmin-bridge-api",
                    "version": "1.4.1",
                    "time": now_iso(),
                    "data": counts,
                    "sync": {
                        "service_status": read_json(HOME / "service-status.json"),
                        "paused": (HOME / "service-paused.json").exists(),
                        "db": sync_db_summary(include_runs=False)["counts"],
                    },
                },
            )
            return

        if path == "/openapi.json":
            if not OPENAPI_FILE.exists():
                self._error(500, "openapi.json missing")
                return
            self._send_json(200, json.loads(OPENAPI_FILE.read_text(encoding="utf-8")))
            return

        if path == "/api/v1/activities/counts":
            today = dt.datetime.now().astimezone().date()
            try:
                from_date = parse_date_query(
                    (query.get("from") or [None])[0],
                    today - dt.timedelta(days=29),
                )
                to_date = parse_date_query((query.get("to") or [None])[0], today)
            except ValueError as exc:
                self._error(400, str(exc))
                return
            start_epoch, end_epoch = garmin_data._date_epoch_range(
                from_date.isoformat(), to_date.isoformat()
            )
            type_key = (query.get("type") or [None])[0] or None
            conn = open_data_db()
            try:
                where = [
                    "source = 'garmin_cn'",
                    "start_time_utc >= ?",
                    "start_time_utc < ?",
                ]
                params: list[Any] = [start_epoch, end_epoch]
                if type_key in ("strength", *garmin_data.STRENGTH_TYPE_KEYS):
                    where.append("activity_type IN (?, ?)")
                    params.extend(garmin_data.STRENGTH_TYPE_KEYS)
                elif type_key:
                    where.append("activity_type = ?")
                    params.append(type_key)
                cn_count = conn.execute(
                    f"SELECT COUNT(*) FROM activities WHERE {' AND '.join(where)}",
                    params,
                ).fetchone()[0]
                last_ingest = conn.execute(
                    "SELECT MAX(updated_at) FROM activities"
                ).fetchone()[0]
            finally:
                conn.close()
            intl = intl_count_for_range(start_epoch, end_epoch, type_key)
            recent = recent_uploaded_activities(
                start_epoch, end_epoch, type_key
            )
            pending = [
                item
                for item in recent
                if not intl_index_has_epoch(int(item["start_time_utc"]))
            ]
            note = (
                f"刚上传 {len(pending)} 条，INTL 可能延迟可见"
                if pending
                else None
            )
            self._send_json(
                200,
                {
                    "from": from_date.isoformat(),
                    "to": to_date.isoformat(),
                    "type": type_key,
                    "cn": cn_count,
                    "cn_source": "garmin_cn",
                    "intl": intl["intl"],
                    "intl_source": "garmin_intl",
                    "intl_cached_at": intl["intl_cached_at"],
                    "intl_stale": intl["intl_stale"],
                    "intl_error": intl["intl_error"],
                    "recent_upload_window_s": RECENT_UPLOAD_WINDOW_S,
                    "recent_upload_count": len(recent),
                    "recent_upload_pending": len(pending),
                    "recent_upload_ids": [
                        item["cn_activity_id"] for item in recent
                    ],
                    "recent_upload_intl_ids": [
                        item["intl_activity_id"] for item in recent
                    ],
                    "recent_upload_pending_ids": [
                        item["cn_activity_id"] for item in pending
                    ],
                    "intl_count_note": note,
                    "last_ingest_at": last_ingest,
                    "time": now_iso(),
                },
            )
            return

        if path == "/api/v1/activities":
            conn = open_data_db()
            try:
                result = garmin_data.list_activities(
                    conn,
                    from_date=(query.get("from") or [None])[0],
                    to_date=(query.get("to") or [None])[0],
                    activity_type=(query.get("type") or [None])[0],
                    limit=parse_int((query.get("limit") or [None])[0], 50, 1, 500),
                    offset=parse_int((query.get("offset") or [None])[0], 0, 0, 1_000_000),
                )
            finally:
                conn.close()
            result["activities"] = [
                activity_view(item) for item in result["activities"]
            ]
            self._send_json(200, result)
            return

        if path.startswith("/api/v1/activities/"):
            tail = path[len("/api/v1/activities/") :]
            parts = [unquote(part) for part in tail.split("/") if part]
            if not parts:
                self._error(404, "activity id required")
                return
            identifier = parts[0]
            conn = open_data_db()
            try:
                if len(parts) == 1:
                    item = garmin_data.get_activity(conn, identifier)
                    if not item:
                        self._error(404, "activity not found")
                        return
                    item = activity_view(item)
                    item["laps"] = [dict(lap) for lap in item.get("laps", [])]
                    self._send_json(200, item)
                    return
                if parts[1] == "records":
                    result = garmin_data.get_records(
                        conn,
                        identifier,
                        limit=parse_int(
                            (query.get("limit") or [None])[0], 1000, 1, 10000
                        ),
                        offset=parse_int(
                            (query.get("offset") or [None])[0], 0, 0, 1_000_000
                        ),
                    )
                    if result is None:
                        self._error(404, "activity not found")
                        return
                    self._send_json(200, result)
                    return
                if parts[1] == "laps":
                    item = garmin_data.get_activity(conn, identifier)
                    if not item:
                        self._error(404, "activity not found")
                        return
                    self._send_json(
                        200, {"activity_id": identifier, "laps": item["laps"]}
                    )
                    return
            finally:
                conn.close()

        if path == "/api/v1/stats/summary":
            conn = open_data_db()
            try:
                result = garmin_data.stats_summary(
                    conn,
                    from_date=(query.get("from") or [None])[0],
                    to_date=(query.get("to") or [None])[0],
                    activity_type=(query.get("type") or [None])[0],
                )
            finally:
                conn.close()
            result["first_start_iso"] = _epoch_iso(result.get("first_start"))
            result["last_start_iso"] = _epoch_iso(result.get("last_start"))
            self._send_json(200, result)
            return

        if path == "/api/v1/daily-metrics":
            conn = open_data_db()
            try:
                result = garmin_data.list_daily_metrics(
                    conn,
                    from_date=(query.get("from") or [None])[0],
                    to_date=(query.get("to") or [None])[0],
                    metric=(query.get("metric") or [None])[0],
                    limit=parse_int((query.get("limit") or [None])[0], 1000, 1, 10000),
                )
            finally:
                conn.close()
            self._send_json(200, result)
            return

        if path == "/api/v1/sync/consistency":
            days = parse_int((query.get("days") or [None])[0], 365, 1, 3650)
            max_age = parse_int(
                (query.get("max_age_days") or [None])[0], 7, 1, 365
            )
            try:
                payload = garmin_reconcile.consistency_report(
                    days=days, remote_max_age_days=max_age
                )
            except Exception as exc:
                self.server.logger.exception("consistency failed: %s", exc)
                self._error(500, f"consistency failed: {exc}")
                return
            self._send_json(200, payload)
            return

        if path == "/api/v1/sync/schedule":
            try:
                payload = garmin_schedule.schedule_status(HOME)
            except garmin_schedule.ScheduleError as exc:
                self._error(500, f"schedule read failed: {exc}")
                return
            payload["time"] = now_iso()
            self._send_json(200, payload)
            return

        if path == "/api/v1/sync/status":
            try:
                schedule = garmin_schedule.schedule_status(HOME)
            except garmin_schedule.ScheduleError as exc:
                schedule = {"error": str(exc)}
            try:
                consistency = garmin_reconcile.consistency_summary(days=365)
            except Exception as exc:
                consistency = {"error": str(exc)}
            self._send_json(
                200,
                {
                    "service_status": read_json(HOME / "service-status.json"),
                    "paused": (HOME / "service-paused.json").exists(),
                    "pause": read_json(HOME / "service-paused.json"),
                    "sync": sync_db_summary(),
                    "schedule": schedule,
                    "consistency": consistency,
                    "time": now_iso(),
                },
            )
            return

        if path == "/api/v1/sync/runs":
            db = sync_db_summary()
            self._send_json(
                200,
                {
                    "counts": db.get("counts", {}),
                    "total_activities": db.get("total_activities", 0),
                    "runs": db.get("latest_runs", []),
                },
            )
            return

        self._error(404, "not found")

    def _handle_activity_refresh(self) -> None:
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            self._error(400, "invalid JSON")
            return
        if not isinstance(payload, dict):
            self._error(400, "JSON object required")
            return
        try:
            days = int(payload.get("days", 2))
        except (TypeError, ValueError):
            self._error(400, "days must be an integer")
            return
        if not 1 <= days <= 7:
            self._error(400, "days must be 1..7")
            return

        now = time.time()
        state = read_json(ACTIVITY_REFRESH_STATE)
        last_request = state.get("last_request_epoch")
        if (
            isinstance(last_request, (int, float))
            and now - float(last_request) < ACTIVITY_REFRESH_COOLDOWN
        ):
            retry_after = max(
                1, int(ACTIVITY_REFRESH_COOLDOWN - (now - float(last_request)))
            )
            self._send_json(
                200,
                {
                    "status": "throttled",
                    "retry_after_s": retry_after,
                    "last_refresh_at": state.get("last_refresh_at"),
                    "last_result": state.get("last_result"),
                },
            )
            return
        if not _activity_refresh_lock.acquire(blocking=False):
            self._send_json(
                409,
                {"status": "busy", "error": "activity refresh is already running"},
            )
            return
        try:
            started = time.monotonic()
            write_json_private(
                ACTIVITY_REFRESH_STATE,
                {
                    **state,
                    "last_request_epoch": now,
                    "last_request_at": now_iso(),
                },
            )
            cmd = [
                sys.executable,
                str(API_DIR / "garmin_bridge.py"),
                "ingest-recent",
                "--days",
                str(days),
                "--json",
            ]
            try:
                proc = subprocess.run(
                    cmd,
                    cwd=str(API_DIR),
                    capture_output=True,
                    text=True,
                    timeout=120,
                    env={**os.environ, "GARMIN_BRIDGE_HOME": str(HOME)},
                )
            except subprocess.TimeoutExpired:
                self._error(504, "activity refresh timeout")
                return
            if proc.returncode == 6:
                self._error(409, "sync or activity refresh is running")
                return
            if proc.returncode != 0:
                self.server.logger.warning(
                    "activity refresh failed: %s",
                    (proc.stderr or "")[-500:],
                )
                self._error(502, "activity refresh failed")
                return
            result: dict[str, Any] = {}
            for line in reversed((proc.stdout or "").strip().splitlines()):
                try:
                    parsed = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(parsed, dict):
                    result = parsed
                    break
            if not result:
                self._error(502, "invalid activity refresh result")
                return
            result["duration_s"] = round(time.monotonic() - started, 2)
            result["last_refresh_at"] = now_iso()
            write_json_private(
                ACTIVITY_REFRESH_STATE,
                {
                    "last_request_epoch": now,
                    "last_request_at": now_iso(),
                    "last_refresh_at": result["last_refresh_at"],
                    "last_result": result,
                },
            )
            self._send_json(200, result)
        finally:
            _activity_refresh_lock.release()

    def _handle_metrics_refresh(self) -> None:
        """只读拉取 CN 今天/昨天核心日指标并入库（60 秒冷却，不上传）。"""
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            self._error(400, "invalid JSON")
            return
        if not isinstance(payload, dict):
            self._error(400, "JSON object required")
            return
        try:
            days = int(payload.get("days", 2))
        except (TypeError, ValueError):
            self._error(400, "days must be an integer")
            return
        if not 1 <= days <= 3:
            self._error(400, "days must be 1..3")
            return

        now = time.time()
        state = read_json(METRICS_REFRESH_STATE)
        last_request = state.get("last_request_epoch")
        if (
            isinstance(last_request, (int, float))
            and now - float(last_request) < METRICS_REFRESH_COOLDOWN
        ):
            retry_after = max(
                1, int(METRICS_REFRESH_COOLDOWN - (now - float(last_request)))
            )
            self._send_json(
                200,
                {
                    "status": "throttled",
                    "retry_after_s": retry_after,
                    "last_refresh_at": state.get("last_refresh_at"),
                    "last_result": state.get("last_result"),
                },
            )
            return
        if _sync_lock_busy():
            self._send_json(
                409,
                {"status": "busy", "error": "sync is running, retry later"},
            )
            return
        if not _metrics_refresh_lock.acquire(blocking=False):
            self._send_json(
                409,
                {"status": "busy", "error": "metrics refresh is already running"},
            )
            return
        try:
            started = time.monotonic()
            write_json_private(
                METRICS_REFRESH_STATE,
                {
                    **state,
                    "last_request_epoch": now,
                    "last_request_at": now_iso(),
                },
            )
            cmd = [
                sys.executable,
                str(API_DIR / "probe_metrics.py"),
                "--recent",
                "--days",
                str(days),
                "--json",
            ]
            try:
                proc = subprocess.run(
                    cmd,
                    cwd=str(API_DIR),
                    capture_output=True,
                    text=True,
                    timeout=90,
                    env={**os.environ, "GARMIN_BRIDGE_HOME": str(HOME)},
                )
            except subprocess.TimeoutExpired:
                self._error(504, "metrics refresh timeout")
                return
            result: dict[str, Any] = {}
            for line in reversed((proc.stdout or "").strip().splitlines()):
                try:
                    parsed = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(parsed, dict):
                    result = parsed
                    break
            if proc.returncode != 0 and not result:
                self.server.logger.warning(
                    "metrics refresh failed: %s",
                    (proc.stderr or "")[-500:],
                )
                self._error(502, "metrics refresh failed")
                return
            if not result:
                self._error(502, "invalid metrics refresh result")
                return
            result["duration_s"] = round(time.monotonic() - started, 2)
            result["last_refresh_at"] = now_iso()
            write_json_private(
                METRICS_REFRESH_STATE,
                {
                    "last_request_epoch": now,
                    "last_request_at": now_iso(),
                    "last_refresh_at": result["last_refresh_at"],
                    "last_result": result,
                },
            )
            self._send_json(200, result)
        finally:
            _metrics_refresh_lock.release()

    def _route_post(self) -> None:
        parsed = urlsplit(self.path)
        path = parsed.path.rstrip("/") or "/"
        if path == "/api/v1/activities/refresh":
            self._handle_activity_refresh()
            return
        if path == "/api/v1/metrics/refresh":
            self._handle_metrics_refresh()
            return
        if path != "/api/v1/sync":
            self._error(404, "not found")
            return

        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            self._error(400, "invalid JSON")
            return
        if not isinstance(payload, dict):
            self._error(400, "JSON object required")
            return

        try:
            days = int(payload.get("days", 30))
            limit = int(payload.get("limit", 0))
        except (TypeError, ValueError):
            self._error(400, "days and limit must be integers")
            return
        for key in ("dry_run", "full"):
            if key in payload and not isinstance(payload[key], bool):
                self._error(400, f"{key} must be a boolean")
                return
        dry_run = bool(payload.get("dry_run", False))
        full = bool(payload.get("full", False))
        activity_type = payload.get("type")
        try:
            from_date = parse_date_payload(payload.get("from"), "from")
            to_date = parse_date_payload(payload.get("to"), "to")
        except ValueError as exc:
            self._error(400, str(exc))
            return
        if from_date and to_date and from_date > to_date:
            self._error(400, "from must not be later than to")
            return
        today = dt.datetime.now().astimezone().date()
        if from_date and to_date:
            effective_days = (to_date - from_date).days + 1
        elif from_date:
            effective_days = (today - from_date).days + 1
        else:
            effective_days = days
        if effective_days < 1:
            self._error(400, "from/to window must contain at least one day")
            return
        if not 1 <= days <= 365:
            self._error(400, "days must be 1..365")
            return
        if not 0 <= limit <= 1000:
            self._error(400, "limit must be 0..1000")
            return
        if activity_type is not None and not isinstance(activity_type, str):
            self._error(400, "type must be a string")
            return

        lock_path = HOME / "sync.lock"
        ensure_private_dir(HOME)
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                self._error(409, "another sync is running")
                return
            finally:
                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
        finally:
            os.close(fd)

        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        report_dir = HOME / "reports" / "api"
        ensure_private_dir(report_dir)
        report_path = report_dir / f"sync-{stamp}.json"
        log_path = HOME / "logs" / f"api-sync-{stamp}.log"
        cmd = [
            sys.executable,
            str(API_DIR / "garmin_bridge.py"),
            "sync",
            "--days",
            str(days),
            "--delay",
            "3",
            "--report",
            str(report_path),
        ]
        if dry_run:
            cmd.append("--dry-run")
        if full:
            cmd.append("--full")
        if from_date:
            cmd.extend(["--from", from_date.isoformat()])
        if to_date:
            cmd.extend(["--to", to_date.isoformat()])
        if limit:
            cmd.extend(["--limit", str(limit)])
        if activity_type:
            cmd.extend(["--type", activity_type])

        log_handle = open(log_path, "ab")
        os.chmod(log_path, 0o600)
        proc = subprocess.Popen(
            cmd,
            cwd=str(API_DIR),
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            env={**os.environ, "GARMIN_BRIDGE_HOME": str(HOME)},
        )
        log_handle.close()
        self._send_json(
            202,
            {
                "status": "started",
                "pid": proc.pid,
                "dry_run": dry_run,
                "full": full,
                "days": effective_days,
                "requested_days": days,
                "from": from_date.isoformat() if from_date else None,
                "to": to_date.isoformat() if to_date else None,
                "type": activity_type,
                "limit": limit,
                "report_path": str(report_path),
                "log_path": str(log_path),
            },
        )

    def _route_put(self) -> None:
        parsed = urlsplit(self.path)
        path = parsed.path.rstrip("/") or "/"
        if path != "/api/v1/sync/schedule":
            self._error(404, "not found")
            return

        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            self._error(400, "invalid JSON")
            return
        if not isinstance(payload, dict):
            self._error(400, "JSON object required")
            return

        # 先做纯校验，区分 400（参数错误）与 500（launchd 应用失败）
        try:
            garmin_schedule.update_schedule(payload, HOME)
        except garmin_schedule.ScheduleError as exc:
            self._error(400, str(exc))
            return

        try:
            result = garmin_schedule.apply_schedule(
                payload,
                HOME,
                python_path=RUNTIME_DIR / ".venv" / "bin" / "python",
                runtime=RUNTIME_DIR,
            )
        except garmin_schedule.ScheduleBusy as exc:
            self._error(409, str(exc))
            return
        except garmin_schedule.ScheduleError as exc:
            self.server.logger.error("schedule apply failed: %s", exc)
            self._send_json(
                500,
                {
                    "error": "schedule apply failed",
                    "detail": str(exc),
                    "rolled_back": True,
                    "status": 500,
                },
            )
            return

        result["applied"] = True
        result["updated"] = sorted(payload.keys())
        result["time"] = now_iso()
        self._send_json(200, result)


def main(argv: list[str] | None = None) -> int:
    global DATA_DB, SYNC_DB, TOKEN_FILE
    os.umask(0o077)
    parser = argparse.ArgumentParser(description="garmin-bridge M3 REST API")
    parser.add_argument("--host", default=None, help="监听地址（默认 127.0.0.1）")
    parser.add_argument(
        "--lan",
        action="store_true",
        help="绑定所有网卡（等价于 --host 0.0.0.0），仅限可信局域网",
    )
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--cors-origin",
        action="append",
        default=[],
        help="允许的 CORS Origin，可重复；不接受 *",
    )
    parser.add_argument("--token-file", default=str(TOKEN_FILE))
    parser.add_argument("--data-db", default=str(DATA_DB))
    parser.add_argument("--sync-db", default=str(SYNC_DB))
    args = parser.parse_args(argv)

    if args.host and args.lan:
        parser.error("--host 与 --lan 不能同时使用")
    host = args.host or ("0.0.0.0" if args.lan else "127.0.0.1")

    cors_origins = set(args.cors_origin)
    env_origins = os.environ.get("GARMIN_BRIDGE_CORS_ORIGINS", "")
    cors_origins.update(part.strip() for part in env_origins.split(",") if part.strip())
    if "*" in cors_origins:
        parser.error("CORS Origin 不能是 *，请列出具体 origin")

    DATA_DB = Path(args.data_db).expanduser()
    SYNC_DB = Path(args.sync_db).expanduser()
    TOKEN_FILE = Path(args.token_file).expanduser()
    garmin_data.DEFAULT_DATA_DB = DATA_DB

    ensure_private_dir(HOME)
    logger = build_logger()
    token = ensure_token(TOKEN_FILE)
    server = ThreadingHTTPServer((host, args.port), ApiHandler)
    server.daemon_threads = True
    server.api_token = token
    server.cors_origins = cors_origins
    server.logger = logger

    def stop(signum, frame):
        logger.info("received signal %s, shutting down", signum)
        # shutdown must not run on the serving thread
        import threading

        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    logger.info(
        "API listening on %s:%s, token_file=%s, data_db=%s, sync_db=%s",
        host,
        args.port,
        TOKEN_FILE,
        DATA_DB,
        SYNC_DB,
    )
    print(f"garmin-bridge API listening on http://{host}:{args.port}")
    print(f"token file: {TOKEN_FILE} (0600, content not printed)")
    try:
        server.serve_forever()
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
