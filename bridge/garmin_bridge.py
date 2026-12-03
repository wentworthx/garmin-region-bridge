#!/usr/bin/env python3
"""Garmin 国区 -> 国际区运动记录搬运 CLI。

M1：单条验证 + 批量/增量同步（SQLite 去重、失败重试、限速、dry-run）。
不搬运健康/HRV/睡眠数据，不包含 iOS 界面。
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import fcntl
import getpass
import io
import json
import os
import re
import sqlite3
import stat as stat_module
import subprocess
import sys
import time
import uuid
import zipfile
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

try:
    import fitdecode
    from garminconnect import (
        Garmin,
        GarminConnectAuthenticationError,
        GarminConnectConnectionError,
        GarminConnectTooManyRequestsError,
    )
except ImportError as exc:  # pragma: no cover - 只在依赖缺失时触发
    print(f"缺少依赖: {exc}", file=sys.stderr)
    print("请先运行: uv pip install -r requirements.txt", file=sys.stderr)
    raise SystemExit(5) from exc


UTC = dt.timezone.utc
DEFAULT_HOME = Path(
    os.environ.get("GARMIN_BRIDGE_HOME", "~/.garmin-bridge")
).expanduser()
DEDUPE_TOLERANCE_SECONDS = 180
READBACK_TIMEOUT_SECONDS = 60
CORE_FIELDS = {"start_time_utc", "distance_m", "duration_s", "avg_hr"}


@dataclass(frozen=True)
class Region:
    key: str
    label: str
    domain: str
    is_cn: bool


REGIONS: dict[str, Region] = {
    "cn": Region("cn", "国区", "garmin.cn", True),
    "intl": Region("intl", "国际区", "garmin.com", False),
}


class BridgeError(Exception):
    """CLI 可预期错误。"""


class UsageError(BridgeError):
    pass


class AuthError(BridgeError):
    pass


class RateLimitError(BridgeError):
    pass


class VerificationError(BridgeError):
    pass


class DuplicateUploadError(BridgeError):
    pass


@dataclass(frozen=True)
class Paths:
    home: Path

    def token(self, region_key: str) -> Path:
        return self.home / f"{region_key}.json"

    @property
    def artifacts(self) -> Path:
        return self.home / "artifacts"

    @property
    def reports(self) -> Path:
        return self.home / "reports"

    @property
    def sync_db(self) -> Path:
        return self.home / "sync.sqlite3"


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------


def _now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _epoch_iso(epoch: int | float | None) -> str | None:
    if epoch is None:
        return None
    return dt.datetime.fromtimestamp(float(epoch), UTC).isoformat(timespec="seconds")


def _parse_dt(value: Any) -> dt.datetime | None:
    if isinstance(value, dt.datetime):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        ts = float(value)
        if ts > 1e12:  # Garmin 的 beginTimestamp 有时是毫秒
            ts /= 1000.0
        return dt.datetime.fromtimestamp(ts, UTC)
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text.isdigit():
        return _parse_dt(int(text))
    text = text.replace("Z", "+00:00")
    with contextlib.suppress(ValueError):
        return dt.datetime.fromisoformat(text)
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M:%S.%f",
        "%Y-%m-%dT%H:%M:%S.%f",
    ):
        with contextlib.suppress(ValueError):
            return dt.datetime.strptime(text, fmt)
    return None


def _as_epoch(value: Any, *, assume_tz: dt.tzinfo | None = UTC) -> int | None:
    parsed = _parse_dt(value)
    if parsed is None:
        return None
    if parsed.tzinfo is None and assume_tz is not None:
        parsed = parsed.replace(tzinfo=assume_tz)
    if parsed.tzinfo is None:
        return None
    return int(parsed.timestamp())


def _num(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _type_key(activity: dict[str, Any] | None) -> str | None:
    if not activity:
        return None
    atype = activity.get("activityType")
    if isinstance(atype, dict):
        return atype.get("typeKey")
    return None


_BEGIN_TIME_FIELDS = (
    "beginTimestamp",
    "beginTimestampMs",
    "beginTime",
    "beginTimeMillis",
    "startTimestamp",
    "startTimeMillis",
)
_GMT_TIME_FIELDS = (
    "startTimeGMT",
    "startTimeGmt",
    "startTimeUTC",
    "startTimeUtc",
    "start_time_gmt",
)
_LOCAL_TIME_FIELDS = (
    "startTimeLocal",
    "startTimeLocalString",
    "localStartTime",
    "start_time_local",
)
_END_GMT_TIME_FIELDS = (
    "endTimeGMT",
    "endTimeGmt",
    "endTimeUTC",
    "endTimeUtc",
    "end_time_gmt",
)
_END_LOCAL_TIME_FIELDS = ("endTimeLocal", "end_time_local")
_DURATION_FIELDS = (
    "duration",
    "elapsedDuration",
    "movingDuration",
    "totalTimerTime",
)
_TIME_KEY_HINTS = ("time", "date", "timestamp", "begin", "zone")
_SENSITIVE_KEY_HINTS = (
    "lat",
    "long",
    "polyline",
    "serial",
    "deviceid",
    "devicename",
    "owner",
    "email",
    "token",
    "uuid",
)


def _has_time_value(value: Any) -> bool:
    return value not in (None, "", 0, "0", [], {})


def _iter_activity_containers(activity: dict[str, Any]):
    """Yield (prefix, dict) for the flat list item and nested detail sections."""
    yield "", activity
    for key in ("summaryDTO", "activitySummary", "summary", "metadataDTO"):
        nested = activity.get(key)
        if isinstance(nested, dict):
            yield f"{key}.", nested


def _first_field(
    activity: dict[str, Any], names: tuple[str, ...]
) -> tuple[str | None, Any]:
    for prefix, container in _iter_activity_containers(activity):
        for name in names:
            if name in container and _has_time_value(container[name]):
                return f"{prefix}{name}", container[name]
    return None, None


def _zoneinfo(name: Any) -> dt.tzinfo | None:
    if not name:
        return None
    try:
        return ZoneInfo(str(name))
    except Exception:
        return None


def _activity_timezone_name(activity: dict[str, Any]) -> str | None:
    path, value = _first_field(
        activity, ("timeZoneName", "timeZone", "timeZoneIdName", "timezone")
    )
    if isinstance(value, str) and _zoneinfo(value) is not None:
        return value
    tzu = activity.get("timeZoneUnitDTO")
    if isinstance(tzu, dict):
        for key in ("timeZone", "unitKey"):
            value = tzu.get(key)
            if isinstance(value, str) and _zoneinfo(value) is not None:
                return value
    return None


def _activity_time_info(
    activity: dict[str, Any] | None, tz: dt.tzinfo | None = None
) -> dict[str, Any]:
    """Return the parsed start time and which field/source produced it.

    兼容三种常见形状：
    - 列表项：beginTimestamp / startTimeGMT / startTimeLocal 在顶层；
    - 详情：字段在 summaryDTO 下；
    - 只有本地时间：用活动时区或账号/系统时区合成 UTC；
    - 只有结束时间：用 end - duration 反推。
    """
    info: dict[str, Any] = {
        "epoch": None,
        "source": None,
        "raw": None,
        "timezone": None,
    }
    if not isinstance(activity, dict):
        return info

    path, value = _first_field(activity, _BEGIN_TIME_FIELDS)
    if path and value is not None:
        epoch = _as_epoch(value)
        if epoch is not None:
            return {
                "epoch": epoch,
                "source": path,
                "raw": value,
                "timezone": "UTC",
            }

    path, value = _first_field(activity, _GMT_TIME_FIELDS)
    if path and value is not None:
        epoch = _as_epoch(value, assume_tz=UTC)
        if epoch is not None:
            return {
                "epoch": epoch,
                "source": path,
                "raw": value,
                "timezone": "UTC",
            }

    # 某些接口只给 startTime，但带显式 offset 时才可直接使用
    path, value = _first_field(
        activity, ("startTime", "start_time", "startDate", "startDateLocal")
    )
    if path and value is not None:
        parsed = _parse_dt(value)
        if parsed is not None and parsed.tzinfo is not None:
            return {
                "epoch": int(parsed.timestamp()),
                "source": path,
                "raw": value,
                "timezone": str(parsed.tzinfo),
            }

    tz_name = _activity_timezone_name(activity)
    local_tz = tz or _zoneinfo(tz_name) or dt.datetime.now().astimezone().tzinfo
    local_tz_name = getattr(local_tz, "key", None) or str(local_tz)

    path, value = _first_field(activity, _LOCAL_TIME_FIELDS)
    if path and value is not None:
        epoch = _as_epoch(value, assume_tz=local_tz)
        if epoch is not None:
            return {
                "epoch": epoch,
                "source": f"{path}@{local_tz_name}",
                "raw": value,
                "timezone": local_tz_name,
            }

    duration_path, duration_value = _first_field(activity, _DURATION_FIELDS)
    duration = _num(duration_value)
    if duration is not None:
        end_path, end_value = _first_field(activity, _END_GMT_TIME_FIELDS)
        if end_path and end_value is not None:
            end_epoch = _as_epoch(end_value, assume_tz=UTC)
            if end_epoch is not None:
                return {
                    "epoch": int(end_epoch - duration),
                    "source": f"{end_path}-{duration_path}",
                    "raw": end_value,
                    "timezone": "UTC",
                }
        end_path, end_value = _first_field(activity, _END_LOCAL_TIME_FIELDS)
        if end_path and end_value is not None:
            end_epoch = _as_epoch(end_value, assume_tz=local_tz)
            if end_epoch is not None:
                return {
                    "epoch": int(end_epoch - duration),
                    "source": f"{end_path}@{local_tz_name}-{duration_path}",
                    "raw": end_value,
                    "timezone": local_tz_name,
                }

    return info


def _activity_epoch(
    activity: dict[str, Any] | None, tz: dt.tzinfo | None = None
) -> int | None:
    return _activity_time_info(activity, tz)["epoch"]


def _same_local_time(first: Any, second: Any) -> bool:
    if first == second:
        return True
    left = _parse_dt(first)
    right = _parse_dt(second)
    if left is None or right is None:
        return False
    if left.tzinfo is not None:
        left = left.replace(tzinfo=None)
    if right.tzinfo is not None:
        right = right.replace(tzinfo=None)
    return left == right


def _normalize_activity(activity: dict[str, Any] | None) -> dict[str, Any]:
    """把国区详情形状（summaryDTO/activityTypeDTO）摊平成列表项形状。"""
    if not isinstance(activity, dict):
        return {}
    flat = dict(activity)
    summary = activity.get("summaryDTO")
    if isinstance(summary, dict):
        for key, value in summary.items():
            if value is not None and flat.get(key) is None:
                flat[key] = value
    activity_type = activity.get("activityTypeDTO")
    if isinstance(activity_type, dict) and not flat.get("activityType"):
        flat["activityType"] = activity_type
    metadata = activity.get("metadataDTO")
    if isinstance(metadata, dict):
        for key in (
            "deviceId",
            "manufacturer",
            "lapCount",
            "manualActivity",
            "isManualActivity",
            "favorite",
            "elevationCorrected",
        ):
            value = metadata.get(key)
            if value is not None and flat.get(key) is None:
                flat[key] = value
        device_meta = metadata.get("deviceMetaDataDTO")
        if isinstance(device_meta, dict):
            for source_key, target_key in (
                ("deviceId", "deviceMetaDataId"),
                ("deviceTypePk", "deviceTypePk"),
                ("deviceVersionPk", "deviceVersionPk"),
            ):
                value = device_meta.get(source_key)
                if value is not None and flat.get(target_key) is None:
                    flat[target_key] = value
    timezone_unit = activity.get("timeZoneUnitDTO")
    if isinstance(timezone_unit, dict):
        for key in ("timeZone", "unitKey"):
            value = timezone_unit.get(key)
            if isinstance(value, str) and _zoneinfo(value) is not None:
                flat.setdefault("timeZoneName", value)
                break
    return flat


def _merge_activity(
    base: dict[str, Any] | None, detail: dict[str, Any] | None
) -> dict[str, Any]:
    """以列表项为基础合并详情，列表项已有的时间字段优先。"""
    result = _normalize_activity(base)
    extra = _normalize_activity(detail)
    for key, value in extra.items():
        if value is None:
            continue
        if key in {
            "beginTimestamp",
            "startTimeGMT",
            "startTimeGmt",
            "startTimeLocal",
            "endTimeGMT",
            "timeZoneName",
        }:
            if result.get(key) is None:
                result[key] = value
            continue
        if result.get(key) is None:
            result[key] = value
    return result


def _account_tz(client: Garmin) -> dt.tzinfo | None:
    try:
        name = client.get_user_timezone()
        if name:
            return ZoneInfo(str(name))
    except Exception:
        pass
    return None


def _fmt_seconds(value: Any) -> str:
    seconds = _num(value)
    if seconds is None:
        return "-"
    total = int(round(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def _fmt_distance(value: Any) -> str:
    meters = _num(value)
    if meters is None:
        return "-"
    return f"{meters / 1000.0:.2f} km"


def _fmt_value(value: Any, unit: str | None) -> str:
    if value is None:
        return "-"
    if unit == "epoch":
        return _epoch_iso(value) or "-"
    if unit == "m":
        return _fmt_distance(value)
    if unit == "s":
        return _fmt_seconds(value)
    if unit == "bpm":
        return f"{int(round(float(value)))} bpm"
    if unit == "kcal":
        return f"{int(round(float(value)))} kcal"
    return str(value)


def _mask_email(email: str | None) -> str:
    if not email or "@" not in email:
        return "(未提供)"
    local, _, domain = email.partition("@")
    return f"{local[:1]}***@{domain}"


def _pkg_version(name: str) -> str:
    try:
        return version(name)
    except PackageNotFoundError:
        return "未安装"


def _jsonable(value: Any) -> Any:
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, dt.timedelta):
        return value.total_seconds()
    if isinstance(value, bytes):
        return value.hex()
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


# ---------------------------------------------------------------------------
# 文件权限 / token
# ---------------------------------------------------------------------------


def _ensure_private_dir(path: Path) -> None:
    if path.is_symlink():
        raise BridgeError(f"拒绝使用符号链接目录: {path}")
    try:
        path.mkdir(parents=True, exist_ok=True)
        if not path.is_dir():
            raise BridgeError(f"不是目录: {path}")
        os.chmod(path, 0o700)
    except OSError as exc:
        raise BridgeError(f"无法创建/收紧目录 {path}: {exc}") from exc


def _harden_file(path: Path) -> None:
    if path.is_symlink():
        raise BridgeError(f"拒绝写入符号链接: {path}")
    if not path.is_file():
        raise BridgeError(f"文件不存在: {path}")
    try:
        os.chmod(path, 0o600)
    except OSError as exc:
        raise BridgeError(f"无法把 {path} 权限收紧为 0600: {exc}") from exc


def _mark_intl_index_dirty(
    paths: Paths,
    *,
    cn_activity_id: str,
    intl_activity_id: str | None,
    start_epoch: int | None,
) -> None:
    """上传成功后通知 API：INTL 活动计数缓存已过期。

    只写一个本地标记文件，不触发网络请求；API 下次读取计数时会强制刷新。
    标记写入失败不影响上传/同步结果。
    """
    path = paths.home / "intl-index-invalidate.json"
    try:
        if path.is_symlink():
            print(f"[warn] 拒绝写入符号链接标记: {path}", file=sys.stderr)
            return
        payload = {
            "at": time.time(),
            "at_iso": _now_iso(),
            "reason": "upload",
            "cn_activity_id": cn_activity_id,
            "intl_activity_id": intl_activity_id,
            "start_time_utc": start_epoch,
        }
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        if tmp.exists() or tmp.is_symlink():
            tmp.unlink()
        tmp.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        os.chmod(tmp, 0o600)
        tmp.replace(path)
    except OSError as exc:
        print(f"[warn] 写入 INTL 计数缓存失效标记失败: {exc}", file=sys.stderr)


def _check_token_file(path: Path) -> None:
    if not path.exists():
        raise AuthError(
            f"未找到 token: {path}。请先运行 "
            f"`python garmin_bridge.py login --region {path.stem}`"
        )
    if path.is_symlink():
        raise AuthError(f"token 文件是符号链接，拒绝使用: {path}")
    if not path.is_file():
        raise AuthError(f"token 路径不是普通文件: {path}")
    st = path.stat()
    if st.st_size == 0:
        raise AuthError(f"token 文件为空: {path}，请重新登录")
    if st.st_mode & 0o077:
        print(f"[warn] token 权限过宽，已收紧为 0600: {path}", file=sys.stderr)
        try:
            os.chmod(path, 0o600)
        except OSError as exc:
            raise AuthError(f"无法收紧 token 权限 {path}: {exc}") from exc


# ---------------------------------------------------------------------------
# Garmin 客户端 / 错误翻译
# ---------------------------------------------------------------------------


def _http_status(exc: BaseException) -> int | None:
    for item in (exc, exc.__cause__, exc.__context__):
        response = getattr(item, "response", None)
        status = getattr(response, "status_code", None)
        if isinstance(status, int):
            return status
    return None


def _short_error(exc: BaseException, limit: int = 320) -> str:
    text = re.sub(r"<[^>]+>", " ", str(exc))
    text = re.sub(
        r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/-]+=*", r"\1 [redacted]", text
    )
    text = re.sub(
        r"(?i)\b(ticket|token|authorization|password)=([^&\s]+)",
        r"\1=[redacted]",
        text,
    )
    text = re.sub(r"[\w.+-]+@[\w.-]+\.\w+", "***@***", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        text = text[:limit] + "..."
    return text or exc.__class__.__name__


def _is_auth_error(exc: BaseException) -> bool:
    return isinstance(exc, GarminConnectAuthenticationError) or _http_status(exc) in (
        401,
        403,
    )


def _is_rate_error(exc: BaseException) -> bool:
    return isinstance(exc, GarminConnectTooManyRequestsError) or _http_status(exc) in (
        427,
        429,
    )


def _friendly_error(exc: BaseException, action: str) -> BridgeError:
    status = _http_status(exc)
    text = _short_error(exc).lower()
    if _is_rate_error(exc):
        return RateLimitError(
            f"{action}被 Garmin 限流/风控（HTTP {status or '429/427'}）。"
            "已停止且不会自动重试；请至少等待 15-30 分钟，期间不要反复登录。"
        )
    if status == 403 and any(
        keyword in text for keyword in ("cloudflare", "captcha", "challenge")
    ):
        return RateLimitError(
            f"{action}被 Cloudflare/风控挑战（HTTP 403），不是密码错误。"
            "已停止；请稍后换网络再试，不要连续重试。"
        )
    if _is_auth_error(exc):
        return AuthError(
            f"{action}认证失败（HTTP {status or '401/403'}）：{_short_error(exc)}。"
            "请检查账号、密码或 MFA；不要连续重试。"
        )
    if isinstance(exc, GarminConnectConnectionError):
        return BridgeError(f"{action}连接失败：{_short_error(exc)}。已停止。")
    return BridgeError(f"{action}失败：{_short_error(exc)}。已停止。")


def _prompt_mfa() -> str:
    print(
        "\nGarmin 要求 MFA。验证码通常会发送到账号邮箱/手机。",
        file=sys.stderr,
    )
    code = getpass.getpass("MFA 验证码（不回显）: ").strip()
    if not code:
        raise GarminConnectAuthenticationError("未输入 MFA 验证码")
    return code


def _new_client(
    region: Region,
    email: str | None = None,
    password: str | None = None,
) -> Garmin:
    return Garmin(
        email=email,
        password=password,
        is_cn=region.is_cn,
        prompt_mfa=_prompt_mfa,
        retry_attempts=0,  # 不在 HTTP 层自动重试，避免触发风控
        verify_login=True,
    )


def _load_session(region: Region, paths: Paths) -> Garmin:
    token_path = paths.token(region.key)
    _check_token_file(token_path)
    client = _new_client(region)
    try:
        client.login(str(token_path))
    except Exception as exc:
        message = str(exc).lower()
        if "username and password are required" in message:
            raise AuthError(
                f"{region.label} token 无法恢复（可能已过期、损坏或格式不兼容）: "
                f"{token_path}。请确认后运行 "
                f"`python garmin_bridge.py login --region {region.key} --force`。"
            ) from exc
        if "garth-format" in message or "oauth1_token.json" in message:
            raise AuthError(
                f"{region.label} token 是旧版 garth 目录格式，当前版本不支持。"
                f"请换一个 --token-dir，或移走后重新 login。"
            ) from exc
        raise _friendly_error(exc, f"{region.label}会话恢复") from exc
    _harden_file(token_path)
    return client


def _print_profile(region: Region, client: Garmin) -> None:
    name = client.full_name or client.display_name or "(未知)"
    print(
        f"[ok] {region.label}登录成功: {name} "
        f"(profile_id={client.profile_id}, domain={region.domain})"
    )
    if getattr(client, "username", None):
        print(f"     账号: {_mask_email(client.username)}")


# ---------------------------------------------------------------------------
# 活动列表 / 去重
# ---------------------------------------------------------------------------


def _activities_between(
    client: Garmin, start_date: dt.date, end_date: dt.date
) -> list[dict[str, Any]]:
    try:
        activities = client.get_activities_by_date(
            start_date.isoformat(), end_date.isoformat(), sortorder="desc"
        )
    except Exception as exc:
        raise _friendly_error(exc, "读取活动列表") from exc
    if isinstance(activities, dict):
        activities = activities.get("activityList") or []
    activities = [a for a in activities if isinstance(a, dict)]
    activities.sort(key=lambda a: _activity_epoch(a) or 0, reverse=True)
    return activities


def _recent_activities(client: Garmin, days: int) -> list[dict[str, Any]]:
    today = dt.datetime.now().astimezone().date()
    start = today - dt.timedelta(days=max(days - 1, 0))
    return _activities_between(client, start, today)


def _find_duplicates(
    intl: Garmin,
    expected_epoch: int,
    intl_tz: dt.tzinfo | None,
    tolerance: int,
) -> tuple[list[dict[str, Any]], tuple[str, str]]:
    base = dt.datetime.fromtimestamp(expected_epoch, UTC)
    start = (base - dt.timedelta(days=2)).date()
    end = (base + dt.timedelta(days=2)).date()
    try:
        activities = intl.get_activities_by_date(
            start.isoformat(), end.isoformat(), sortorder="desc"
        )
    except Exception as exc:
        raise _friendly_error(exc, "国际区去重查询") from exc
    if isinstance(activities, dict):
        activities = activities.get("activityList") or []
    matches: list[dict[str, Any]] = []
    for activity in activities:
        if not isinstance(activity, dict):
            continue
        start_epoch = _activity_epoch(activity, intl_tz)
        if start_epoch is None:
            continue
        delta = abs(start_epoch - expected_epoch)
        if delta <= tolerance:
            matches.append(
                {
                    "delta_seconds": int(delta),
                    "activity": activity,
                    "activity_id": str(activity.get("activityId") or ""),
                }
            )
    matches.sort(key=lambda item: item["delta_seconds"])
    return matches, (start.isoformat(), end.isoformat())


def _safe_detail(client: Garmin, activity_id: str | None) -> dict[str, Any] | None:
    if not activity_id:
        return None
    try:
        return client.get_activity(str(activity_id))
    except Exception as exc:
        if _is_auth_error(exc) or _is_rate_error(exc):
            raise _friendly_error(exc, "读取活动详情") from exc
        return None


# ---------------------------------------------------------------------------
# FIT 下载 / 解析 / 上传
# ---------------------------------------------------------------------------


def _extract_fit_bytes(
    raw: bytes, activity_id: str
) -> tuple[bytes, str | None, list[str]]:
    if not raw:
        raise VerificationError("下载到的原始活动内容为空")
    if raw[:2] == b"PK":
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                entries = archive.namelist()
                fits = [name for name in entries if name.lower().endswith(".fit")]
                if not fits:
                    raise VerificationError(
                        f"原始导出 ZIP 中没有 .fit 文件，条目: {entries}"
                    )
                return archive.read(fits[0]), fits[0], entries
        except zipfile.BadZipFile as exc:
            raise VerificationError(f"原始导出 ZIP 无法解析: {exc}") from exc
    if len(raw) >= 12 and raw[8:12] == b".FIT":
        return raw, f"activity-{activity_id}.fit", []
    raise VerificationError(
        "下载内容既不是 ZIP 也不是 FIT，"
        f"前 16 字节: {raw[:16].hex()}"
    )


def _download_fit(
    cn: Garmin, activity_id: str, paths: Paths
) -> tuple[Path, dict[str, Any]]:
    try:
        raw = cn.download_activity(
            str(activity_id), dl_fmt=Garmin.ActivityDownloadFormat.ORIGINAL
        )
    except Exception as exc:
        raise _friendly_error(exc, "下载国区 FIT") from exc
    fit_bytes, source_name, entries = _extract_fit_bytes(raw, str(activity_id))
    _ensure_private_dir(paths.artifacts)
    safe_id = re.sub(r"[^0-9A-Za-z_-]", "_", str(activity_id))
    fit_path = paths.artifacts / f"cn-{safe_id}.fit"
    if fit_path.is_symlink():
        raise BridgeError(f"拒绝覆盖符号链接: {fit_path}")
    fit_path.write_bytes(fit_bytes)
    os.chmod(fit_path, 0o600)
    meta = {
        "downloaded_bytes": len(raw),
        "fit_bytes": len(fit_bytes),
        "zip_entries": entries,
        "source_name": source_name,
        "saved_path": str(fit_path),
    }
    return fit_path, meta


def load_fit_summary(path: Path) -> dict[str, Any]:
    file_id: dict[str, Any] = {}
    sessions: list[dict[str, Any]] = []
    laps = 0
    records = 0
    try:
        with fitdecode.FitReader(str(path)) as fit:
            for frame in fit:
                if frame.frame_type != fitdecode.FIT_FRAME_DATA:
                    continue
                if frame.name == "file_id":
                    for field in frame.fields:
                        if field.value is not None:
                            file_id[field.name] = _jsonable(field.value)
                elif frame.name == "session":
                    session: dict[str, Any] = {}
                    for field in frame.fields:
                        if field.value is not None:
                            session[field.name] = _jsonable(field.value)
                    sessions.append(session)
                elif frame.name == "lap":
                    laps += 1
                elif frame.name == "record":
                    records += 1
    except Exception as exc:
        raise VerificationError(f"FIT 解析失败: {exc}") from exc
    if not sessions:
        raise VerificationError("FIT 中没有 session 消息，无法确认活动摘要")
    return {
        "file_id": file_id,
        "session": sessions[0],
        "session_count": len(sessions),
        "laps": laps,
        "records": records,
    }


def _redact_fit_info(fit_info: dict[str, Any]) -> dict[str, Any]:
    """报告里隐藏设备序列号和 GPS 位置，避免误分享。"""
    redacted = _jsonable(fit_info)
    file_id = redacted.get("file_id")
    if isinstance(file_id, dict) and "serial_number" in file_id:
        file_id["serial_number"] = "[hidden]"
    session = redacted.get("session")
    if isinstance(session, dict):
        for key in list(session):
            lowered = key.lower()
            if "position" in lowered or lowered.endswith(("_lat", "_long")):
                session[key] = "[hidden]"
    return redacted


def _fit_epoch(fit_info: dict[str, Any]) -> int | None:
    session = fit_info.get("session") or {}
    value = session.get("start_time")
    parsed = _parse_dt(value)
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return int(parsed.timestamp())


def _upload_fit(intl: Garmin, fit_path: Path) -> dict[str, Any]:
    try:
        return intl.upload_activity(str(fit_path))
    except Exception as exc:
        status = _http_status(exc)
        text = _short_error(exc).lower()
        if status == 409 or "duplicate" in text or "already exists" in text:
            raise DuplicateUploadError(
                f"上传返回重复（HTTP {status or '409'}）: {_short_error(exc)}"
            ) from exc
        raise _friendly_error(exc, "上传 FIT 到国际区") from exc


def _upload_success_id(result: Any) -> str | None:
    if not isinstance(result, dict):
        return None
    root = result.get("detailedImportResult", result)
    successes = root.get("successes") or []
    for success in successes:
        if not isinstance(success, dict):
            continue
        for key in ("internalId", "activityId", "id"):
            value = success.get(key)
            if value:
                return str(value)
    return None


def _upload_failure_messages(result: Any) -> list[str]:
    if not isinstance(result, dict):
        return []
    root = result.get("detailedImportResult", result)
    messages: list[str] = []
    for failure in root.get("failures") or []:
        if not isinstance(failure, dict):
            messages.append(str(failure))
            continue
        for message in failure.get("messages") or []:
            if isinstance(message, dict):
                messages.append(str(message.get("message") or message))
            else:
                messages.append(str(message))
    return messages


def _sanitize_upload_result(result: Any) -> Any:
    if not isinstance(result, dict):
        return _jsonable(result)
    root = result.get("detailedImportResult", result)
    return {
        "successes": _jsonable(root.get("successes") or []),
        "failures": _jsonable(root.get("failures") or []),
        "fileName": root.get("fileName"),
        "processingTime": root.get("processingTime"),
    }


def _wait_for_readback(
    intl: Garmin,
    activity_id: str | None,
    expected_epoch: int,
    intl_tz: dt.tzinfo | None,
    timeout: int = READBACK_TIMEOUT_SECONDS,
) -> tuple[dict[str, Any] | None, int]:
    deadline = time.monotonic() + timeout
    attempts = 0
    last_error: Exception | None = None
    base = dt.datetime.fromtimestamp(expected_epoch, UTC)
    start = (base - dt.timedelta(days=2)).date().isoformat()
    end = (base + dt.timedelta(days=2)).date().isoformat()

    while time.monotonic() < deadline:
        attempts += 1
        if activity_id:
            try:
                activity = intl.get_activity(str(activity_id))
                start_epoch = _activity_epoch(activity, intl_tz)
                if (
                    activity
                    and start_epoch is not None
                    and abs(start_epoch - expected_epoch)
                    <= DEDUPE_TOLERANCE_SECONDS
                ):
                    return activity, attempts
            except Exception as exc:
                last_error = exc
                if _is_auth_error(exc) or _is_rate_error(exc):
                    raise _friendly_error(exc, "回读国际区活动") from exc
        # 上传返回的 ID 可能不是活动 ID，或活动仍在处理；按开始时间兜底搜索
        if not activity_id or attempts % 2 == 0:
            try:
                activities = intl.get_activities_by_date(
                    start, end, sortorder="desc"
                )
                if isinstance(activities, dict):
                    activities = activities.get("activityList") or []
                for candidate in activities:
                    if not isinstance(candidate, dict):
                        continue
                    start_epoch = _activity_epoch(candidate, intl_tz)
                    if start_epoch is None:
                        continue
                    if abs(start_epoch - expected_epoch) <= DEDUPE_TOLERANCE_SECONDS:
                        detail = _safe_detail(
                            intl, str(candidate.get("activityId") or "")
                        )
                        return detail or candidate, attempts
            except Exception as exc:
                last_error = exc
                if _is_auth_error(exc) or _is_rate_error(exc):
                    raise _friendly_error(exc, "回读国际区活动") from exc
        time.sleep(4)

    if last_error:
        print(f"[warn] 回读最后一次错误: {_short_error(last_error)}", file=sys.stderr)
    return None, attempts


# ---------------------------------------------------------------------------
# 字段比对 / 报告
# ---------------------------------------------------------------------------


def _activity_view(activity: dict[str, Any] | None) -> dict[str, Any] | None:
    activity = _normalize_activity(activity)
    if not activity:
        return None
    return {
        "activity_id": str(activity.get("activityId"))
        if activity.get("activityId") is not None
        else None,
        "name": activity.get("activityName"),
        "type": _type_key(activity),
        "start_time_local": activity.get("startTimeLocal"),
        "start_time_gmt": activity.get("startTimeGMT"),
        "distance_m": _num(activity.get("distance")),
        "duration_s": _num(activity.get("duration")),
        "elapsed_duration_s": _num(activity.get("elapsedDuration")),
        "moving_duration_s": _num(activity.get("movingDuration")),
        "average_hr": _num(activity.get("averageHR")),
        "max_hr": _num(activity.get("maxHR")),
        "calories": _num(activity.get("calories")),
        "elevation_gain_m": _num(activity.get("elevationGain")),
        "elevation_loss_m": _num(activity.get("elevationLoss")),
        "average_speed_mps": _num(activity.get("averageSpeed")),
        "max_speed_mps": _num(activity.get("maxSpeed")),
        "aerobic_training_effect": _num(
            activity.get("aerobicTrainingEffect")
        ),
        "anaerobic_training_effect": _num(
            activity.get("anaerobicTrainingEffect")
        ),
        "activity_training_load": _num(activity.get("activityTrainingLoad")),
        "average_cadence_spm": _num(
            activity.get("averageRunningCadenceInStepsPerMinute")
        ),
        "device_name": activity.get("deviceName"),
        "device_id": "[hidden]" if activity.get("deviceId") is not None else None,
    }


def _row(
    field: str,
    label: str,
    cn: Any,
    fit: Any,
    intl: Any,
    unit: str | None,
    status: str,
    note: str = "",
) -> dict[str, Any]:
    return {
        "field": field,
        "label": label,
        "cn": cn,
        "fit": fit,
        "intl": intl,
        "unit": unit,
        "status": status,
        "note": note,
    }


def _compare_num(
    field: str,
    label: str,
    cn_value: Any,
    fit_value: Any,
    intl_value: Any,
    *,
    unit: str,
    tolerance: float,
    required: bool,
    intl_missing_status: str,
    fit_missing_note: str = "",
) -> dict[str, Any]:
    cn = _num(cn_value)
    fit = _num(fit_value)
    intl = _num(intl_value)
    notes: list[str] = []
    if cn is None:
        status = "SKIP"
        notes.append("国区摘要缺少该字段")
    elif intl is None:
        status = intl_missing_status
        notes.append("国际区回读缺少该字段")
    else:
        delta_intl = intl - cn
        intl_bad = abs(delta_intl) > tolerance
        fit_bad = fit is not None and abs(fit - cn) > tolerance
        if intl_bad:
            notes.append(f"国际区差 {delta_intl:+.1f}")
        if fit_bad:
            notes.append(f"FIT 与国区差 {fit - cn:+.1f}")
        if intl_bad:
            status = "FAIL" if required else "WARN"
        elif fit_bad:
            # FIT 是上传源；国际区已与国区一致时，FIT 差异只作为告警
            status = "WARN"
        else:
            status = "PASS"
    if fit is None and fit_missing_note:
        notes.append(fit_missing_note)
    return _row(field, label, cn, fit, intl, unit, status, "；".join(notes))


def build_comparisons(
    cn_activity: dict[str, Any],
    fit_info: dict[str, Any] | None,
    intl_activity: dict[str, Any] | None,
    *,
    cn_start_epoch: int,
    intl_tz: dt.tzinfo | None = None,
    dry_run: bool = False,
) -> list[dict[str, Any]]:
    cn_activity = _normalize_activity(cn_activity)
    intl_activity = _normalize_activity(intl_activity) if intl_activity else None
    rows: list[dict[str, Any]] = []
    session = (fit_info or {}).get("session") or {}
    fit_start = _fit_epoch(fit_info) if fit_info else None
    intl_start = (
        _activity_epoch(intl_activity, intl_tz) if intl_activity else None
    )
    intl_missing_status = "PENDING" if dry_run else "FAIL"
    optional_missing_status = "PENDING" if dry_run else "WARN"

    # 开始时间：UTC 是去重和判断同一条记录的依据
    if dry_run and intl_activity is None:
        start_status = "PENDING"
        start_note = "dry-run 未上传，尚未做国际区回读"
    elif intl_activity is None:
        start_status = "FAIL"
        start_note = "国际区未回读到活动"
    elif intl_start is None:
        start_status = "FAIL"
        start_note = "国际区活动缺少开始时间"
    elif fit_info is None:
        # 去重命中时为了不产生额外下载，只比对国区摘要与已有国际区活动
        delta = abs(intl_start - cn_start_epoch)
        start_status = "PASS" if delta <= 1 else "FAIL"
        start_note = (
            "未下载 FIT（已存在重复活动）"
            if delta <= 1
            else f"国际区差 {intl_start - cn_start_epoch:+.0f}s"
        )
    else:
        deltas = []
        if fit_start is None:
            deltas.append("FIT 缺少 start_time")
        elif abs(fit_start - cn_start_epoch) > 1:
            deltas.append(f"FIT 差 {fit_start - cn_start_epoch:+.0f}s")
        if abs(intl_start - cn_start_epoch) > 1:
            deltas.append(f"国际区差 {intl_start - cn_start_epoch:+.0f}s")
        start_status = "PASS" if not deltas else "FAIL"
        start_note = "；".join(deltas)
    rows.append(
        _row(
            "start_time_utc",
            "开始时间(UTC)",
            cn_start_epoch,
            fit_start,
            intl_start,
            "epoch",
            start_status,
            start_note,
        )
    )

    cn_distance = _num(cn_activity.get("distance"))
    distance_tol = max(10.0, abs(cn_distance) * 0.005) if cn_distance else 10.0
    rows.append(
        _compare_num(
            "distance_m",
            "距离",
            cn_activity.get("distance"),
            session.get("total_distance"),
            (intl_activity or {}).get("distance"),
            unit="m",
            tolerance=distance_tol,
            required=True,
            intl_missing_status=intl_missing_status,
            fit_missing_note="未下载 FIT" if fit_info is None else "",
        )
    )

    fit_duration = session.get("total_timer_time")
    duration_note = ""
    if fit_duration is None and session.get("total_elapsed_time") is not None:
        fit_duration = session.get("total_elapsed_time")
        duration_note = "FIT 无 total_timer_time，使用 total_elapsed_time"
    rows.append(
        _compare_num(
            "duration_s",
            "时长",
            cn_activity.get("duration"),
            fit_duration,
            (intl_activity or {}).get("duration"),
            unit="s",
            tolerance=2.0,
            required=True,
            intl_missing_status=intl_missing_status,
            fit_missing_note=duration_note
            or ("未下载 FIT" if fit_info is None else ""),
        )
    )

    rows.append(
        _compare_num(
            "elapsed_duration_s",
            "总耗时",
            cn_activity.get("elapsedDuration"),
            session.get("total_elapsed_time"),
            (intl_activity or {}).get("elapsedDuration"),
            unit="s",
            tolerance=2.0,
            required=False,
            intl_missing_status=optional_missing_status,
            fit_missing_note="未下载 FIT" if fit_info is None else "",
        )
    )

    rows.append(
        _compare_num(
            "avg_hr",
            "平均心率",
            cn_activity.get("averageHR"),
            session.get("avg_heart_rate"),
            (intl_activity or {}).get("averageHR"),
            unit="bpm",
            tolerance=1.0,
            required=True,
            intl_missing_status="WARN" if not dry_run else "PENDING",
            fit_missing_note="未下载 FIT" if fit_info is None else "",
        )
    )

    rows.append(
        _compare_num(
            "max_hr",
            "最大心率",
            cn_activity.get("maxHR"),
            session.get("max_heart_rate"),
            (intl_activity or {}).get("maxHR"),
            unit="bpm",
            tolerance=1.0,
            required=False,
            intl_missing_status=optional_missing_status,
            fit_missing_note="未下载 FIT" if fit_info is None else "",
        )
    )

    cn_calories = _num(cn_activity.get("calories"))
    calories_tol = max(10.0, abs(cn_calories) * 0.05) if cn_calories else 10.0
    rows.append(
        _compare_num(
            "calories",
            "卡路里",
            cn_activity.get("calories"),
            session.get("total_calories"),
            (intl_activity or {}).get("calories"),
            unit="kcal",
            tolerance=calories_tol,
            required=False,
            intl_missing_status=optional_missing_status,
            fit_missing_note="未下载 FIT" if fit_info is None else "",
        )
    )

    cn_type = _type_key(cn_activity)
    intl_type = _type_key(intl_activity)
    if dry_run and intl_activity is None:
        type_status = "PENDING"
        type_note = "dry-run 未上传"
    elif cn_type == intl_type:
        type_status = "PASS"
        type_note = ""
    else:
        type_status = "WARN"
        type_note = "国际区运动类型与国区不同"
    fit_sport = session.get("sport") if fit_info is not None else None
    fit_sub_sport = session.get("sub_sport") if fit_info is not None else None
    if fit_info is not None:
        fit_note = f"FIT sport={fit_sport}, sub_sport={fit_sub_sport}"
        type_note = f"{type_note}；{fit_note}" if type_note else fit_note
    rows.append(
        _row(
            "activity_type",
            "运动类型",
            cn_type,
            fit_sport,
            intl_type,
            None,
            type_status,
            type_note,
        )
    )

    cn_local = cn_activity.get("startTimeLocal")
    intl_local = (intl_activity or {}).get("startTimeLocal")
    if dry_run and intl_activity is None:
        local_status = "PENDING"
        local_note = "dry-run 未上传"
    elif cn_local and intl_local and _same_local_time(cn_local, intl_local):
        local_status = "PASS"
        local_note = (
            "字符串格式不同但本地时间相同"
            if str(cn_local) != str(intl_local)
            else ""
        )
    else:
        local_status = "WARN"
        local_note = "本地时间可能按账号时区/设备时区重算；以 UTC 开始时间为准"
    rows.append(
        _row(
            "start_time_local",
            "开始时间(本地)",
            cn_local,
            None,
            intl_local,
            None,
            local_status,
            local_note,
        )
    )

    cn_name = cn_activity.get("activityName")
    intl_name = (intl_activity or {}).get("activityName")
    if dry_run and intl_activity is None:
        name_status = "PENDING"
        name_note = "dry-run 未上传"
    elif cn_name == intl_name:
        name_status = "PASS"
        name_note = ""
    else:
        name_status = "WARN"
        name_note = "活动名称不随 FIT 搬运，通常由国际区按位置/类型重新生成"
    rows.append(
        _row("activity_name", "活动名称", cn_name, None, intl_name, None, name_status, name_note)
    )

    cn_device_name = cn_activity.get("deviceName")
    intl_device_name = (intl_activity or {}).get("deviceName")
    cn_meta_id = cn_activity.get("deviceMetaDataId")
    intl_meta_id = (intl_activity or {}).get("deviceMetaDataId")
    cn_device_id = cn_activity.get("deviceId")
    intl_device_id = (intl_activity or {}).get("deviceId")
    cn_device = cn_device_name or (
        "deviceId(已隐藏)" if (cn_meta_id is not None or cn_device_id) else None
    )
    intl_device = intl_device_name or (
        "deviceId(已隐藏)"
        if (intl_meta_id is not None or intl_device_id)
        else None
    )
    if dry_run and intl_activity is None:
        device_status = "PENDING"
        device_note = "dry-run 未上传"
    elif cn_meta_id is not None or intl_meta_id is not None:
        ids_match = (
            cn_meta_id == intl_meta_id
            if cn_meta_id is not None and intl_meta_id is not None
            else None
        )
        device_status = "PASS" if ids_match else "WARN"
        device_note = "deviceId 终端已隐藏"
        if ids_match is True:
            device_note += "；ID 一致"
        elif ids_match is False:
            device_note += "；ID 不一致"
        else:
            device_note += "；仅一侧有 deviceId"
        if (
            cn_activity.get("deviceTypePk") is not None
            and (intl_activity or {}).get("deviceTypePk") is not None
            and cn_activity.get("deviceTypePk")
            != (intl_activity or {}).get("deviceTypePk")
        ):
            device_note += "；deviceTypePk 不同（区域设备目录）"
    elif cn_device_name or intl_device_name:
        if cn_device_name == intl_device_name:
            device_status = "PASS"
            device_note = ""
        else:
            device_status = "WARN"
            device_note = "设备名称可能因国际区设备库未识别而丢失"
    elif cn_device_id is not None or intl_device_id is not None:
        ids_match = (
            cn_device_id == intl_device_id
            if cn_device_id is not None and intl_device_id is not None
            else None
        )
        device_status = "PASS" if ids_match else "WARN"
        device_note = "仅有 deviceId，终端已隐藏"
        if ids_match is True:
            device_note += "；ID 一致"
        elif ids_match is False:
            device_note += "；ID 不一致"
    else:
        device_status = "WARN"
        device_note = "国区/国际区都没有设备字段"
    rows.append(
        _row("device", "设备", cn_device, None, intl_device, None, device_status, device_note)
    )

    return rows


def _summarize(
    comparisons: list[dict[str, Any]], *, dry_run: bool = False
) -> dict[str, Any]:
    if dry_run:
        return {
            "core": "NOT_CHECKED",
            "metadata": "NOT_CHECKED",
            "overall": "DRY-RUN",
            "notes": ["dry-run 只验证登录、列表、去重、FIT 下载/解析，未上传国际区。"],
        }
    core_rows = [r for r in comparisons if r["field"] in CORE_FIELDS]
    meta_rows = [r for r in comparisons if r["field"] not in CORE_FIELDS]

    def rollup(
        rows: list[dict[str, Any]], fail_is_fail: bool, skip_is_warn: bool = False
    ) -> str:
        if any(r["status"] == "FAIL" for r in rows):
            return "FAIL" if fail_is_fail else "WARN"
        if any(r["status"] == "WARN" for r in rows):
            return "WARN"
        if skip_is_warn and any(r["status"] == "SKIP" for r in rows):
            return "WARN"
        return "PASS"

    core = rollup(core_rows, True, skip_is_warn=True)
    meta = rollup(meta_rows, False)
    if core == "FAIL":
        overall = "FAIL"
    elif core == "WARN" or meta == "WARN":
        overall = "WARN"
    else:
        overall = "PASS"
    notes = [
        f"{r['label']}: {r['note']}"
        for r in comparisons
        if r["status"] in ("FAIL", "WARN") and r.get("note")
    ]
    notes.append(
        "活动 ID 必然变化；名称、设备、本地时区显示可能重算。"
        "训练效果、徽章、PR、装备、社交数据不在本轮验证范围。"
    )
    return {"core": core, "metadata": meta, "overall": overall, "notes": notes}


def _write_report(report: dict[str, Any], path: Path) -> Path:
    parent = path.parent
    if not parent.exists():
        parent.mkdir(parents=True, mode=0o700)
    if path.is_symlink():
        raise BridgeError(f"拒绝写入符号链接报告: {path}")
    path.write_text(
        json.dumps(_jsonable(report), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    os.chmod(path, 0o600)
    return path


def _default_report_path(paths: Paths) -> Path:
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    return paths.reports / f"verify-{stamp}.json"


def _selection_view(activity: dict[str, Any]) -> dict[str, Any]:
    activity = _normalize_activity(activity)
    return {
        "activity_id": str(activity.get("activityId"))
        if activity.get("activityId") is not None
        else None,
        "name": activity.get("activityName"),
        "type": _type_key(activity),
        "start_time_local": activity.get("startTimeLocal"),
        "start_time_gmt": activity.get("startTimeGMT"),
        "distance_m": _num(activity.get("distance")),
        "duration_s": _num(activity.get("duration")),
    }


def _dedupe_view(
    matches: list[dict[str, Any]], window: tuple[str, str], skipped: bool
) -> dict[str, Any]:
    return {
        "checked_window": list(window),
        "match_count": len(matches),
        "matches": [
            {
                "activity_id": match["activity_id"],
                "delta_seconds": match["delta_seconds"],
                "name": match["activity"].get("activityName"),
                "start_time_gmt": match["activity"].get("startTimeGMT"),
            }
            for match in matches
        ],
        "skipped_upload": skipped,
    }


def _report_payload(
    cn_activity: dict[str, Any], cn_start: int, mode: str
) -> dict[str, Any]:
    cn_activity = _normalize_activity(cn_activity)
    return {
        "generated_at": _now_iso(),
        "mode": mode,
        "regions": {
            key: {
                "label": region.label,
                "domain": region.domain,
                "sso": f"https://sso.{region.domain}",
                "connectapi": f"https://connectapi.{region.domain}",
            }
            for key, region in REGIONS.items()
        },
        "endpoints": {
            "list": "/activitylist-service/activities/search/activities",
            "summary": "/activity-service/activity/{activityId}",
            "fit_download": "/download-service/files/activity/{activityId}",
            "upload": "/upload-service/upload",
        },
        "selection": {
            **_selection_view(cn_activity),
            "start_time_utc": _epoch_iso(cn_start),
        },
        "cn_activity": _activity_view(cn_activity),
        "available_fields": {
            "cn_activity": sorted(cn_activity.keys()),
        },
    }


# ---------------------------------------------------------------------------
# 单条验证主流程
# ---------------------------------------------------------------------------


def verify_one(
    cn: Garmin,
    intl: Garmin,
    cn_activity: dict[str, Any],
    *,
    paths: Paths,
    dry_run: bool = False,
    report_path: Path | None = None,
    dedupe_tolerance: int = DEDUPE_TOLERANCE_SECONDS,
    cn_tz: dt.tzinfo | None = None,
    intl_tz: dt.tzinfo | None = None,
) -> tuple[dict[str, Any], Path]:
    """验证一条活动。失败时抛错；成功/去重跳过/dry-run 时写报告。"""
    cn_activity = _normalize_activity(cn_activity)
    if cn_activity.get("activityId") in (None, ""):
        raise VerificationError("国区活动缺少 activityId，无法下载 FIT")
    time_info = _activity_time_info(cn_activity, cn_tz)
    cn_start = time_info["epoch"]
    if cn_start is None:
        raise VerificationError(
            "无法从国区活动解析开始时间（beginTimestamp/startTimeGMT/"
            "startTimeLocal/endTime-duration 均不可用）。请运行 "
            "`python garmin_bridge.py inspect --days 30 --limit 10 --details`。"
        )

    report = _report_payload(cn_activity, cn_start, "pending")
    report["selection"]["time_source"] = time_info["source"]
    report["selection"]["time_zone"] = time_info["timezone"]
    print(
        f"     选中: {cn_activity.get('activityName') or '(未命名)'} "
        f"({_type_key(cn_activity) or '?'}, id={cn_activity.get('activityId')})"
    )
    print(f"     开始(UTC): {_epoch_iso(cn_start)} ({time_info['source']})")

    # 上传前按开始时间去重
    matches, window = _find_duplicates(
        intl, cn_start, intl_tz, dedupe_tolerance
    )
    report["dedupe"] = _dedupe_view(matches, window, skipped=bool(matches))
    if matches:
        print(
            f"     去重: 国际区已有 id={matches[0]['activity_id']}，"
            f"开始时间差={matches[0]['delta_seconds']}s；跳过上传"
        )
        existing = _safe_detail(intl, matches[0]["activity_id"])
        existing = _normalize_activity(existing or matches[0]["activity"])
        report["mode"] = "dedupe-skip"
        report["intl_activity"] = _activity_view(existing)
        report["available_fields"]["intl_activity"] = sorted(existing.keys())
        report["comparison"] = build_comparisons(
            cn_activity,
            None,
            existing,
            cn_start_epoch=cn_start,
            intl_tz=intl_tz,
        )
        report["result"] = _summarize(report["comparison"])
        report["readback"] = {
            "attempted": False,
            "note": "国际区已存在同开始时间活动，未上传",
        }
        path = _write_report(report, report_path or _default_report_path(paths))
        return report, path

    print(f"     去重: 未发现同开始时间活动（±{dedupe_tolerance}s）")

    # 下载并解析 FIT
    fit_path, download_meta = _download_fit(
        cn, str(cn_activity.get("activityId")), paths
    )
    report["fit_download"] = download_meta
    fit_info = _redact_fit_info(load_fit_summary(fit_path))
    report["fit"] = fit_info
    report["available_fields"]["fit_session"] = sorted(
        fit_info.get("session", {}).keys()
    )
    report["available_fields"]["fit_file_id"] = sorted(
        fit_info.get("file_id", {}).keys()
    )

    fit_start = _fit_epoch(fit_info)
    if fit_start is None:
        raise VerificationError("FIT session 缺少 start_time，已停止上传")
    if abs(fit_start - cn_start) > 2:
        raise VerificationError(
            f"FIT 开始时间与国区摘要相差 {fit_start - cn_start:+.0f}s，"
            "已停止上传，避免错误去重。"
        )
    print(
        f"     FIT: {download_meta['fit_bytes']} bytes, "
        f"{fit_info['records']} records, {fit_info['laps']} laps, "
        f"start={_epoch_iso(fit_start)}"
    )

    if dry_run:
        report["mode"] = "dry-run"
        report["comparison"] = build_comparisons(
            cn_activity,
            fit_info,
            None,
            cn_start_epoch=cn_start,
            intl_tz=intl_tz,
            dry_run=True,
        )
        report["result"] = _summarize(report["comparison"], dry_run=True)
        report["upload"] = {"attempted": False, "note": "dry-run"}
        path = _write_report(report, report_path or _default_report_path(paths))
        return report, path

    # 上传一条
    try:
        upload_result = _upload_fit(intl, fit_path)
    except DuplicateUploadError as exc:
        # 409 时再按开始时间找一次，找到就按已有活动处理
        retry_matches, retry_window = _find_duplicates(
            intl, cn_start, intl_tz, dedupe_tolerance
        )
        if not retry_matches:
            raise VerificationError(
                f"{exc}；但按开始时间未找到国际区已有活动，请人工检查后再决定是否重传。"
            ) from exc
        existing = _safe_detail(intl, retry_matches[0]["activity_id"])
        existing = _normalize_activity(existing or retry_matches[0]["activity"])
        report["mode"] = "duplicate-409"
        report["dedupe"] = _dedupe_view(retry_matches, retry_window, skipped=True)
        report["intl_activity"] = _activity_view(existing)
        report["available_fields"]["intl_activity"] = sorted(existing.keys())
        report["upload"] = {"attempted": True, "duplicate": True, "error": str(exc)}
        report["comparison"] = build_comparisons(
            cn_activity,
            fit_info,
            existing,
            cn_start_epoch=cn_start,
            intl_tz=intl_tz,
        )
        report["result"] = _summarize(report["comparison"])
        path = _write_report(report, report_path or _default_report_path(paths))
        return report, path

    new_id = _upload_success_id(upload_result)
    failures = _upload_failure_messages(upload_result)
    if failures and not new_id:
        joined = "；".join(failures)
        if "duplicate" in joined.lower() or "already" in joined.lower():
            raise VerificationError(
                f"上传返回重复但未给出活动 ID：{joined}。为避免重复，已停止。"
            )
        raise VerificationError(f"上传返回失败：{joined}")
    if failures:
        print(
            f"[warn] 上传响应含失败信息，但存在成功记录: {'；'.join(failures)}",
            file=sys.stderr,
        )
    report["upload"] = {
        "attempted": True,
        "activity_id": new_id,
        "result": _sanitize_upload_result(upload_result),
    }
    print(f"     上传成功，响应活动 ID: {new_id or '(未返回，按开始时间回读)'}")
    _mark_intl_index_dirty(
        paths,
        cn_activity_id=str(cn_activity.get("activityId") or ""),
        intl_activity_id=str(new_id) if new_id is not None else None,
        start_epoch=cn_start,
    )

    intl_activity, polls = _wait_for_readback(
        intl, new_id, cn_start, intl_tz
    )
    report["readback"] = {
        "attempted": True,
        "found": intl_activity is not None,
        "polls": polls,
        "activity_id": str(intl_activity.get("activityId"))
        if intl_activity and intl_activity.get("activityId") is not None
        else None,
    }
    if intl_activity is None:
        report["mode"] = "uploaded-unconfirmed"
        report["comparison"] = []
        report["result"] = {
            "core": "NOT_CHECKED",
            "metadata": "NOT_CHECKED",
            "overall": "FAIL",
            "notes": [
                f"上传请求成功（响应 ID={new_id or '未知'}），但 "
                f"{READBACK_TIMEOUT_SECONDS}s 内未回读到活动。",
                "请先在 Garmin 国际区 App/网页确认；不要立即重复上传。",
                "报告保留了上传响应，便于排查；确认后重跑 verify 会按开始时间去重。",
            ],
        }
        path = _write_report(report, report_path or _default_report_path(paths))
        return report, path

    intl_activity = _normalize_activity(intl_activity)
    report["mode"] = "uploaded"
    report["intl_activity"] = _activity_view(intl_activity)
    report["available_fields"]["intl_activity"] = sorted(intl_activity.keys())
    report["comparison"] = build_comparisons(
        cn_activity,
        fit_info,
        intl_activity,
        cn_start_epoch=cn_start,
        intl_tz=intl_tz,
    )
    report["result"] = _summarize(report["comparison"])
    path = _write_report(report, report_path or _default_report_path(paths))
    return report, path


# ---------------------------------------------------------------------------
# M1 批量同步：SQLite 状态、窗口、重试
# ---------------------------------------------------------------------------

SYNC_SCHEMA = """
CREATE TABLE IF NOT EXISTS activity_sync (
    cn_activity_id TEXT PRIMARY KEY,
    intl_activity_id TEXT,
    start_time_utc INTEGER,
    start_time_gmt TEXT,
    start_time_local TEXT,
    activity_type TEXT,
    activity_name TEXT,
    distance_m REAL,
    duration_s REAL,
    avg_hr REAL,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    last_sync_at TEXT,
    last_report_path TEXT,
    first_seen_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_activity_sync_start
    ON activity_sync(start_time_utc);
CREATE INDEX IF NOT EXISTS idx_activity_sync_status
    ON activity_sync(status);
CREATE TABLE IF NOT EXISTS sync_runs (
    run_id TEXT PRIMARY KEY,
    mode TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    window_from TEXT,
    window_to TEXT,
    days INTEGER,
    requested_days INTEGER,
    activity_type TEXT,
    max_limit INTEGER,
    incremental INTEGER NOT NULL DEFAULT 0,
    dry_run INTEGER NOT NULL DEFAULT 0,
    full INTEGER,
    phase TEXT,
    progress_processed INTEGER NOT NULL DEFAULT 0,
    progress_total INTEGER NOT NULL DEFAULT 0,
    progress_current TEXT,
    progress_updated_at TEXT,
    candidates INTEGER NOT NULL DEFAULT 0,
    uploaded INTEGER NOT NULL DEFAULT 0,
    skipped INTEGER NOT NULL DEFAULT 0,
    failed INTEGER NOT NULL DEFAULT 0,
    unconfirmed INTEGER NOT NULL DEFAULT 0,
    would_upload INTEGER NOT NULL DEFAULT 0,
    retried INTEGER NOT NULL DEFAULT 0,
    stopped_reason TEXT,
    report_path TEXT
);
"""


def _open_sync_db(paths: Paths) -> sqlite3.Connection:
    _ensure_private_dir(paths.home)
    db_path = paths.sync_db
    if db_path.is_symlink():
        raise BridgeError(f"拒绝使用符号链接同步数据库: {db_path}")
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(str(db_path), timeout=30)
        conn.row_factory = sqlite3.Row
        conn.executescript(SYNC_SCHEMA)
        columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(sync_runs)")
        }
        if "full" not in columns:
            # 旧库补列；历史行保持 NULL，由 API 从报告 JSON 回填
            conn.execute("ALTER TABLE sync_runs ADD COLUMN full INTEGER")
        progress_columns = {
            "phase": "TEXT",
            "progress_processed": "INTEGER NOT NULL DEFAULT 0",
            "progress_total": "INTEGER NOT NULL DEFAULT 0",
            "progress_current": "TEXT",
            "progress_updated_at": "TEXT",
        }
        for name, ddl in progress_columns.items():
            if name not in columns:
                conn.execute(f"ALTER TABLE sync_runs ADD COLUMN {name} {ddl}")
        if "requested_days" not in columns:
            conn.execute(
                "ALTER TABLE sync_runs ADD COLUMN requested_days INTEGER"
            )
        conn.commit()
        with contextlib.suppress(OSError):
            os.chmod(db_path, 0o600)
        return conn
    except sqlite3.Error as exc:
        with contextlib.suppress(Exception):
            conn.close()
        raise BridgeError(f"无法打开同步数据库 {db_path}: {exc}") from exc


def _get_sync_row(
    conn: sqlite3.Connection, cn_activity_id: str
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM activity_sync WHERE cn_activity_id = ?",
        (cn_activity_id,),
    ).fetchone()


def _sync_db_counts(conn: sqlite3.Connection) -> dict[str, int]:
    return {
        str(row["status"]): int(row["cnt"])
        for row in conn.execute(
            "SELECT status, COUNT(*) AS cnt FROM activity_sync GROUP BY status"
        )
    }


def _sync_state_values(
    activity: dict[str, Any], start_epoch: int | None
) -> dict[str, Any]:
    return {
        "start_time_utc": start_epoch,
        "start_time_gmt": activity.get("startTimeGMT"),
        "start_time_local": activity.get("startTimeLocal"),
        "activity_type": _type_key(activity),
        "activity_name": activity.get("activityName"),
        "distance_m": _num(activity.get("distance")),
        "duration_s": _num(activity.get("duration")),
        "avg_hr": _num(activity.get("averageHR")),
    }


def _write_sync_state(
    conn: sqlite3.Connection,
    cn_activity_id: str,
    activity: dict[str, Any],
    *,
    status: str,
    attempts: int,
    intl_activity_id: str | None = None,
    error: str | None = None,
    report_path: str | None = None,
    start_epoch: int | None = None,
) -> None:
    now = _now_iso()
    values = _sync_state_values(activity, start_epoch)
    row = _get_sync_row(conn, cn_activity_id)
    if row is None:
        conn.execute(
            """
            INSERT INTO activity_sync (
                cn_activity_id, intl_activity_id, start_time_utc,
                start_time_gmt, start_time_local, activity_type, activity_name,
                distance_m, duration_s, avg_hr, status, attempts, last_error,
                last_sync_at, last_report_path, first_seen_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cn_activity_id,
                intl_activity_id,
                values["start_time_utc"],
                values["start_time_gmt"],
                values["start_time_local"],
                values["activity_type"],
                values["activity_name"],
                values["distance_m"],
                values["duration_s"],
                values["avg_hr"],
                status,
                attempts,
                error,
                now,
                report_path,
                now,
                now,
            ),
        )
    else:
        conn.execute(
            """
            UPDATE activity_sync SET
                intl_activity_id = COALESCE(?, intl_activity_id),
                start_time_utc = COALESCE(?, start_time_utc),
                start_time_gmt = COALESCE(?, start_time_gmt),
                start_time_local = COALESCE(?, start_time_local),
                activity_type = COALESCE(?, activity_type),
                activity_name = COALESCE(?, activity_name),
                distance_m = COALESCE(?, distance_m),
                duration_s = COALESCE(?, duration_s),
                avg_hr = COALESCE(?, avg_hr),
                status = ?,
                attempts = ?,
                last_error = ?,
                last_sync_at = ?,
                last_report_path = COALESCE(?, last_report_path),
                updated_at = ?
            WHERE cn_activity_id = ?
            """,
            (
                intl_activity_id,
                values["start_time_utc"],
                values["start_time_gmt"],
                values["start_time_local"],
                values["activity_type"],
                values["activity_name"],
                values["distance_m"],
                values["duration_s"],
                values["avg_hr"],
                status,
                attempts,
                error,
                now,
                report_path,
                now,
                cn_activity_id,
            ),
        )
    conn.commit()


def _start_sync_attempt(
    conn: sqlite3.Connection,
    cn_activity_id: str,
    activity: dict[str, Any],
    start_epoch: int | None,
) -> int:
    row = _get_sync_row(conn, cn_activity_id)
    attempts = (int(row["attempts"]) if row is not None else 0) + 1
    _write_sync_state(
        conn,
        cn_activity_id,
        activity,
        status="pending",
        attempts=attempts,
        error=None,
        start_epoch=start_epoch,
    )
    return attempts


def _reset_failed_attempts(
    conn: sqlite3.Connection, cn_activity_ids: list[str]
) -> None:
    if not cn_activity_ids:
        return
    placeholders = ",".join("?" for _ in cn_activity_ids)
    conn.execute(
        f"""
        UPDATE activity_sync SET attempts = 0
        WHERE status = 'failed' AND cn_activity_id IN ({placeholders})
        """,
        cn_activity_ids,
    )
    conn.commit()


def _last_completed_window_to(conn: sqlite3.Connection) -> str | None:
    row = conn.execute(
        """
        SELECT window_to FROM sync_runs
        WHERE dry_run = 0
          AND stopped_reason IS NULL
          AND finished_at IS NOT NULL
          AND window_to IS NOT NULL
        ORDER BY finished_at DESC
        LIMIT 1
        """
    ).fetchone()
    return str(row["window_to"]) if row and row["window_to"] else None


def _earliest_unfinished_start(conn: sqlite3.Connection) -> int | None:
    row = conn.execute(
        """
        SELECT MIN(start_time_utc) AS ts FROM activity_sync
        WHERE status IN ('failed', 'unconfirmed')
          AND start_time_utc IS NOT NULL
        """
    ).fetchone()
    return int(row["ts"]) if row and row["ts"] is not None else None


def _parse_date_arg(value: str, name: str) -> dt.date:
    try:
        return dt.date.fromisoformat(value)
    except ValueError as exc:
        raise UsageError(f"{name} 必须是 YYYY-MM-DD: {value}") from exc


def _resolve_sync_window(
    args: argparse.Namespace, conn: sqlite3.Connection
) -> tuple[dt.date, dt.date, bool]:
    today = dt.datetime.now().astimezone().date()
    full_from = today - dt.timedelta(days=max(args.days - 1, 0))

    if args.from_date or args.to_date:
        to_date = _parse_date_arg(args.to_date, "--to") if args.to_date else today
        from_date = (
            _parse_date_arg(args.from_date, "--from")
            if args.from_date
            else to_date - dt.timedelta(days=max(args.days - 1, 0))
        )
        if from_date > to_date:
            raise UsageError("--from 不能晚于 --to")
        return from_date, to_date, False

    from_date = full_from
    to_date = today
    incremental = False
    if not args.full:
        last_to = _last_completed_window_to(conn)
        if last_to:
            try:
                candidate = dt.date.fromisoformat(last_to) - dt.timedelta(days=1)
            except ValueError:
                candidate = full_from
            candidate = min(candidate, to_date)
            if candidate > from_date:
                from_date = candidate
                incremental = True

    # 有失败/未确认记录时，把增量窗口向前扩到最早失败点（仍受 --days 限制）
    earliest_failed = _earliest_unfinished_start(conn)
    if earliest_failed is not None:
        failed_date = dt.datetime.fromtimestamp(earliest_failed, UTC).date()
        if full_from <= failed_date < from_date:
            from_date = failed_date
            incremental = True
    return from_date, to_date, incremental


def _insert_sync_run(
    conn: sqlite3.Connection,
    run_id: str,
    args: argparse.Namespace,
    from_date: dt.date,
    to_date: dt.date,
    incremental: bool,
) -> None:
    conn.execute(
        """
        INSERT INTO sync_runs (
            run_id, mode, started_at, window_from, window_to, days,
            requested_days, activity_type, max_limit, incremental, dry_run, full,
            phase, progress_processed, progress_total, progress_current,
            progress_updated_at
        ) VALUES (?, 'sync', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'starting', 0, 0, NULL, ?)
        """,
        (
            run_id,
            _now_iso(),
            from_date.isoformat(),
            to_date.isoformat(),
            (to_date - from_date).days + 1,
            args.days,
            args.type_key,
            args.limit,
            1 if incremental else 0,
            1 if args.dry_run else 0,
            1 if args.full else 0,
            _now_iso(),
        ),
    )
    conn.commit()


def _update_sync_progress(
    conn: sqlite3.Connection,
    run_id: str,
    *,
    phase: str,
    processed: int,
    total: int,
    current: str | None,
    stats: dict[str, int],
) -> None:
    try:
        conn.execute(
            """
            UPDATE sync_runs SET
                phase = ?, progress_processed = ?, progress_total = ?,
                progress_current = ?, progress_updated_at = ?,
                candidates = ?, uploaded = ?, skipped = ?, failed = ?,
                unconfirmed = ?, would_upload = ?, retried = ?
            WHERE run_id = ?
            """,
            (
                phase,
                processed,
                total,
                current,
                _now_iso(),
                stats["candidates"],
                stats["uploaded"],
                stats["skipped"],
                stats["failed"],
                stats["unconfirmed"],
                stats["would_upload"],
                stats["retried"],
                run_id,
            ),
        )
        conn.commit()
    except sqlite3.Error as exc:
        with contextlib.suppress(Exception):
            conn.rollback()
        print(f"[warn] 更新同步进度失败: {exc}", file=sys.stderr)


def _finish_sync_run(
    conn: sqlite3.Connection,
    run_id: str,
    stats: dict[str, int],
    stopped_reason: str | None,
    report_path: str | None,
    processed: int,
) -> None:
    conn.execute(
        """
        UPDATE sync_runs SET
            finished_at = ?, phase = ?, progress_processed = ?,
            progress_total = ?, progress_current = NULL, progress_updated_at = ?,
            candidates = ?, uploaded = ?, skipped = ?,
            failed = ?, unconfirmed = ?, would_upload = ?, retried = ?,
            stopped_reason = ?, report_path = ?
        WHERE run_id = ?
        """,
        (
            _now_iso(),
            "stopped" if stopped_reason else "done",
            processed,
            stats["candidates"],
            _now_iso(),
            stats["candidates"],
            stats["uploaded"],
            stats["skipped"],
            stats["failed"],
            stats["unconfirmed"],
            stats["would_upload"],
            stats["retried"],
            stopped_reason,
            report_path,
            run_id,
        ),
    )
    conn.commit()


def _prepare_batch_activity(
    cn: Garmin, candidate: dict[str, Any], tz: dt.tzinfo | None
) -> tuple[dict[str, Any] | None, str | None]:
    base = _normalize_activity(candidate)
    if _activity_time_info(base, tz)["epoch"] is not None:
        return base, None
    detail = _safe_detail(cn, str(candidate.get("activityId") or ""))
    if detail:
        merged = _merge_activity(candidate, detail)
        if _activity_time_info(merged, tz)["epoch"] is not None:
            return merged, None
    return None, "缺少可解析的开始时间"


def _sync_result_from_report(
    report: dict[str, Any],
) -> tuple[str, str | None]:
    mode = report.get("mode")
    if mode in ("uploaded", "uploaded-verified"):
        readback = report.get("readback") or {}
        upload = report.get("upload") or {}
        intl_id = readback.get("activity_id") or upload.get("activity_id")
        return "uploaded", str(intl_id) if intl_id else None
    if mode in ("dedupe-skip", "duplicate-409"):
        matches = (report.get("dedupe") or {}).get("matches") or []
        intl_id = matches[0].get("activity_id") if matches else None
        return "skipped", str(intl_id) if intl_id else None
    if mode == "uploaded-unconfirmed":
        return "unconfirmed", None
    if mode == "dry-run":
        return "would_upload", None
    return "failed", None


def _ingest_after_sync(paths: Paths) -> None:
    """同步结束后刷新统一数据层；失败只告警，不影响同步结论。"""
    script = Path(__file__).with_name("garmin_data.py")
    if not script.exists():
        print("[warn] garmin_data.py 不存在，跳过数据层 ingest", file=sys.stderr)
        return
    try:
        proc = subprocess.run(
            [sys.executable, str(script), "ingest"],
            cwd=str(script.parent),
            capture_output=True,
            text=True,
            timeout=300,
            env={**os.environ, "GARMIN_BRIDGE_HOME": str(paths.home)},
        )
        if proc.returncode == 0:
            try:
                result = json.loads(proc.stdout or "{}")
                counts = result.get("counts") or {}
                print(
                    f"数据层 ingest: activities={counts.get('activities')} "
                    f"laps={counts.get('laps')} records={counts.get('records')} "
                    f"daily_metrics={counts.get('daily_metrics')}"
                )
            except json.JSONDecodeError:
                print("数据层 ingest: ok")
        else:
            print(
                f"[warn] 数据层 ingest 失败: {_short_error(Exception(proc.stderr or ''))}",
                file=sys.stderr,
            )
    except Exception as exc:
        print(f"[warn] 数据层 ingest 异常: {_short_error(exc)}", file=sys.stderr)


def _reconcile_after_sync(paths: Paths) -> None:
    """同步后补齐 dedupe-skip 未下载 FIT 的 CN 活动；只下载/ingest，不上传。"""
    script = Path(__file__).with_name("garmin_reconcile.py")
    if not script.exists():
        print("[warn] garmin_reconcile.py 不存在，跳过一致性补拉", file=sys.stderr)
        return
    try:
        proc = subprocess.run(
            [
                sys.executable,
                str(script),
                "auto",
                "--days",
                "365",
                "--limit",
                "20",
                "--remote-max-age-days",
                "7",
            ],
            cwd=str(script.parent),
            capture_output=True,
            text=True,
            timeout=900,
            env={**os.environ, "GARMIN_BRIDGE_HOME": str(paths.home)},
        )
        stdout = proc.stdout or ""
        try:
            payload = json.loads(stdout)
            report = payload.get("report") or {}
            backfill = payload.get("backfill") or {}
            remote = report.get("cn_remote") or {}
            print(
                "一致性: "
                f"local={(report.get('local') or {}).get('count')} "
                f"manifest={(report.get('cn_manifest') or {}).get('count')} "
                f"remote={remote.get('count')}"
                f"{' (stale)' if remote.get('stale') else ''} "
                f"missing_before={backfill.get('missing_count')} "
                f"downloaded={len(backfill.get('downloaded') or [])} "
                f"missing_after={backfill.get('missing_after')}"
            )
        except json.JSONDecodeError:
            for line in stdout.splitlines():
                print(f"一致性: {line}")
        for line in (proc.stderr or "").splitlines():
            print(f"[warn] 一致性: {line}", file=sys.stderr)
        if proc.returncode != 0:
            print(
                f"[warn] 一致性检查/补拉退出码 {proc.returncode}",
                file=sys.stderr,
            )
    except Exception as exc:
        print(f"[warn] 一致性检查/补拉异常: {_short_error(exc)}", file=sys.stderr)


def _cmd_sync_impl(args: argparse.Namespace, paths: Paths) -> int:
    if not 1 <= args.days <= 365:
        raise UsageError("--days 必须在 1..365 之间")
    if args.limit < 0 or args.limit > 1000:
        raise UsageError("--limit 必须在 0..1000 之间（0 表示不限制）")
    if not 0 <= args.delay <= 60:
        raise UsageError("--delay 必须在 0..60 秒之间")
    if not 0 <= args.retries <= 5:
        raise UsageError("--retries 必须在 0..5 之间")
    if not 1 <= args.max_attempts <= 10:
        raise UsageError("--max-attempts 必须在 1..10 之间")

    conn = _open_sync_db(paths)
    run_id = uuid.uuid4().hex[:12]
    started = _now_iso()
    report_path = (
        Path(args.report).expanduser()
        if args.report
        else paths.reports / f"sync-{dt.datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    )
    run_dir = report_path.parent / "sync" / run_id
    stats = {
        "candidates": 0,
        "uploaded": 0,
        "skipped": 0,
        "failed": 0,
        "unconfirmed": 0,
        "would_upload": 0,
        "retried": 0,
    }
    entries: list[dict[str, Any]] = []
    stop_reason: str | None = None
    stop_code = 0
    db_before = _sync_db_counts(conn)
    from_date: dt.date | None = None
    to_date: dt.date | None = None
    incremental = False

    try:
        from_date, to_date, incremental = _resolve_sync_window(args, conn)
        _insert_sync_run(conn, run_id, args, from_date, to_date, incremental)
        print(
            f"窗口: {from_date} .. {to_date} "
            f"(days={args.days}, incremental={incremental}, "
            f"full={args.full}, type={args.type_key or 'all'}, "
            f"limit={args.limit or 'all'})"
        )
        print(f"数据库: {paths.sync_db}")
        print(f"报告: {report_path}")
        print(f"模式: {'dry-run' if args.dry_run else '实际同步'}；"
              f"延迟 {args.delay}s；重试 {args.retries} 次；"
              f"最大尝试 {args.max_attempts} 次")

        print("[1/3] 恢复国区会话 ...")
        cn = _load_session(REGIONS["cn"], paths)
        _print_profile(REGIONS["cn"], cn)
        print("[2/3] 恢复国际区会话 ...")
        intl = _load_session(REGIONS["intl"], paths)
        _print_profile(REGIONS["intl"], intl)
        cn_tz = _account_tz(cn)
        intl_tz = _account_tz(intl)

        print("[3/3] 读取并处理国区活动 ...")
        activities = _activities_between(cn, from_date, to_date)
        if args.type_key:
            activities = [
                a for a in activities if _type_key(a) == args.type_key
            ]
        if args.limit:
            activities = activities[: args.limit]
        stats["candidates"] = len(activities)
        print(f"     候选 {len(activities)} 条")
        _update_sync_progress(
            conn,
            run_id,
            phase="processing",
            processed=0,
            total=len(activities),
            current=None,
            stats=stats,
        )

        if args.retry_failed and not args.dry_run:
            ids = [
                str(a.get("activityId"))
                for a in activities
                if a.get("activityId") is not None
            ]
            _reset_failed_attempts(conn, ids)
            print(f"     已重置 {len(ids)} 条候选的失败尝试次数")

        _ensure_private_dir(run_dir.parent)
        _ensure_private_dir(run_dir)

        for index, candidate in enumerate(activities, 1):
            cn_id = str(candidate.get("activityId") or "")
            _update_sync_progress(
                conn,
                run_id,
                phase="processing",
                processed=index - 1,
                total=len(activities),
                current=str(
                    candidate.get("activityName")
                    or candidate.get("activityType")
                    or cn_id
                    or ""
                )
                or None,
                stats=stats,
            )
            entry: dict[str, Any] = {
                "index": index,
                "cn_activity_id": cn_id or None,
                "name": candidate.get("activityName"),
                "type": _type_key(candidate),
                "start_time_utc": _epoch_iso(
                    _activity_time_info(
                        _normalize_activity(candidate), cn_tz
                    )["epoch"]
                ),
                "status": None,
                "intl_activity_id": None,
                "attempts": 0,
                "error": None,
                "reason": None,
                "report_path": None,
            }
            if not cn_id:
                stats["failed"] += 1
                entry.update(status="failed", error="缺少 activityId")
                entries.append(entry)
                print(f"[{index}/{len(activities)}] 缺少 activityId，跳过")
                continue

            row = _get_sync_row(conn, cn_id)
            if row is not None:
                entry["attempts"] = int(row["attempts"])
                if row["status"] == "uploaded" and row["intl_activity_id"]:
                    stats["skipped"] += 1
                    entry.update(
                        status="skipped",
                        intl_activity_id=row["intl_activity_id"],
                        reason="already_synced",
                    )
                    entries.append(entry)
                    print(
                        f"[{index}/{len(activities)}] {cn_id} 已在国际区 "
                        f"({row['intl_activity_id']})，跳过"
                    )
                    continue
                if row["status"] == "skipped":
                    stats["skipped"] += 1
                    entry.update(
                        status="skipped",
                        intl_activity_id=row["intl_activity_id"],
                        reason=row["last_error"] or "already_synced",
                    )
                    entries.append(entry)
                    print(
                        f"[{index}/{len(activities)}] {cn_id} 已标记跳过，跳过"
                    )
                    continue
                if (
                    row["status"] in ("failed", "unconfirmed")
                    and int(row["attempts"]) >= args.max_attempts
                    and not args.retry_failed
                ):
                    stats["skipped"] += 1
                    entry.update(
                        status="skipped",
                        intl_activity_id=row["intl_activity_id"],
                        reason="max_attempts",
                        error=row["last_error"],
                    )
                    entries.append(entry)
                    print(
                        f"[{index}/{len(activities)}] {cn_id} 已达最大尝试次数，跳过"
                    )
                    continue

            activity, prep_error = _prepare_batch_activity(
                cn, candidate, cn_tz
            )
            if activity is None:
                stats["skipped"] += 1
                entry.update(
                    status="skipped",
                    reason=prep_error,
                    error=prep_error,
                )
                if not args.dry_run:
                    _write_sync_state(
                        conn,
                        cn_id,
                        candidate,
                        status="skipped",
                        attempts=entry["attempts"],
                        error=prep_error,
                        start_epoch=None,
                    )
                entries.append(entry)
                print(
                    f"[{index}/{len(activities)}] {cn_id} {prep_error}，跳过"
                )
                if args.delay > 0 and index < len(activities):
                    time.sleep(args.delay)
                continue

            start_info = _activity_time_info(activity, cn_tz)
            start_epoch = start_info["epoch"]
            entry["start_time_utc"] = _epoch_iso(start_epoch)
            attempts_allowed = 1 + args.retries
            attempt_no = entry["attempts"]
            completed = False

            for attempt_index in range(attempts_allowed):
                if attempt_no >= args.max_attempts and not args.retry_failed:
                    break
                if not args.dry_run:
                    attempt_no = _start_sync_attempt(
                        conn, cn_id, activity, start_epoch
                    )
                else:
                    attempt_no += 1
                entry["attempts"] = attempt_no

                try:
                    report, written = verify_one(
                        cn,
                        intl,
                        activity,
                        paths=paths,
                        dry_run=args.dry_run,
                        report_path=run_dir / f"{cn_id}.json",
                        dedupe_tolerance=DEDUPE_TOLERANCE_SECONDS,
                        cn_tz=cn_tz,
                        intl_tz=intl_tz,
                    )
                    status, intl_id = _sync_result_from_report(report)
                    state_error = None
                    if status == "unconfirmed":
                        state_error = (
                            "；".join(
                                (report.get("result") or {}).get("notes") or []
                            )
                            or "上传后回读超时"
                        )
                    elif status == "failed":
                        state_error = "未知的验证结果"
                    entry.update(
                        status=status,
                        intl_activity_id=intl_id,
                        error=state_error,
                        report_path=str(written),
                    )
                    if args.dry_run:
                        if status == "would_upload":
                            stats["would_upload"] += 1
                            label = "待上传"
                        elif status == "skipped":
                            stats["skipped"] += 1
                            label = "跳过"
                        else:
                            stats["failed"] += 1
                            label = "失败"
                    else:
                        _write_sync_state(
                            conn,
                            cn_id,
                            activity,
                            status=status,
                            attempts=attempt_no,
                            intl_activity_id=intl_id,
                            error=state_error,
                            report_path=str(written),
                            start_epoch=start_epoch,
                        )
                        if status == "uploaded":
                            stats["uploaded"] += 1
                            label = "上传"
                        elif status == "skipped":
                            stats["skipped"] += 1
                            label = "跳过"
                        elif status == "unconfirmed":
                            stats["unconfirmed"] += 1
                            label = "未确认"
                        else:
                            stats["failed"] += 1
                            label = "失败"
                    completed = True
                    print(
                        f"[{index}/{len(activities)}] {cn_id} "
                        f"{entry['type'] or '?'} -> {label}"
                        + (
                            f" intl={entry['intl_activity_id']}"
                            if entry.get("intl_activity_id")
                            else ""
                        )
                        + f" attempts={attempt_no}"
                    )
                    break
                except (AuthError, RateLimitError) as exc:
                    error = _short_error(exc)
                    if not args.dry_run:
                        _write_sync_state(
                            conn,
                            cn_id,
                            activity,
                            status="failed",
                            attempts=attempt_no,
                            error=error,
                            start_epoch=start_epoch,
                        )
                    stats["failed"] += 1
                    entry.update(
                        status="failed", error=error, attempts=attempt_no
                    )
                    stop_reason = f"{type(exc).__name__}: {error}"
                    stop_code = 4 if isinstance(exc, RateLimitError) else 3
                    print(
                        f"[{index}/{len(activities)}] {cn_id} 触发风控/认证错误，"
                        "立即停止: " + error
                    )
                    break
                except Exception as exc:
                    error = _short_error(exc)
                    if not args.dry_run:
                        _write_sync_state(
                            conn,
                            cn_id,
                            activity,
                            status="failed",
                            attempts=attempt_no,
                            error=error,
                            start_epoch=start_epoch,
                        )
                    entry.update(
                        status="failed", error=error, attempts=attempt_no
                    )
                    if (
                        attempt_index + 1 < attempts_allowed
                        and attempt_no < args.max_attempts
                    ):
                        stats["retried"] += 1
                        print(
                            f"[{index}/{len(activities)}] {cn_id} 失败，"
                            f"{args.delay}s 后重试: {error}"
                        )
                        if args.delay > 0:
                            time.sleep(args.delay)
                        continue
                    stats["failed"] += 1
                    print(
                        f"[{index}/{len(activities)}] {cn_id} 失败: {error}"
                    )
                    break

            if not completed and entry.get("status") != "failed":
                if entry.get("attempts", 0) >= args.max_attempts:
                    stats["skipped"] += 1
                    entry.update(status="skipped", reason="max_attempts")
                    print(
                        f"[{index}/{len(activities)}] {cn_id} "
                        "已达最大尝试次数，跳过"
                    )
            entries.append(entry)
            if stop_reason:
                break
            if args.delay > 0 and index < len(activities):
                time.sleep(args.delay)

    except UsageError:
        raise
    except (AuthError, RateLimitError) as exc:
        stop_reason = f"{type(exc).__name__}: {_short_error(exc)}"
        stop_code = 4 if isinstance(exc, RateLimitError) else 3
        print(f"批量同步停止: {stop_reason}", file=sys.stderr)
    except Exception as exc:
        stop_reason = f"{type(exc).__name__}: {_short_error(exc)}"
        stop_code = 1
        print(f"批量同步异常停止: {stop_reason}", file=sys.stderr)
    finally:
        db_after = _sync_db_counts(conn)
        report = {
            "generated_at": _now_iso(),
            "mode": "sync",
            "run_id": run_id,
            "dry_run": bool(args.dry_run),
            "window": {
                "from": from_date.isoformat() if from_date else None,
                "to": to_date.isoformat() if to_date else None,
                "days": args.days,
                "incremental": incremental,
                "full": bool(args.full),
                "type": args.type_key,
                "limit": args.limit,
            },
            "db_path": str(paths.sync_db),
            "report_path": str(report_path),
            "delay_s": args.delay,
            "retries": args.retries,
            "max_attempts": args.max_attempts,
            "retry_failed": bool(args.retry_failed),
            "started_at": started,
            "finished_at": _now_iso(),
            "stats": stats,
            "stop": (
                {"code": stop_code, "reason": stop_reason}
                if stop_reason
                else None
            ),
            "db_counts_before": db_before,
            "db_counts_after": db_after,
            "activities": entries,
        }
        written: Path | None = None
        try:
            written = _write_report(report, report_path)
            _finish_sync_run(
                conn, run_id, stats, stop_reason, str(written), len(entries)
            )
        except Exception as exc:
            print(f"写入批量报告/运行记录失败: {exc}", file=sys.stderr)
        conn.close()

        print("\n=== 批量同步统计 ===")
        print(
            f"候选 {stats['candidates']} | 上传 {stats['uploaded']} | "
            f"跳过 {stats['skipped']} | 失败 {stats['failed']} | "
            f"未确认 {stats['unconfirmed']} | 重试 {stats['retried']}"
            + (
                f" | 待上传 {stats['would_upload']}"
                if args.dry_run
                else ""
            )
        )
        if stop_reason:
            print(f"停止原因: {stop_reason}")
        failed_entries = [
            e for e in entries if e.get("status") == "failed"
        ]
        if failed_entries:
            print("失败明细:")
            for item in failed_entries[:10]:
                print(
                    f"  - {item.get('cn_activity_id')}: "
                    f"{item.get('error') or '未知错误'}"
                )
        print(f"报告: {written or report_path}")
        print(f"数据库: {paths.sync_db}")

    if not args.dry_run:
        _ingest_after_sync(paths)
        if not stop_code:
            _reconcile_after_sync(paths)

    if stop_code:
        return stop_code
    return 1 if stats["failed"] or stats["unconfirmed"] else 0


def cmd_bidir_plan(args: argparse.Namespace, paths: Paths) -> int:
    """双向同步只读 dry-run：只生成计划，不写入任何一边。"""
    if not 1 <= args.days <= 365:
        raise UsageError("--days 必须在 1..365 之间")
    today = dt.datetime.now().astimezone().date()
    if args.from_date or args.to_date:
        to_date = _parse_date_arg(args.to_date, "--to") if args.to_date else today
        from_date = (
            _parse_date_arg(args.from_date, "--from")
            if args.from_date
            else to_date - dt.timedelta(days=max(args.days - 1, 0))
        )
    else:
        to_date = today
        from_date = to_date - dt.timedelta(days=max(args.days - 1, 0))
    if from_date > to_date:
        raise UsageError("--from 不能晚于 --to")

    print(f"[1/3] 恢复国区会话；窗口 {from_date} .. {to_date}")
    cn = _load_session(REGIONS["cn"], paths)
    print("[2/3] 恢复国际区会话")
    intl = _load_session(REGIONS["intl"], paths)
    cn_tz = _account_tz(cn)
    intl_tz = _account_tz(intl)

    print("[3/3] 只读扫描两边活动并生成计划")
    cn_activities = _activities_between(cn, from_date, to_date)
    intl_activities = _activities_between(intl, from_date, to_date)
    if args.type_key:
        cn_activities = [
            a for a in cn_activities if _type_key(a) == args.type_key
        ]
        intl_activities = [
            a for a in intl_activities if _type_key(a) == args.type_key
        ]

    intl_index: list[dict[str, Any]] = []
    for activity in intl_activities:
        start = _activity_epoch(activity, intl_tz)
        if start is None:
            continue
        intl_index.append(
            {
                "activity": activity,
                "start": start,
                "used": False,
            }
        )

    entries: list[dict[str, Any]] = []
    counts = {
        "link": 0,
        "conflict": 0,
        "would_upload_cn_to_intl": 0,
        "would_upload_intl_to_cn": 0,
        "missing_cn_time": 0,
    }

    for cn_activity in cn_activities:
        cn_start = _activity_epoch(cn_activity, cn_tz)
        base = {
            "cn_activity_id": str(cn_activity.get("activityId") or ""),
            "cn_name": cn_activity.get("activityName"),
            "cn_type": _type_key(cn_activity),
            "cn_start_utc": _epoch_iso(cn_start),
            "intl_activity_id": None,
            "intl_name": None,
            "intl_start_utc": None,
            "delta_seconds": None,
            "decision": None,
            "reason": None,
        }
        if cn_start is None:
            counts["missing_cn_time"] += 1
            base["decision"] = "skip"
            base["reason"] = "国区缺少开始时间"
            entries.append(base)
            continue
        candidates = [
            item
            for item in intl_index
            if not item["used"]
            and abs(item["start"] - cn_start) <= DEDUPE_TOLERANCE_SECONDS
        ]
        if not candidates:
            counts["would_upload_cn_to_intl"] += 1
            base["decision"] = "would_upload_cn_to_intl"
            entries.append(base)
            continue
        match = min(candidates, key=lambda item: abs(item["start"] - cn_start))
        match["used"] = True
        intl_activity = match["activity"]
        base["intl_activity_id"] = str(intl_activity.get("activityId") or "")
        base["intl_name"] = intl_activity.get("activityName")
        base["intl_start_utc"] = _epoch_iso(match["start"])
        base["delta_seconds"] = int(match["start"] - cn_start)
        cn_distance = _num(cn_activity.get("distance"))
        intl_distance = _num(intl_activity.get("distance"))
        cn_duration = _num(cn_activity.get("duration"))
        intl_duration = _num(intl_activity.get("duration"))
        distance_tol = max(10.0, abs(cn_distance) * 0.005) if cn_distance else 10.0
        distance_ok = (
            cn_distance is not None
            and intl_distance is not None
            and abs(intl_distance - cn_distance) <= distance_tol
        )
        duration_ok = (
            cn_duration is not None
            and intl_duration is not None
            and abs(intl_duration - cn_duration) <= 2.0
        )
        if distance_ok and duration_ok:
            counts["link"] += 1
            base["decision"] = "link"
            base["reason"] = "开始时间匹配且距离/时长在容差内"
        else:
            counts["conflict"] += 1
            base["decision"] = "conflict"
            base["reason"] = (
                f"距离差={None if cn_distance is None or intl_distance is None else round(intl_distance-cn_distance,1)}m；"
                f"时长差={None if cn_duration is None or intl_duration is None else round(intl_duration-cn_duration,1)}s"
            )
        entries.append(base)

    for item in intl_index:
        if item["used"]:
            continue
        activity = item["activity"]
        counts["would_upload_intl_to_cn"] += 1
        entries.append(
            {
                "cn_activity_id": None,
                "cn_name": None,
                "cn_type": None,
                "cn_start_utc": None,
                "intl_activity_id": str(activity.get("activityId") or ""),
                "intl_name": activity.get("activityName"),
                "intl_start_utc": _epoch_iso(item["start"]),
                "delta_seconds": None,
                "decision": "would_upload_intl_to_cn",
                "reason": "国际区独有",
            }
        )

    report = {
        "generated_at": _now_iso(),
        "mode": "bidir-plan-dry-run",
        "window": {
            "from": from_date.isoformat(),
            "to": to_date.isoformat(),
            "days": args.days,
            "type": args.type_key,
        },
        "counts": counts,
        "entries": entries,
        "note": "只读计划；没有上传、删除或写入活动。反向写入未启用。",
    }
    report_path = (
        Path(args.report).expanduser()
        if args.report
        else paths.reports / f"bidir-plan-{dt.datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    )
    written = _write_report(report, report_path)
    print(
        "计划: "
        f"link={counts['link']} conflict={counts['conflict']} "
        f"CN->INTL={counts['would_upload_cn_to_intl']} "
        f"INTL->CN={counts['would_upload_intl_to_cn']} "
        f"缺时间={counts['missing_cn_time']}"
    )
    print(f"报告: {written}")
    return 0


def _artifact_path(paths: Paths, activity_id: str) -> Path:
    safe_id = re.sub(r"[^0-9A-Za-z_-]", "_", str(activity_id))
    return paths.artifacts / f"cn-{safe_id}.fit"


def cmd_ingest_recent(args: argparse.Namespace, paths: Paths) -> int:
    """只读国区最近活动并刷新本地数据层，不登录国际区、不上传。"""
    days = max(1, min(int(args.days), 7))
    _ensure_private_dir(paths.home)
    lock_path = paths.home / "sync.lock"
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("另一个 sync/刷新任务正在运行", file=sys.stderr)
            return 6
        today = dt.datetime.now().astimezone().date()
        start = today - dt.timedelta(days=days - 1)
        result: dict[str, Any] = {
            "status": "ok",
            "days": days,
            "window_from": start.isoformat(),
            "window_to": today.isoformat(),
            "listed": 0,
            "downloaded": 0,
            "existing": 0,
            "errors": [],
            "ingest": None,
        }
        cn = _load_session(REGIONS["cn"], paths)
        activities = _activities_between(cn, start, today)
        result["listed"] = len(activities)
        ingest_ids: list[str] = []
        for activity in activities:
            activity_id = str(activity.get("activityId") or "")
            if not activity_id:
                result["errors"].append("缺少 activityId")
                continue
            ingest_ids.append(activity_id)
            artifact = _artifact_path(paths, activity_id)
            if artifact.exists() and artifact.stat().st_size > 0:
                result["existing"] += 1
                continue
            try:
                _download_fit(cn, activity_id, paths)
                result["downloaded"] += 1
            except (AuthError, RateLimitError):
                raise
            except Exception as exc:
                result["errors"].append(f"{activity_id}: {_short_error(exc)}")
        script = Path(__file__).with_name("garmin_data.py")
        if ingest_ids:
            cmd = [sys.executable, str(script), "ingest"]
            for activity_id in ingest_ids:
                cmd.extend(["--cn-id", activity_id])
            try:
                proc = subprocess.run(
                    cmd,
                    cwd=str(script.parent),
                    capture_output=True,
                    text=True,
                    timeout=300,
                    env={**os.environ, "GARMIN_BRIDGE_HOME": str(paths.home)},
                )
            except subprocess.TimeoutExpired as exc:
                raise BridgeError("数据层 ingest 超时") from exc
            if proc.returncode != 0:
                result["status"] = "partial"
                result["errors"].append("数据层 ingest 失败")
            else:
                with contextlib.suppress(json.JSONDecodeError):
                    result["ingest"] = json.loads(proc.stdout or "{}")
        else:
            result["ingest"] = {"skipped": "no activities in window"}
        if result["errors"]:
            result["status"] = "partial"
        if getattr(args, "json", False):
            print(json.dumps(result, ensure_ascii=False))
        else:
            print(
                f"国区最近 {days} 天: 列出 {result['listed']}，"
                f"新下载 {result['downloaded']}，已存在 {result['existing']}"
            )
            if result["ingest"]:
                print(f"数据层: {json.dumps(result['ingest'], ensure_ascii=False)}")
            for item in result["errors"]:
                print(f"- {item}", file=sys.stderr)
        return 0
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def cmd_sync(args: argparse.Namespace, paths: Paths) -> int:
    """单实例锁：手动 sync、API 触发和 launchd 服务共用。"""
    _ensure_private_dir(paths.home)
    lock_path = paths.home / "sync.lock"
    if lock_path.is_symlink():
        raise BridgeError(f"拒绝使用符号链接锁文件: {lock_path}")
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            os.chmod(lock_path, 0o600)
        except OSError:
            pass
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("另一个 sync 正在运行，本次跳过（单实例锁）。", file=sys.stderr)
            return 6
        try:
            return _cmd_sync_impl(args, paths)
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


# ---------------------------------------------------------------------------
# CLI 命令
# ---------------------------------------------------------------------------

def cmd_login(args: argparse.Namespace, paths: Paths) -> int:
    region = REGIONS[args.region]
    token_path = paths.token(region.key)
    _ensure_private_dir(paths.home)
    if token_path.is_symlink():
        raise AuthError(f"token 路径是符号链接，拒绝使用/写入: {token_path}")
    if token_path.exists() and token_path.is_dir():
        raise UsageError(
            f"token 路径是目录（可能是旧版 garth tokenstore）: {token_path}。"
            "请先移走该目录，或换一个 --token-dir。"
        )

    if token_path.exists() and not args.force:
        try:
            client = _load_session(region, paths)
            _print_profile(region, client)
            print("[ok] 已有 token 仍然有效，无需重新登录。使用 --force 可强制重登。")
            print(f"     token: {token_path} (0600)")
            return 0
        except BridgeError as exc:
            print(f"[warn] 已有 token 不可用: {exc}", file=sys.stderr)
            print(
                "[info] 为避免连续登录触发风控，本次不自动重登；"
                "确认后使用 --force 再登录一次。",
                file=sys.stderr,
            )
            raise

    print(f"登录 {region.label}（{region.domain}）")
    email = input(f"{region.label} Garmin 邮箱/手机号: ").strip()
    if not email:
        raise UsageError("邮箱/手机号不能为空")
    password = getpass.getpass(f"{region.label} Garmin 密码（输入不回显）: ")
    if not password:
        raise UsageError("密码不能为空")

    client = _new_client(region, email, password)
    try:
        client.login()
    except Exception as exc:
        raise _friendly_error(exc, f"{region.label}登录") from exc

    if token_path.is_symlink():
        raise AuthError(f"token 路径是符号链接，拒绝写入: {token_path}")
    try:
        client.client.dump(str(token_path))
    except Exception as exc:
        raise BridgeError(f"登录成功但 token 写入失败: {exc}") from exc
    _harden_file(token_path)
    _print_profile(region, client)
    print(f"[ok] token 已写入: {token_path} (0600)")
    return 0


def cmd_list(args: argparse.Namespace, paths: Paths) -> int:
    if not 1 <= args.days <= 365:
        raise UsageError("--days 必须在 1..365 之间")
    region = REGIONS[args.region]
    client = _load_session(region, paths)
    if not args.json:
        _print_profile(region, client)
    activities = _recent_activities(client, args.days)
    if args.type_key:
        activities = [a for a in activities if _type_key(a) == args.type_key]
    if args.json:
        print(
            json.dumps(
                {
                    "region": region.key,
                    "days": args.days,
                    "count": len(activities),
                    "activities": [
                        {
                            **_selection_view(activity),
                            "average_hr": _num(activity.get("averageHR")),
                            "max_hr": _num(activity.get("maxHR")),
                        }
                        for activity in activities
                    ],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    print(f"\n{region.label}最近 {args.days} 天活动（{len(activities)} 条）")
    if not activities:
        print("没有活动。")
        return 0
    print(
        f"{'#':>3}  {'开始时间(本地)':<20} {'类型':<14} "
        f"{'距离':>10} {'时长':>9} {'均心率':>7}  名称 / ID"
    )
    for index, activity in enumerate(activities, 1):
        avg_hr = _num(activity.get("averageHR"))
        print(
            f"{index:>3}  {str(activity.get('startTimeLocal') or '-'):<20} "
            f"{(_type_key(activity) or '?'):<14} "
            f"{_fmt_distance(activity.get('distance')):>10} "
            f"{_fmt_seconds(activity.get('duration')):>9} "
            f"{(str(int(avg_hr)) + ' bpm') if avg_hr is not None else '-':>7}  "
            f"{activity.get('activityName') or '(未命名)'} / {activity.get('activityId')}"
        )
    return 0


def _is_time_key(key: str) -> bool:
    lowered = key.lower()
    return any(hint in lowered for hint in _TIME_KEY_HINTS)


def _is_sensitive_key(key: str) -> bool:
    lowered = key.lower()
    return any(hint in lowered for hint in _SENSITIVE_KEY_HINTS)


def _print_field_shape(activity: dict[str, Any], prefix: str = "") -> None:
    """打印键名/类型；只对非敏感时间字段打印值。"""
    for key in sorted(activity):
        value = activity[key]
        path = f"{prefix}{key}"
        if isinstance(value, dict):
            print(f"    {path}: dict({len(value)} keys)")
            for subkey in sorted(value):
                subvalue = value[subkey]
                if _is_time_key(subkey) and not _is_sensitive_key(subkey):
                    print(
                        f"      {path}.{subkey}: {type(subvalue).__name__} "
                        f"= {subvalue!r}"
                    )
        elif isinstance(value, list):
            print(f"    {path}: list({len(value)})")
        elif _is_time_key(key) and not _is_sensitive_key(key):
            print(f"    {path}: {type(value).__name__} = {value!r}")
        else:
            print(f"    {path}: {type(value).__name__}")


def cmd_inspect(args: argparse.Namespace, paths: Paths) -> int:
    if not 1 <= args.days <= 365:
        raise UsageError("--days 必须在 1..365 之间")
    if not 1 <= args.limit <= 50:
        raise UsageError("--limit 必须在 1..50 之间")
    region = REGIONS[args.region]
    client = _load_session(region, paths)
    _print_profile(region, client)
    tz = _account_tz(client)

    if args.activity_id:
        raw = _safe_detail(client, str(args.activity_id))
        if not raw:
            raise VerificationError(f"国区 activityId={args.activity_id} 未找到")
        candidates = [raw]
        print(f"\n单条诊断: activityId={args.activity_id}")
    else:
        all_activities = _recent_activities(client, args.days)
        if args.type_key:
            all_activities = [
                a for a in all_activities if _type_key(a) == args.type_key
            ]
        candidates = all_activities[: args.limit]
        print(
            f"\n候选诊断: 共 {len(all_activities)} 条，显示前 {len(candidates)} 条"
            f"（时区: {tz or '未获取'}）"
        )

    with_time = 0
    without_time: list[str] = []
    for index, raw in enumerate(candidates, 1):
        activity_id = str(raw.get("activityId") or "")
        print(
            f"\n[{index}] id={activity_id} "
            f"name={raw.get('activityName') or '(未命名)'} "
            f"type={_type_key(raw) or '?'}"
        )
        base = _normalize_activity(raw)
        info = _activity_time_info(base, tz)
        print(
            f"  list keys={len(raw)} "
            f"shape={'summaryDTO' if 'summaryDTO' in raw else 'flat'}"
        )
        _print_field_shape(base)

        detail = None
        if args.details or info["epoch"] is None:
            detail = _safe_detail(client, activity_id)
            if detail:
                merged = _merge_activity(raw, detail)
                detail_info = _activity_time_info(merged, tz)
                print(
                    f"  detail keys={len(detail)} "
                    f"summaryDTO={'yes' if 'summaryDTO' in detail else 'no'}"
                )
                _print_field_shape(detail, prefix="detail.")
                print(
                    f"  detail time: epoch={detail_info['epoch']} "
                    f"source={detail_info['source']} "
                    f"tz={detail_info['timezone']}"
                )
                if detail_info["epoch"] is not None:
                    info = detail_info

        print(
            f"  => time: epoch={info['epoch']} source={info['source']} "
            f"tz={info['timezone']}"
        )
        if info["epoch"] is None:
            without_time.append(activity_id or "?")
            print("  => 缺开始时间，verify 会跳过")
        else:
            with_time += 1
            print("  => 可用于 verify")

    print(
        f"\n汇总: with_time={with_time}, without_time={len(without_time)}"
    )
    if without_time:
        print("缺时间并会被跳过: " + ", ".join(without_time))
    print("提示: 本命令只读，不下载 FIT、不上传、不会打印 GPS 轨迹或设备序列号。")
    return 0


def _select_activity(
    cn: Garmin,
    activities: list[dict[str, Any]],
    activity_id: str | None,
    type_key: str | None,
    tz: dt.tzinfo | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """返回 (选中的活动, 被跳过的活动)；没有可解析开始时间的活动会被跳过。"""
    if activity_id:
        try:
            raw = cn.get_activity(str(activity_id))
        except Exception as exc:
            raise _friendly_error(exc, f"读取国区活动 {activity_id}") from exc
        if not raw:
            raise VerificationError(f"国区 activityId={activity_id} 未找到")
        activity = _normalize_activity(raw)
        info = _activity_time_info(activity, tz)
        if info["epoch"] is None:
            raise VerificationError(
                f"指定活动 {activity_id} 缺少可解析的开始时间。"
                f"运行 `python garmin_bridge.py inspect --activity-id {activity_id} --details` "
                "查看时间字段。"
            )
        return activity, []

    if type_key:
        activities = [a for a in activities if _type_key(a) == type_key]
    if not activities:
        raise VerificationError(
            f"最近的活动列表为空"
            f"{'（类型过滤: ' + type_key + '）' if type_key else ''}。"
        )

    skipped: list[dict[str, Any]] = []
    for candidate in activities:
        base = _normalize_activity(candidate)
        info = _activity_time_info(base, tz)
        detail: dict[str, Any] | None = None
        if info["epoch"] is None:
            # 列表项缺时间：回退到详情（详情字段通常在 summaryDTO 下）
            detail = _safe_detail(cn, str(candidate.get("activityId") or ""))
            if detail:
                base = _merge_activity(candidate, detail)
                info = _activity_time_info(base, tz)
        if info["epoch"] is None:
            skipped.append(
                {
                    "activity_id": str(candidate.get("activityId") or ""),
                    "name": candidate.get("activityName"),
                    "type": _type_key(candidate),
                    "reason": "缺少可解析的开始时间",
                }
            )
            continue
        if detail is None:
            # 时间来自列表项；仍合并一次详情，补充设备/字段，但保留列表时间
            detail = _safe_detail(cn, str(candidate.get("activityId") or ""))
            if detail:
                base = _merge_activity(candidate, detail)
        return base, skipped

    skipped_ids = ", ".join(item["activity_id"] for item in skipped) or "无"
    raise VerificationError(
        f"最近 {len(activities)} 条候选都无法解析开始时间（已跳过 id: {skipped_ids}）。"
        "请运行 `python garmin_bridge.py inspect --days 30 --limit 10 --details` 查看字段。"
    )


def cmd_verify(args: argparse.Namespace, paths: Paths) -> int:
    if not 1 <= args.days <= 365:
        raise UsageError("--days 必须在 1..365 之间")
    if not 0 <= args.dedupe_tolerance <= 3600:
        raise UsageError("--dedupe-tolerance 必须在 0..3600 秒之间")

    print("[1/5] 恢复国区会话 ...")
    cn = _load_session(REGIONS["cn"], paths)
    _print_profile(REGIONS["cn"], cn)
    print("[2/5] 恢复国际区会话 ...")
    intl = _load_session(REGIONS["intl"], paths)
    _print_profile(REGIONS["intl"], intl)

    print(f"[3/5] 读取国区最近 {args.days} 天活动 ...")
    activities = _recent_activities(cn, args.days)
    if args.type_key:
        activities = [a for a in activities if _type_key(a) == args.type_key]
    print(f"     共 {len(activities)} 条")
    cn_tz = _account_tz(cn)
    intl_tz = _account_tz(intl)
    selected, skipped = _select_activity(
        cn, activities, args.activity_id, args.type_key, cn_tz
    )
    if skipped:
        skipped_ids = ", ".join(item["activity_id"] for item in skipped)
        print(
            f"     跳过 {len(skipped)} 条缺少开始时间的活动: {skipped_ids}",
            file=sys.stderr,
        )

    report_path = (
        Path(args.report).expanduser() if args.report else _default_report_path(paths)
    )
    step = "跳过上传" if args.dry_run else "上传 / 回读"
    print(f"[4/5] 单条验证：去重 / 下载 FIT / {step} ...")
    report, written = verify_one(
        cn,
        intl,
        selected,
        paths=paths,
        dry_run=args.dry_run,
        report_path=report_path,
        dedupe_tolerance=args.dedupe_tolerance,
        cn_tz=cn_tz,
        intl_tz=intl_tz,
    )
    print("[5/5] 汇总")
    _print_report(report)
    print(f"\n报告: {written} (0600)")
    return 0 if report["result"]["overall"] in ("PASS", "WARN", "DRY-RUN") else 1


def cmd_doctor(args: argparse.Namespace, paths: Paths) -> int:
    print("garmin-bridge doctor（不联网、不读取 token 内容）")
    print(f"Python:        {sys.version.split()[0]} ({sys.executable})")
    print(f"garminconnect: {_pkg_version('garminconnect')}")
    print(f"fitdecode:     {_pkg_version('fitdecode')}")
    print(f"home:          {paths.home}")
    if paths.home.exists():
        st = paths.home.stat()
        print(f"  dir mode:   {stat_module.filemode(st.st_mode)}")
        if st.st_mode & 0o077:
            print("  [warn] 目录权限过宽，login 时会收紧为 0700")
    for key, region in REGIONS.items():
        token_path = paths.token(key)
        print(f"  {key:>4} token: {token_path}")
        if not token_path.exists():
            print("       缺失（请运行 login --region " + key + "）")
            continue
        if token_path.is_symlink():
            print("       符号链接，拒绝使用")
            continue
        if not token_path.is_file():
            print("       不是普通文件，拒绝使用")
            continue
        st = token_path.stat()
        print(
            f"       {stat_module.filemode(st.st_mode)} "
            f"{st.st_size} bytes"
        )
        if st.st_mode & 0o077:
            print("       [warn] 权限过宽，verify 时会收紧为 0600")
    print("endpoints:")
    for key, region in REGIONS.items():
        print(
            f"  {key:>4}: sso=https://sso.{region.domain} "
            f"connectapi=https://connectapi.{region.domain}"
        )
    return 0


def _print_report(report: dict[str, Any]) -> None:
    result = report.get("result") or {}
    print("\n=== 验证结果 ===")
    print(f"模式: {report.get('mode')}")
    dedupe = report.get("dedupe") or {}
    if dedupe:
        print(
            f"去重: 窗口 {dedupe.get('checked_window')}，"
            f"命中 {dedupe.get('match_count', 0)} 条，"
            f"跳过上传={dedupe.get('skipped_upload')}"
        )
        for match in dedupe.get("matches") or []:
            print(
                f"      已有活动 id={match['activity_id']} "
                f"开始时间差={match['delta_seconds']}s "
                f"name={match.get('name')}"
            )
    upload = report.get("upload") or {}
    if upload.get("attempted"):
        print(
            f"上传: 响应活动 ID={upload.get('activity_id') or '-'} "
            f"duplicate={bool(upload.get('duplicate'))}"
        )
    readback = report.get("readback") or {}
    if readback.get("attempted"):
        print(
            f"回读: id={readback.get('activity_id') or '-'} "
            f"轮询={readback.get('polls')}"
        )
    rows = report.get("comparison") or []
    if rows:
        print("\n字段比对:")
        print(
            f"{'字段':<16} {'国区':<24} {'FIT':<24} "
            f"{'国际区':<24} 结果"
        )
        for row in rows:
            print(
                f"{row['label']:<16} "
                f"{_fmt_value(row.get('cn'), row.get('unit')):<24} "
                f"{_fmt_value(row.get('fit'), row.get('unit')):<24} "
                f"{_fmt_value(row.get('intl'), row.get('unit')):<24} "
                f"{row['status']}"
                + (f"  ({row['note']})" if row.get("note") else "")
            )
    print(
        f"\n核心字段: {result.get('core')}  "
        f"元数据: {result.get('metadata')}  "
        f"总体: {result.get('overall')}"
    )
    for note in result.get("notes") or []:
        print(f"- {note}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="garmin-bridge",
        description=(
            "Garmin 国区 -> 国际区运动记录搬运可行性验证 CLI。"
            "本轮只验证一条活动，不做批量。"
        ),
    )
    parser.add_argument(
        "--token-dir",
        default=str(DEFAULT_HOME),
        help="token/报告目录（默认 ~/.garmin-bridge，可用 GARMIN_BRIDGE_HOME 覆盖）",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    login = subparsers.add_parser("login", help="交互登录并保存 token（支持 MFA）")
    login.add_argument("--region", required=True, choices=REGIONS.keys())
    login.add_argument(
        "--force", action="store_true", help="忽略已有 token，强制重新登录"
    )
    login.set_defaults(func=cmd_login)

    listing = subparsers.add_parser("list", help="列出国区最近 N 天活动")
    listing.add_argument("--region", default="cn", choices=REGIONS.keys())
    listing.add_argument("--days", type=int, default=30)
    listing.add_argument(
        "--type", dest="type_key", help="按 typeKey 过滤，例如 running"
    )
    listing.add_argument("--json", action="store_true", help="输出 JSON")
    listing.set_defaults(func=cmd_list)

    inspect = subparsers.add_parser(
        "inspect", help="只读诊断活动键名/类型/时间字段（不下载 FIT、不上传）"
    )
    inspect.add_argument("--region", default="cn", choices=REGIONS.keys())
    inspect.add_argument("--days", type=int, default=30)
    inspect.add_argument("--limit", type=int, default=5)
    inspect.add_argument(
        "--type", dest="type_key", help="按 typeKey 过滤，例如 running"
    )
    inspect.add_argument("--activity-id", help="只诊断指定活动")
    inspect.add_argument(
        "--details",
        action="store_true",
        help="额外拉取活动详情，打印 summaryDTO 的字段形状",
    )
    inspect.set_defaults(func=cmd_inspect)

    verify = subparsers.add_parser(
        "verify", help="下载一条 FIT、去重、上传国际区并回读比对"
    )
    verify.add_argument("--days", type=int, default=30)
    verify.add_argument(
        "--activity-id", help="指定国区 activityId；默认取最近一条"
    )
    verify.add_argument(
        "--type", dest="type_key", help="默认最近一条；可限定 typeKey，例如 running"
    )
    verify.add_argument(
        "--dry-run",
        action="store_true",
        help="只做登录/列表/去重/FIT 下载解析，不上传",
    )
    verify.add_argument(
        "--report", help="报告 JSON 路径（默认 ~/.garmin-bridge/reports/verify-*.json）"
    )
    verify.add_argument(
        "--dedupe-tolerance",
        type=int,
        default=DEDUPE_TOLERANCE_SECONDS,
        help="按开始时间去重的容差秒数（默认 180）",
    )
    verify.set_defaults(func=cmd_verify)

    sync = subparsers.add_parser(
        "sync",
        aliases=["batch"],
        help="批量/增量同步（SQLite 去重、失败重试、限速）",
    )
    sync.add_argument("--days", type=int, default=30)
    sync.add_argument("--from", dest="from_date", help="起始日期 YYYY-MM-DD")
    sync.add_argument("--to", dest="to_date", help="结束日期 YYYY-MM-DD")
    sync.add_argument(
        "--type", dest="type_key", help="按 typeKey 过滤，例如 running"
    )
    sync.add_argument(
        "--limit", type=int, default=0, help="最多处理多少条候选（0=不限制）"
    )
    sync.add_argument(
        "--dry-run", action="store_true", help="只预览，不上传、不写活动状态"
    )
    sync.add_argument(
        "--full",
        action="store_true",
        help="忽略上次运行窗口，按 --days/--from/--to 完整拉取",
    )
    sync.add_argument(
        "--delay",
        type=float,
        default=3.0,
        help="活动之间的延迟秒数（默认 3）",
    )
    sync.add_argument(
        "--retries",
        type=int,
        default=1,
        help="单条非风控失败后的立即重试次数（默认 1）",
    )
    sync.add_argument(
        "--max-attempts",
        type=int,
        default=3,
        help="单条活动累计最大尝试次数（默认 3）",
    )
    sync.add_argument(
        "--retry-failed",
        action="store_true",
        help="重置候选里的失败次数并重试",
    )
    sync.add_argument(
        "--report",
        help="批量报告 JSON 路径（默认 ~/.garmin-bridge/reports/sync-*.json）",
    )
    sync.set_defaults(func=cmd_sync)

    refresh = subparsers.add_parser(
        "ingest-recent",
        help="读取国区最近活动并刷新本地数据层（不上传）",
    )
    refresh.add_argument("--days", type=int, default=2)
    refresh.add_argument("--json", action="store_true", help="输出 JSON")
    refresh.set_defaults(func=cmd_ingest_recent)

    bidir = subparsers.add_parser(
        "bidir-plan",
        help="双向同步只读 dry-run（只生成计划，不写入）",
    )
    bidir.add_argument("--days", type=int, default=30)
    bidir.add_argument("--from", dest="from_date", help="起始日期 YYYY-MM-DD")
    bidir.add_argument("--to", dest="to_date", help="结束日期 YYYY-MM-DD")
    bidir.add_argument("--type", dest="type_key", help="按 typeKey 过滤")
    bidir.add_argument(
        "--report",
        help="计划报告路径（默认 ~/.garmin-bridge/reports/bidir-plan-*.json）",
    )
    bidir.set_defaults(func=cmd_bidir_plan)

    doctor = subparsers.add_parser("doctor", help="检查依赖、token 权限和区域端点")
    doctor.set_defaults(func=cmd_doctor)
    return parser


def main(argv: list[str] | None = None) -> int:
    # 本 CLI 只使用显式 token 文件，避免被 GARMINTOKENS 环境变量带到旧格式目录
    os.environ.pop("GARMINTOKENS", None)
    parser = build_parser()
    args = parser.parse_args(argv)
    paths = Paths(Path(args.token_dir).expanduser())
    try:
        return args.func(args, paths)
    except UsageError as exc:
        print(f"用法错误: {exc}", file=sys.stderr)
        return 2
    except AuthError as exc:
        print(f"认证问题: {exc}", file=sys.stderr)
        return 3
    except RateLimitError as exc:
        print(f"风控/限流: {exc}", file=sys.stderr)
        return 4
    except VerificationError as exc:
        print(f"验证失败: {exc}", file=sys.stderr)
        return 1
    except BridgeError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 5
    except OSError as exc:
        print(f"文件/系统错误: {exc}", file=sys.stderr)
        return 5
    except KeyboardInterrupt:
        print("\n已取消。", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
