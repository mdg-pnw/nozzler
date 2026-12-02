# Nozzler

Nozzler keeps an inkjet printer's print head from drying out by printing a small color test page on a schedule. It checks the printer's status before and during every print and sends a webhook when the printer needs attention: out of paper, jammed, out of ink, or unreachable.

If you own an inkjet you only use now and then, you know what happens: by the time you need it, the nozzles are clogged and the printer wants several rounds of head cleaning (and a lot of ink) before it prints cleanly. Printing a little color regularly prevents that.

<p align="center">
  <img src="docs/images/sample-compact.jpg" alt="Compact test page: cyan, magenta, yellow and black bars above a nozzle check grid" width="45%">
  &nbsp;
  <img src="docs/images/sample-photo.jpg" alt="Photo page: the same test pattern with a colorful photo and its details below" width="45%">
</p>

## Features

- **Works with most network printers.** Nozzler speaks plain IPP, the protocol behind AirPrint, Mopria and IPP Everywhere. No drivers, no CUPS. Built and tested for an Epson ET-2760.
- **Catches problems early.** It alerts on paper-out, jams, empty ink and an unreachable printer, including paper-outs the printer only notices mid-print.
- **Sends alerts where you want them.** Webhooks can be generic JSON (Home Assistant, Node-RED, n8n), Discord, or ntfy.
- **Lets you see clogs.** The test page fires every nozzle and includes a nozzle-check grid where clogs show up as gaps.
- **Can print a photo too.** Optional photo mode adds a colorful Unsplash photo and its details below the pattern for a denser workout.
- **Schedules itself in Docker.** Set `CRON_SCHEDULE` and the container prints on its own, or run it once from host cron.
- **Has one dependency.** The program itself needs only Python and Pillow.

## Quick start

```bash
git clone https://github.com/<you>/nozzler.git && cd nozzler
cp .env.example .env            # set PRINTER_IP, CRON_SCHEDULE, WEBHOOK_URL, ...
docker compose up -d --build
docker compose exec nozzler python /app/nozzler.py --dry-run -v   # check the printer without printing
```

New here? The [getting started tutorial](docs/tutorials/getting-started.md) walks through it step by step, ending with your first scheduled print and a real paper-out alert.

## Documentation

The docs follow the [Diataxis](https://diataxis.fr/) structure: pick the kind of help you need.

| | |
|---|---|
| **Tutorial**: learn by doing | [Getting started](docs/tutorials/getting-started.md) |
| **How-to guides**: get a specific task done | [Run a print on demand](docs/how-to/run-on-demand.md)<br>[Schedule without Docker Compose](docs/how-to/schedule-without-compose.md)<br>[Enable photo mode](docs/how-to/enable-photo-mode.md)<br>[Receive alerts in Home Assistant, Node-RED, Discord or ntfy](docs/how-to/receive-alerts.md)<br>[Tune the schedule and ink use](docs/how-to/tune-maintenance.md)<br>[Troubleshoot](docs/how-to/troubleshoot.md)<br>[Run the tests](docs/how-to/run-the-tests.md) |
| **Reference**: look something up | [Configuration](docs/reference/configuration.md): every option, environment variable and exit code<br>[Docker](docs/reference/docker.md): image, run modes, scheduler, files<br>[Webhooks](docs/reference/webhooks.md): events and payload formats<br>[Printer compatibility](docs/reference/printer-compatibility.md): requirements, formats, status codes |
| **Explanation**: understand the design | [Architecture](docs/explanation/architecture.md): why IPP, how problems are detected, why the scheduler works the way it does<br>[Test page design](docs/explanation/test-page.md): how the page exercises the head, and how photo mode picks and places a photo |

## Requirements

- A printer that supports driverless network printing (IPP Everywhere, AirPrint or Mopria). See [printer compatibility](docs/reference/printer-compatibility.md).
- Docker, or Python 3.9+ with Pillow 10.1+.
- Optional: an [Unsplash](https://unsplash.com/developers) access key for photo mode.
