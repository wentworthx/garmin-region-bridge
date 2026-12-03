#!/usr/bin/env python3
"""自动同步调度配置：读取/校验 schedule.json，生成并安全重载 sync LaunchAgent。

默认每天 12:00（Asia/Shanghai）增量同步。配置文件位于
$GARMIN_BRIDGE_HOME/schedule.json（默认 ~/.garmin-bridge/schedule.json）。

LaunchAgent 使用 StartCalendarInterval，由 launchd 在系统本地时区触发；
如果配置时区与系统时区不同，这里会把配置时间换算成系统本地时间后写入 plist。
本模块不接触任何 Garmin 凭据，也不触发同步。
"""

from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

LABEL = os.environ.get("GARMIN_BRIDGE_SYNC_LABEL", "com.garmin-region-bridge.sync")
DEFAULT_SCHEDULE: dict[str, Any] = {
    "enabled": True,
    "time": "12:00",
    "timezone": "Asia/Shanghai",
}
TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
ALLOWED_KEYS = {"enabled", "time", "timezone"}


class ScheduleError(Exception):
    """调度配置或 LaunchAgent 操作失败。"""


class ScheduleBusy(ScheduleError):
    """有 sync 正在运行，拒绝改写调度。"""


def _home(home: Path | str | None = None) -> Path:
    if home is not None:
        return Path(home).expanduser()
    env = os.environ.get("GARMIN_BRIDGE_HOME")
    return Path(env).expanduser() if env else Path("~/.garmin-bridge").expanduser()


def _runtime() -> Path:
    env = os.environ.get("GARMIN_BRIDGE_RUNTIME")
    if env:
        return Path(env).expanduser()
    return Path("~/Library/Application Support/garmin-region-bridge-runtime").expanduser()


def _default_plist() -> Path:
    return Path(f"~/Library/LaunchAgents/{LABEL}.plist").expanduser()


def _schedule_path(home: Path) -> Path:
    return home / "schedule.json"


def _ensure_private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)


def _read_bytes(path: Path) -> bytes | None:
    if path.is_symlink():
        raise ScheduleError(f"拒绝使用符号链接文件: {path}")
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ScheduleError(f"读取文件失败: {path}: {exc}") from exc


def _atomic_write(path: Path, data: bytes, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    if tmp.exists() or tmp.is_symlink():
        tmp.unlink()
    tmp.write_bytes(data)
    os.chmod(tmp, mode)
    tmp.replace(path)


def load_schedule(home: Path | str | None = None) -> dict[str, Any]:
    """读取配置；文件不存在时返回默认值，内容损坏时抛 ScheduleError。"""
    path = _schedule_path(_home(home))
    raw = _read_bytes(path)
    if raw is None:
        return dict(DEFAULT_SCHEDULE)
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ScheduleError(f"schedule.json 不是合法 JSON: {exc}") from exc
    return _validate(payload, base=None)


def _validate(payload: Any, base: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ScheduleError("schedule 必须是 JSON 对象")
    unknown = set(payload) - ALLOWED_KEYS
    if unknown:
        raise ScheduleError(f"未知字段: {', '.join(sorted(unknown))}")

    result = dict(base or DEFAULT_SCHEDULE)
    if "enabled" in payload:
        if not isinstance(payload["enabled"], bool):
            raise ScheduleError("enabled 必须是布尔值")
        result["enabled"] = payload["enabled"]
    if "time" in payload:
        value = payload["time"]
        if not isinstance(value, str) or not TIME_RE.match(value):
            raise ScheduleError("time 必须是 HH:MM（00:00..23:59）")
        result["time"] = value
    if "timezone" in payload:
        value = payload["timezone"]
        if not isinstance(value, str) or not value.strip():
            raise ScheduleError("timezone 必须是非空字符串")
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ScheduleError(f"未知时区: {value}") from exc
        result["timezone"] = value

    # 再次兜底，避免默认值被外部污染
    if not TIME_RE.match(str(result.get("time"))):
        raise ScheduleError("time 必须是 HH:MM（00:00..23:59）")
    try:
        ZoneInfo(str(result.get("timezone")))
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ScheduleError(f"未知时区: {result.get('timezone')}") from exc
    if not isinstance(result.get("enabled"), bool):
        raise ScheduleError("enabled 必须是布尔值")
    return result


def update_schedule(
    payload: dict[str, Any], home: Path | str | None = None
) -> dict[str, Any]:
    """基于当前配置做部分更新并校验（不落盘）。"""
    current = load_schedule(home)
    return _validate(payload, base=current)


def _write_schedule(home: Path, schedule: dict[str, Any]) -> None:
    _ensure_private_dir(home)
    data = json.dumps(schedule, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
    _atomic_write(_schedule_path(home), data, 0o600)


def _parse_hhmm(value: str) -> tuple[int, int]:
    match = TIME_RE.match(value)
    if not match:
        raise ScheduleError("time 必须是 HH:MM（00:00..23:59）")
    return int(match.group(1)), int(match.group(2))


def local_fire_time(schedule: dict[str, Any]) -> tuple[int, int]:
    """把配置时区的 HH:MM 换算成系统本地时区的 (hour, minute)。"""
    hour, minute = _parse_hhmm(schedule["time"])
    try:
        tz = ZoneInfo(schedule["timezone"])
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ScheduleError(f"未知时区: {schedule['timezone']}") from exc
    now = dt.datetime.now(tz)
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    local = target.astimezone()
    return local.hour, local.minute


def next_run(schedule: dict[str, Any]) -> str | None:
    if not schedule.get("enabled"):
        return None
    hour, minute = _parse_hhmm(schedule["time"])
    tz = ZoneInfo(schedule["timezone"])
    now = dt.datetime.now(tz)
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= now:
        target += dt.timedelta(days=1)
    return target.isoformat(timespec="seconds")


def render_plist(
    schedule: dict[str, Any],
    *,
    label: str = LABEL,
    python_path: Path | str,
    runtime: Path | str,
    home_dir: Path | str,
) -> str:
    hour, minute = local_fire_time(schedule)
    program_args = "\n".join(
        f"    <string>{escape(str(part))}</string>"
        for part in (python_path, Path(runtime) / "service" / "runner.py")
    )
    if schedule["enabled"]:
        trigger = f"""  <key>StartCalendarInterval</key>
  <dict>
    <key>Hour</key>
    <integer>{hour}</integer>
    <key>Minute</key>
    <integer>{minute}</integer>
  </dict>
"""
    else:
        trigger = ""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>{escape(label)}</string>
  <key>ProgramArguments</key>
  <array>
{program_args}
  </array>
  <key>WorkingDirectory</key>
  <string>{escape(str(runtime))}</string>
  <key>RunAtLoad</key>
  <false/>
{trigger}  <key>ThrottleInterval</key>
  <integer>60</integer>
  <key>ProcessType</key>
  <string>Background</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>GARMIN_BRIDGE_HOME</key>
    <string>{escape(str(home_dir))}</string>
    <key>PYTHONUNBUFFERED</key>
    <string>1</string>
  </dict>
  <key>StandardOutPath</key>
  <string>/dev/null</string>
  <key>StandardErrorPath</key>
  <string>/dev/null</string>
</dict>
</plist>
"""


def _launchctl(*argv: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["launchctl", *argv],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )


def _is_loaded(label: str = LABEL) -> bool:
    return _launchctl("print", f"gui/{os.getuid()}/{label}").returncode == 0


def _launchctl_info(label: str = LABEL) -> dict[str, Any]:
    proc = _launchctl("print", f"gui/{os.getuid()}/{label}")
    info: dict[str, Any] = {
        "label": label,
        "loaded": proc.returncode == 0,
        "state": None,
        "last_exit_code": None,
        "runs": None,
        "pid": None,
    }
    if proc.returncode != 0:
        return info
    for line in proc.stdout.splitlines():
        stripped = line.strip()
        if stripped.startswith("state = "):
            info["state"] = stripped.split("=", 1)[1].strip()
        elif stripped.startswith("last exit code = "):
            try:
                info["last_exit_code"] = int(stripped.split("=", 1)[1].strip())
            except ValueError:
                pass
        elif stripped.startswith("runs = "):
            try:
                info["runs"] = int(stripped.split("=", 1)[1].strip())
            except ValueError:
                pass
        elif stripped.startswith("pid = "):
            try:
                info["pid"] = int(stripped.split("=", 1)[1].strip())
            except ValueError:
                pass
    return info


def _reload(plist: Path, label: str = LABEL) -> None:
    uid = os.getuid()
    _launchctl("bootout", f"gui/{uid}", str(plist))
    for _ in range(30):
        if not _is_loaded(label):
            break
        time.sleep(0.1)
    last_error = ""
    for _ in range(3):
        proc = _launchctl("bootstrap", f"gui/{uid}", str(plist))
        if proc.returncode == 0:
            _launchctl("enable", f"gui/{uid}/{label}")
            if _is_loaded(label):
                return
        last_error = (proc.stderr or proc.stdout or "").strip()
        time.sleep(0.3)
    raise ScheduleError(f"launchctl bootstrap 失败: {last_error or 'unknown'}")


def _plist_lint(path: Path) -> None:
    proc = subprocess.run(
        ["plutil", "-lint", str(path)],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    if proc.returncode != 0:
        raise ScheduleError(
            f"plist 校验失败: {(proc.stderr or proc.stdout).strip()}"
        )


def apply_schedule(
    payload: dict[str, Any],
    home: Path | str | None = None,
    *,
    label: str = LABEL,
    plist_path: Path | str | None = None,
    python_path: Path | str | None = None,
    runtime: Path | str | None = None,
) -> dict[str, Any]:
    """校验并应用调度；失败时恢复旧配置和旧 plist。"""
    home_path = _home(home)
    plist = Path(plist_path).expanduser() if plist_path else _default_plist()
    runtime_path = Path(runtime).expanduser() if runtime else _runtime()
    python = (
        Path(python_path).expanduser()
        if python_path
        else runtime_path / ".venv" / "bin" / "python"
    )
    schedule = update_schedule(payload, home_path)

    _ensure_private_dir(home_path)
    lock_path = home_path / "sync.lock"
    if lock_path.is_symlink():
        raise ScheduleError(f"拒绝使用符号链接锁文件: {lock_path}")
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ScheduleBusy("另一个 sync 正在运行，稍后再改调度") from exc

        cfg_path = _schedule_path(home_path)
        old_cfg = _read_bytes(cfg_path)
        old_plist = _read_bytes(plist)
        old_loaded = _is_loaded(label)

        try:
            plist.parent.mkdir(parents=True, exist_ok=True)
            _write_schedule(home_path, schedule)
            content = render_plist(
                schedule,
                label=label,
                python_path=python,
                runtime=runtime_path,
                home_dir=home_path,
            )
            _atomic_write(plist, content.encode("utf-8"), 0o644)
            _plist_lint(plist)
            _reload(plist, label)
        except Exception as exc:
            # 回滚配置文件
            if old_cfg is None:
                try:
                    cfg_path.unlink()
                except FileNotFoundError:
                    pass
            else:
                _atomic_write(cfg_path, old_cfg, 0o600)

            # 回滚 plist 与 launchd 状态
            _launchctl("bootout", f"gui/{os.getuid()}", str(plist))
            if old_plist is None:
                try:
                    plist.unlink()
                except FileNotFoundError:
                    pass
            else:
                _atomic_write(plist, old_plist, 0o644)
                if old_loaded:
                    try:
                        _reload(plist, label)
                    except Exception:
                        pass
            if isinstance(exc, ScheduleError):
                raise
            raise ScheduleError(f"应用调度失败，已回滚: {exc}") from exc
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        os.close(fd)

    return schedule_status(home_path, label=label, plist_path=plist)


def schedule_status(
    home: Path | str | None = None,
    *,
    label: str = LABEL,
    plist_path: Path | str | None = None,
) -> dict[str, Any]:
    home_path = _home(home)
    plist = Path(plist_path).expanduser() if plist_path else _default_plist()
    schedule = load_schedule(home_path)
    info = _launchctl_info(label)
    info["plist"] = str(plist)
    info["plist_exists"] = plist.exists()
    hour, minute = local_fire_time(schedule)
    return {
        "schedule": schedule,
        "next_run": next_run(schedule),
        "local_fire_time": f"{hour:02d}:{minute:02d}",
        "config_path": str(_schedule_path(home_path)),
        "launch_agent": info,
    }


def _cmd_render(args: argparse.Namespace) -> int:
    home = _home(args.home)
    schedule = load_schedule(home)
    # 首次安装时把默认配置落盘，后续安装保留用户配置
    if not _schedule_path(home).exists():
        _write_schedule(home, schedule)
    content = render_plist(
        schedule,
        label=args.label,
        python_path=args.python_path,
        runtime=args.runtime,
        home_dir=home,
    )
    _atomic_write(Path(args.plist).expanduser(), content.encode("utf-8"), 0o644)
    print(
        json.dumps(
            {
                "plist": str(Path(args.plist).expanduser()),
                "schedule": schedule,
                "enabled": schedule["enabled"],
            },
            ensure_ascii=False,
        )
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="garmin-bridge 自动同步调度")
    sub = parser.add_subparsers(dest="command", required=True)

    render = sub.add_parser("render", help="按 schedule.json 生成 sync plist")
    render.add_argument("--plist", required=True)
    render.add_argument("--python-path", required=True)
    render.add_argument("--runtime", required=True)
    render.add_argument("--home")
    render.add_argument("--label", default=LABEL)
    render.set_defaults(func=_cmd_render)

    get = sub.add_parser("get", help="打印当前调度与 launchd 状态")
    get.add_argument("--home")
    get.add_argument("--label", default=LABEL)
    get.add_argument("--plist")
    get.set_defaults(
        func=lambda a: print(
            json.dumps(
                schedule_status(a.home, label=a.label, plist_path=a.plist),
                ensure_ascii=False,
                indent=2,
            )
        )
        or 0
    )

    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except ScheduleError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
