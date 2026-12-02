# Docker reference

## Image

| | |
|---|---|
| Base image | `python:3.13-slim` |
| Python packages | `Pillow`, `croniter`, `tzdata` |
| Files | `/app/nozzler.py`, `/app/scheduler.py` |
| Entry point | `python /app/scheduler.py` |
| User | `nozzler` (unprivileged system user) |
| Network | Default bridge network is enough to reach printers on the LAN |
| Ports | None exposed. Nozzler only makes outgoing connections |
| Volumes | None required. The container keeps no state |

Build it with `docker compose build` or `docker build -t nozzler .`.

## Run modes

The entry point chooses a mode from `CRON_SCHEDULE`:

| `CRON_SCHEDULE` | Mode | Behavior | Exit code |
|---|---|---|---|
| unset or empty | One-shot | Runs `nozzler.py` once with the container's arguments, then exits | Nozzler's [exit code](configuration.md#exit-codes) |
| a cron expression | Scheduled | Stays running and runs `nozzler.py` on the schedule | `0` on `docker stop`; `1` if the schedule is invalid |

Arguments given to the container (`command:` in Compose, or after the image name in `docker run`) are passed to every run of `nozzler.py` in both modes.

## Scheduler variables

These are read by `scheduler.py`, not by `nozzler.py`. All other variables are listed in the [configuration reference](configuration.md).

| Env var | Default | Description |
|---|---|---|
| `CRON_SCHEDULE` | unset | Five-field cron expression: minute, hour, day of month, month, day of week. Ranges (`1-5`), lists (`1,4`) and steps (`*/2`) are supported. `@` shortcuts and six-field schedules are not |
| `TZ` | `UTC` | IANA time zone for the schedule and the timestamp printed on the page, e.g. `America/Los_Angeles`. An unknown zone falls back to UTC with a log message |
| `RUN_ON_START` | `false` | Also run once immediately when the scheduler starts |

## Scheduler behavior

- Each run is a separate `python /app/nozzler.py` process. A failed or crashed run doesn't stop the scheduler.
- After each run, the next run time is calculated from the current time. Runs missed while the host was asleep, or while a run was in progress, are skipped, not caught up.
- `docker stop` (SIGTERM) or Ctrl+C (SIGINT) stops the scheduler within about a second when it is waiting. If a run is in progress, Docker's stop timeout (10 seconds by default) may end it early; the printer still finishes any job it already received.
- The scheduler checks the clock at least every 30 seconds, so host suspend or clock changes don't delay a run by more than that.

## Log output

Scheduler lines are tagged `SCHED`; lines from each run use the log level (`INFO`, `WARNING`, `ERROR`):

```
2026-12-02 13:27:55 SCHED   Schedule '17 10 * * 1,4' (America/Los_Angeles)
2026-12-02 13:27:55 SCHED   RUN_ON_START: running now
2026-12-02 13:27:57 INFO    Submitted job 1
2026-12-02 13:28:40 INFO    Maintenance page printed (job 1).
2026-12-02 13:28:40 SCHED   Run finished, exit code 0
2026-12-02 13:28:40 SCHED   Next run: 2026-12-03 10:17 PST
```

Runs started with `docker compose exec` log to the terminal that started them, not to `docker compose logs`.

## Repository files

| File | Purpose |
|---|---|
| `Dockerfile` | Image definition |
| `docker-compose.yml` | Compose service: builds locally (`build: .`, `pull_policy: build`), restarts automatically, reads `.env` |
| `.env.example` | Template for `.env`. Copy it and fill it in |
| `.env` | Your settings, including the Unsplash key and webhook URL. Ignored by git and excluded from the image build |
| `.dockerignore` | Keeps tests, docs, images and `.env` out of the build context |
