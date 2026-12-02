# Tune the schedule and ink use

Balance two things: printing often enough that nozzles never dry out, and not wasting ink and paper. Start with the defaults, read the nozzle check grid on each page, and adjust.

## Read the nozzle check grid

Each test page has a grid of short staggered lines in cyan, magenta, yellow and black. With healthy nozzles every line is there and evenly spaced. A clog shows up as missing or broken lines in one color, often as a horizontal band of gaps.

## Adjust the schedule

Change `CRON_SCHEDULE` in `.env` and run `docker compose up -d`.

| Situation | Try |
|---|---|
| Starting point for a dye-ink tank printer | `17 10 * * 1,4` (twice a week) |
| Grid always perfect for a month | `17 10 * * 1` (once a week) |
| Gaps appear between prints | `17 10 * * 1,3,5` (three times a week) |
| Dry room, heated winter air | Print more often than in humid months |

Schedules use the standard five cron fields: minute, hour, day of month, month, day of week (0 or 7 is Sunday). Set `TZ` so the times are local. Times off the hour (like `:17`) are just a habit to avoid the top of the hour; any minute works.

Pick a time when someone is likely to be home, so a paper-out alert can be acted on soon.

## Adjust how much ink each page uses

| Setting | Ink | When to use |
|---|---|---|
| `PATTERN=compact` (default) | Least | Routine maintenance |
| `BAR_HEIGHT=0.25` | Less | Grid stays clean and you want to save ink. Don't go much lower: each bar needs to be taller than one pass of the print head to fire every nozzle |
| `BAR_HEIGHT=0.6` | More | Nozzles keep drying out between prints |
| `PATTERN=full` | More | Adds red, green and blue bars and a gray ramp |
| `PATTERN=photo` | Most | Denser, more varied coverage, and a nicer page to look at. See [Enable photo mode](enable-photo-mode.md) |

## When the grid already shows gaps

1. Run a heavier page on demand a couple of times, a few minutes apart:

   ```bash
   docker compose exec nozzler python /app/nozzler.py --pattern full
   ```

2. If gaps remain, run the printer's own head cleaning from its control panel or utility. It uses more ink than a test page but is stronger.
3. Afterwards, shorten the schedule so it doesn't happen again.
