#!/usr/bin/env python3
"""launchd 入口：定时调用 sync，写状态、轮转日志、失败告警、token 失效暂停。"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import subprocess
import sys
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path


PROJECT = Path(__file__).resolve().parents[1]
HOME = Path(os.environ.get("GARMIN_BRIDGE_HOME", "~/.garmin-bridge")).expanduser()
LOGS = HOME / "logs"
REPORTS = HOME / "reports" / "service"
STATUS_PATH = HOME / "service-status.json"
PAUSED_PATH = HOME / "service-paused.json"
LOCK_PATH = HOME / "sync.lock"
LOG_PATH = LOGS / "service.log"


def now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def ensure_dirs() -> None:
    for path in (HOME, LOGS, REPORTS):
        path.mkdir(parents=True, exist_ok=True)
        os.chmod(path, 0o700)


def build_logger() -> logging.Logger:
    logger = logging.getLogger("garmin-bridge-service")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        handler = RotatingFileHandler(
            LOG_PATH,
            maxBytes=5 * 1024 * 1024,
            backupCount=5,
            encoding="utf-8",
        )
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(message)s")
        )
        logger.addHandler(handler)
    return logger


def write_json(path: Path, payload: dict) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def notify(logger: logging.Logger, title: str, message: str) -> None:
    logger.info("notification: %s - %s", title, message)
    try:
        script = (
            f"display notification {json.dumps(message)} "
            f"with title {json.dumps(title)}"
        )
        subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except Exception as exc:  # 通知失败不能影响同步状态记录
        logger.warning("osascript notification failed: %s", exc)


def read_report(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def tail_lines(text: str, limit: int = 30) -> list[str]:
    lines = [line.rstrip() for line in text.splitlines() if line.strip()]
    return lines[-limit:]


def main() -> int:
    os.umask(0o077)
    ensure_dirs()
    logger = build_logger()
    for log_file in [LOG_PATH, *[LOG_PATH.with_name(f"{LOG_PATH.name}.{i}") for i in range(1, 6)]]:
        if log_file.exists():
            try:
                os.chmod(log_file, 0o600)
            except OSError:
                pass
    started = time.monotonic()
    logger.info("service run start")

    if PAUSED_PATH.exists():
        try:
            paused = json.loads(PAUSED_PATH.read_text(encoding="utf-8"))
        except Exception:
            paused = {"reason": "unknown pause marker"}
        logger.warning("service paused, skip: %s", paused.get("reason"))
        write_json(
            STATUS_PATH,
            {
                "last_run_at": now_iso(),
                "status": "paused",
                "exit_code": None,
                "pause": paused,
                "duration_s": 0,
            },
        )
        return 0

    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    report_path = REPORTS / f"sync-{stamp}.json"
    cmd = [
        sys.executable,
        str(PROJECT / "garmin_bridge.py"),
        "sync",
        "--days",
        "30",
        "--delay",
        "3",
        "--retries",
        "1",
        "--max-attempts",
        "3",
        "--report",
        str(report_path),
    ]
    logger.info("exec: %s", " ".join(cmd))
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(PROJECT),
            capture_output=True,
            text=True,
            timeout=3600,
            env={**os.environ, "GARMIN_BRIDGE_HOME": str(HOME)},
        )
        stdout = proc.stdout or ""
        stderr = proc.stderr or ""
        exit_code = proc.returncode
        for line in stdout.splitlines():
            logger.info("sync: %s", line)
        for line in stderr.splitlines():
            logger.warning("sync-err: %s", line)
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout or ""
        stderr = exc.stderr or ""
        exit_code = 124
        logger.error("sync timed out after 3600s")
    except Exception as exc:
        stdout = ""
        stderr = str(exc)
        exit_code = 125
        logger.exception("sync launch failed")

    report = read_report(report_path) if report_path.exists() else {}
    stats = report.get("stats") or {}
    window = report.get("window") or {}
    duration = round(time.monotonic() - started, 1)

    ingest_result = None
    ingest_error = None
    if exit_code == 0:
        ingest_script = PROJECT / "garmin_data.py"
        if ingest_script.exists():
            try:
                ingest_proc = subprocess.run(
                    [sys.executable, str(ingest_script), "ingest"],
                    cwd=str(PROJECT),
                    capture_output=True,
                    text=True,
                    timeout=300,
                    env={**os.environ, "GARMIN_BRIDGE_HOME": str(HOME)},
                )
                for line in (ingest_proc.stdout or "").splitlines():
                    logger.info("ingest: %s", line)
                for line in (ingest_proc.stderr or "").splitlines():
                    logger.warning("ingest-err: %s", line)
                if ingest_proc.returncode == 0:
                    try:
                        ingest_result = json.loads(ingest_proc.stdout or "{}")
                    except json.JSONDecodeError:
                        ingest_result = {"status": "ok"}
                else:
                    ingest_error = f"exit={ingest_proc.returncode}"
            except Exception as exc:
                ingest_error = str(exc)
                logger.warning("data ingest failed: %s", exc)
        else:
            ingest_error = "garmin_data.py missing"

    if exit_code == 0:
        status = "success"
        logger.info("service run success: stats=%s", stats)
    elif exit_code == 6:
        status = "locked"
        logger.warning("another sync holds the lock; skip this interval")
    elif exit_code in (3, 4):
        status = "paused"
        reason = (
            report.get("stop", {}).get("reason")
            or ("token/auth failure" if exit_code == 3 else "rate limit / risk control")
        )
        paused = {
            "paused_at": now_iso(),
            "reason": reason,
            "exit_code": exit_code,
            "report_path": str(report_path),
        }
        write_json(PAUSED_PATH, paused)
        notify(
            logger,
            "garmin-bridge 已暂停",
            f"{reason}；检查 token/风控后运行 service/resume.sh",
        )
        logger.error("service paused: %s", reason)
    else:
        status = "failed"
        reason = (
            report.get("stop", {}).get("reason")
            or (stderr.strip().splitlines()[-1] if stderr.strip() else "unknown failure")
        )
        notify(
            logger,
            "garmin-bridge 同步失败",
            f"exit={exit_code}: {reason[:180]}",
        )
        logger.error("service run failed: exit=%s reason=%s", exit_code, reason)

    status_payload = {
        "last_run_at": now_iso(),
        "status": status,
        "exit_code": exit_code,
        "duration_s": duration,
        "window": window,
        "stats": stats,
        "report_path": str(report_path) if report_path.exists() else None,
        "log_path": str(LOG_PATH),
        "ingest": ingest_result,
        "ingest_error": ingest_error,
        "paused": PAUSED_PATH.exists(),
        "stdout_tail": tail_lines(stdout),
        "stderr_tail": tail_lines(stderr),
    }
    write_json(STATUS_PATH, status_payload)
    logger.info(
        "service run end status=%s exit=%s duration=%ss",
        status,
        exit_code,
        duration,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
