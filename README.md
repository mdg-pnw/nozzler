# nozzler

Keeps an inkjet print head from drying out by printing a small color test page on a schedule. Before and during each print it checks printer status and sends a webhook if the printer needs attention (out of paper, jammed, ink empty, unreachable).

Built for an Epson ET-2760, but it uses only standard IPP, so it should work with any printer that supports driverless printing (IPP Everywhere, AirPrint, or Mopria). That covers most network printers sold in the last decade.

## Quick start

```bash
pip install Pillow            # the only dependency for nozzler.py itself
python3 nozzler.py 192.168.1.50 --dry-run --save-pattern preview.jpg   # check status, preview the page
python3 nozzler.py 192.168.1.50 --webhook-url https://example/hook     # print for real
```

## How it works

```
cron ──► nozzler.py <ip>
           │
           ├─ 1. Get-Printer-Attributes (IPP)  ──► unreachable? ──► webhook: printer_unreachable
           │                                   ──► paper/jam/ink-empty? ──► webhook, exit (no print)
           ├─ 2. Pick a format the printer accepts (JPEG > PDF > PWG raster)
           ├─ 3. Draw the test page at the printer's default paper size
           ├─ 4. Print-Job
           └─ 5. Poll the job until it completes
                    └─ paper-out / error appears mid-job? ──► webhook, cancel the job
```

### Design decisions

**IPP instead of CUPS, raw port 9100, or Epson's ESC/P-R.** IPP is the one protocol that does both halves of the job: it prints, and it reports structured status (`printer-state-reasons` such as `media-empty-error`, plus ink levels). Raw 9100 printing has no status channel. SNMP has status but cannot print. Going through CUPS would add a daemon and a driver to the container. The program implements the small slice of IPP it needs (about 200 lines, no libraries), so the image stays tiny and nothing is printer-specific.

**Paper-out is checked twice.** Many inkjets, including Epsons, have no sensor that sees an empty tray while idle. They only discover it when they try to feed a sheet. So the pre-print check catches what the printer already knows, and job monitoring catches the rest: if the job stops with `media-needed` or `media-empty`, you get the webhook. Because the paper-out often only shows up this way, a run is effectively also the paper check. `--status-only` exists for a cheap check between prints, but expect it to catch fewer paper-outs.

**The stuck job gets canceled by default.** If a run finds no paper, the job is canceled so a stale maintenance page does not print by surprise later and each cron run stays independent. Use `--keep-job` if you would rather have it print as soon as you load paper.

**Format choice.** IPP Everywhere requires printers to accept JPEG and PWG raster, and AirPrint requires JPEG, so JPEG is tried first (best tested in the wild). PDF comes next for office printers. PWG raster is the last-resort fallback, generated in pure Python. If a printer's PWG raster mode is grayscale only, the program warns you, because then the color nozzles would not be exercised.

**The test page.** The maintenance work is done by the solid C, M, Y, K bars. Each one spans the page and is taller than one pass of the print head, so every nozzle of that color fires. The staggered line grid underneath works like the printer's built-in nozzle check: gaps or missing strokes are the first sign of a clog. `--pattern full` adds R/G/B bars and a gray ramp if you want a heavier workout. Bar height is adjustable with `--bar-height` to trade ink for thoroughness.

**Photo mode (`--pattern photo`).** The compact pattern only fills the top half of the page. Photo mode keeps that pattern exactly as is and fills the bottom half with a colorful Unsplash photo on the left and its details on the right (title, photographer credit, location, camera settings, and a palette sampled from the photo). A photo lays down far more ink across every channel at varied densities, which is a denser workout than the bars alone. See `sample_photo_page.jpg`.

- *Picking a colorful photo.* One API call asks Unsplash for several random portrait photos (`--unsplash-candidates`, default 10) matching `--unsplash-query` (default `colorful`). Each thumbnail is scored with the Hasler and Suesstrunk colorfulness metric and the highest score wins. Thumbnails come from Unsplash's image CDN, which does not count against the API rate limit, so each run costs exactly one API request. The free demo tier's 50 requests per hour is far more than a twice-weekly schedule needs.
- *Cropping.* Unsplash's CDN crops the photo to the exact box size using `crop=entropy`, which keeps the busiest part of the image.
- *Unsplash API guidelines.* The photographer and Unsplash are credited on the page, and the program calls the photo's download-tracking endpoint once per print, as the guidelines require.
- *Failure is harmless.* If the key is wrong, the rate limit is hit, or Unsplash is down, the run logs a warning and prints the test pattern alone. The maintenance print matters more than the picture. A missing key is treated as a configuration error at startup, so a typo in your cron line shows up right away.

To get a key, create an app at [unsplash.com/developers](https://unsplash.com/developers) and copy its **Access Key** (not the secret key).

## Options

Every option can also be set with an environment variable (handy for Docker). Run `--help` for the full list.

| Option | Env var | Default | Purpose |
|---|---|---|---|
| `printer` (positional) | `PRINTER_IP` | | Printer IP or hostname |
| `--port` | `PRINTER_PORT` | 631 | IPP port |
| `--path` | `PRINTER_PATH` | auto | IPP path; auto-tries `/ipp/print`, `/ipp`, `/ipp/printer`. Use `/printers/<name>` for a CUPS queue |
| `--tls` | `PRINTER_TLS` | off | Use `ipps://` (self-signed certificates are accepted) |
| `--pattern` | `PATTERN` | compact | `compact`, `full`, or `photo` |
| `--unsplash-key` | `UNSPLASH_ACCESS_KEY` | | Required for `photo` |
| `--unsplash-query` | `UNSPLASH_QUERY` | colorful | Search term for random photos; empty for any photo |
| `--unsplash-candidates` | `UNSPLASH_CANDIDATES` | 10 | Photos to consider (1 to 30); the most colorful wins |
| `--bar-height` | `BAR_HEIGHT` | 0.4 | Solid bar height in inches |
| `--media` | `MEDIA` | printer default | e.g. `na_letter_8.5x11in`, `iso_a4_210x297mm` |
| `--format` | `DOC_FORMAT` | auto | Force `image/jpeg`, `application/pdf`, or `image/pwg-raster` |
| `--status-only` | `STATUS_ONLY` | off | Check and alert, do not print |
| `--dry-run` | `DRY_RUN` | off | Check and build the page; no job, no webhook |
| `--keep-job` | `KEEP_JOB` | off | Do not cancel the job on paper-out/error |
| `--job-timeout` | `JOB_TIMEOUT` | 300 | Seconds to wait for the print to finish |
| `--webhook-url` | `WEBHOOK_URL` | | Where alerts go |
| `--webhook-format` | `WEBHOOK_FORMAT` | generic | `generic` (JSON), `discord`, or `ntfy` |
| `--notify-success` | `NOTIFY_SUCCESS` | off | Also notify after a good print |
| `--notify-warnings` | `NOTIFY_WARNINGS` | off | Also notify on warnings such as low ink |
| `--no-notify-unreachable` | `NOTIFY_UNREACHABLE` | on | Turn off alerts when the printer cannot be reached |

### Exit codes

| Code | Meaning |
|---|---|
| 0 | Printed (or status OK with `--status-only`) |
| 1 | Usage or internal error |
| 2 | Printer needs attention (paper, jam, ink empty, not accepting jobs) |
| 3 | Printer unreachable |
| 4 | Job rejected, failed, or did not finish in time |

## Webhook events

| Event | Severity | When |
|---|---|---|
| `paper_out` | critical | `media-empty` / `media-needed` before or during the print |
| `printer_error` | critical | Jam, cover open, ink empty, offline, not accepting jobs, etc. |
| `printer_unreachable` | critical | No answer on the network |
| `print_failed` | critical | Job rejected, aborted, canceled, or timed out |
| `printer_warning` | warning | Low ink and similar (only with `--notify-warnings`) |
| `print_success` | info | Only with `--notify-success` |

Generic JSON payload:

```json
{
  "event": "paper_out",
  "severity": "critical",
  "message": "Printer is out of paper (while printing job 42). Load paper so maintenance prints can run.",
  "printer": {
    "host": "192.168.1.50",
    "state": "stopped",
    "state_reasons": ["media-needed-error"],
    "state_message": "",
    "make_model": "EPSON ET-2760 Series",
    "accepting_jobs": true,
    "markers": [{"name": "Black", "color": "#000000", "level": 80}]
  },
  "timestamp": "2026-12-02T19:40:56+00:00",
  "source": "nozzler/1.0.0",
  "reasons": ["media-needed-error"]
}
```

This works directly as a Home Assistant webhook trigger (`trigger.json.event`, `trigger.json.printer.markers`) or a Node-RED `http in` node, where a Switch node on `msg.payload.event` can route it.

## Scheduling

### Host cron, plain Python

```cron
# Mon and Thu at 10:17
17 10 * * 1,4  /usr/bin/python3 /opt/nozzler/nozzler.py 192.168.1.50 --webhook-url https://ha.local/api/webhook/printer >> /var/log/nozzler.log 2>&1
```

### Docker

```bash
docker build -t nozzler .
```

The container has two modes, chosen by `CRON_SCHEDULE`:

| `CRON_SCHEDULE` | Behavior | Use with |
|---|---|---|
| unset (default) | Runs once and exits with the exit codes above | Host cron, Kubernetes CronJob, systemd timer |
| set, e.g. `17 10 * * 1,4` | Stays running and prints on that schedule | `docker run -d`, Docker Compose |

Scheduler variables:

| Env var | Default | Purpose |
|---|---|---|
| `CRON_SCHEDULE` | unset | Standard 5-field cron expression: minute hour day-of-month month day-of-week |
| `TZ` | `UTC` | IANA time zone the schedule and page timestamp use, e.g. `America/Los_Angeles` |
| `RUN_ON_START` | `false` | Also run once when the container starts (handy for confirming it works) |

**Self-scheduling with Compose:**

```yaml
services:
  nozzler:
    build: .
    image: nozzler
    restart: unless-stopped
    command: ["192.168.1.50"]          # or set PRINTER_IP below
    environment:
      CRON_SCHEDULE: "17 10 * * 1,4"   # Mon and Thu at 10:17
      TZ: America/Los_Angeles
      RUN_ON_START: "false"
      WEBHOOK_URL: https://ha.local/api/webhook/printer
      WEBHOOK_FORMAT: generic
      PATTERN: photo                   # optional: add an Unsplash photo below the pattern
      UNSPLASH_ACCESS_KEY: your-access-key
```

The log shows each run and the next scheduled time (`docker logs nozzler`).

**One-shot from host cron:**

```cron
17 10 * * 1,4  docker run --rm -e WEBHOOK_URL=https://ha.local/api/webhook/printer nozzler 192.168.1.50 >> /var/log/nozzler.log 2>&1
```

Why the built-in scheduler is a small Python loop (`scheduler.py`) and not cron inside the container: the cron daemon drops the container's environment variables (so `WEBHOOK_URL` and friends would vanish), logs to syslog instead of `docker logs`, and does not handle `docker stop` cleanly as PID 1. The loop avoids all three. Each run is a separate subprocess, so a failed run cannot take the scheduler down. After every run it recalculates the next time from the current clock, so a long run or a host sleep never causes a burst of catch-up prints.

The default bridge network can reach LAN IPs, so `--network host` is not required.

### How often?

Twice a week is a reasonable starting point for a dye-ink EcoTank. If you still find gaps in the nozzle grid, print more often or use `--pattern full`. If the pages always come out clean, try once a week.

## Printer setup tips (Epson ET-2760)

- Give the printer a DHCP reservation so the IP stays put.
- In the printer's settings (front panel or its web page at `http://<ip>`), turn off **Power Off Timer** (Auto Power Off). Sleep mode is fine, since the printer wakes for network jobs, but a fully powered-off printer will trigger `printer_unreachable` alerts.
- Leave a small stack of plain paper in the rear feeder.

## Tests

```bash
python3 tests/test_scenarios.py
```

Runs a mock IPP printer through 20 scenarios (paper-out before and during a job, jam, unreachable, aborted, stuck, rejected format, low ink, each webhook format) and checks exit codes, webhook events, and job cancellation. It also runs a mock Unsplash API through photo mode: the most colorful candidate is chosen, the download is tracked, and a bad key, rate limit, or failing image CDN all fall back to the plain pattern. The program was also tested end to end against CUPS's `ippeveprinter` IPP Everywhere simulator, and its PWG raster output was decoded with CUPS's `pwgtopdf` filter.
