#!/usr/bin/env python3
"""
Container entrypoint for nozzler.

- CRON_SCHEDULE unset:  run nozzler.py once and exit with its code
                        (for host cron, Kubernetes CronJobs, etc.)
- CRON_SCHEDULE set:    stay running and run nozzler.py on that
                        schedule, e.g. CRON_SCHEDULE="17 10 * * 1,4"

Why not a cron daemon inside the container? Classic cron drops the
container's environment variables, logs to syslog instead of stdout, and
does not handle `docker stop` cleanly as PID 1. This small loop avoids all
three. Each run is a separate subprocess, so a crash in one run cannot take
the scheduler down.

Environment:
    CRON_SCHEDULE   5-field cron expression (minute hour day month weekday)
    TZ              IANA time zone the schedule is evaluated in (default UTC)
    RUN_ON_START    "true" to also run once immediately at startup
"""
from __future__ import annotations

import datetime as dt
import os
import signal
import subprocess
import sys
import threading
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "nozzler.py")
stop = threading.Event()


def log(msg: str) -> None:
    print(f"{dt.datetime.now().astimezone():%Y-%m-%d %H:%M:%S} SCHED   {msg}", flush=True)


def run_once(args: list[str]) -> int:
    rc = subprocess.call([sys.executable, SCRIPT, *args])
    return rc


def main() -> int:
    args = sys.argv[1:]
    schedule = os.environ.get("CRON_SCHEDULE", "").strip()

    if not schedule:
        os.execv(sys.executable, [sys.executable, SCRIPT, *args])  # one-shot

    from croniter import croniter

    tz_name = os.environ.get("TZ", "UTC")
    try:
        tz = ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        log(f"Unknown TZ '{tz_name}', using UTC")
        tz = ZoneInfo("UTC")

    if not croniter.is_valid(schedule) or len(schedule.split()) != 5:
        log(f"Invalid CRON_SCHEDULE '{schedule}' (expected 5 fields: minute hour day month weekday)")
        return 1

    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())

    log(f"Schedule '{schedule}' ({tz_name})")
    if os.environ.get("RUN_ON_START", "").strip().lower() in ("1", "true", "yes", "on"):
        log("RUN_ON_START: running now")
        log(f"Run finished, exit code {run_once(args)}")

    it = croniter(schedule, dt.datetime.now(tz))
    while not stop.is_set():
        nxt = it.get_next(dt.datetime)
        log(f"Next run: {nxt:%Y-%m-%d %H:%M %Z}")
        # Sleep in short slices so `docker stop` is answered promptly and
        # a host suspend/clock jump does not leave us sleeping past the time.
        while not stop.is_set() and dt.datetime.now(tz) < nxt:
            stop.wait(min(30.0, max(0.5, (nxt - dt.datetime.now(tz)).total_seconds())))
        if stop.is_set():
            break
        log(f"Run finished, exit code {run_once(args)}")
        # Re-anchor on the current time so a long run never causes a burst
        # of catch-up runs.
        it = croniter(schedule, dt.datetime.now(tz))

    log("Stopping")
    return 0


if __name__ == "__main__":
    sys.exit(main())
