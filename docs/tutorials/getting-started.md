# Getting started

In this tutorial you will set up Nozzler with Docker Compose, check that it can talk to your printer, print a first maintenance page, put it on a schedule, and trigger a real paper-out alert. It takes about 15 minutes.

You will need:

- A Linux machine with Docker and Docker Compose, on the same network as the printer
- Your printer's IP address (from its network settings screen or your router)
- Optional: a webhook URL to receive alerts. A [webhook.site](https://webhook.site) URL is fine for this tutorial.

## 1. Get the code and create your settings file

```bash
git clone https://github.com/mdg-pnw/nozzler.git
cd nozzler
cp .env.example .env
```

Open `.env` and set at least the printer's address. Leave the other lines as they are for now.

```
PRINTER_IP=192.168.1.50
```

Leave values unquoted. `.env` files pass quotes through literally.

## 2. Build the image

```bash
docker compose build
```

## 3. Check that Nozzler can see the printer

Run a dry run. It connects to the printer, reads its status, and builds the test page, but it prints nothing and sends no webhook.

```bash
docker compose run --rm -e CRON_SCHEDULE= nozzler --dry-run -v
```

(`-e CRON_SCHEDULE=` makes this a one-off run instead of starting the scheduler.)

You should see something like this:

```
INFO    Connected to ipps://192.168.1.50:631/ipp/print (EPSON ET-2760 Series): state=idle reasons=none ink: Black=62%, Cyan=48%, ...
INFO    Test page: image/jpeg, na_letter_8.5x11in, 300 dpi, 460.0 KB
INFO    [dry-run] not sending the job.
```

Look at what it found: the printer model, its state, your ink levels, and the paper size it will use. If you see `Printer requires encrypted IPP (HTTP 426); switching to ipps://`, add `PRINTER_TLS=true` to `.env`. Nozzler handles it either way, but the setting saves a request.

If it cannot connect, see [Troubleshoot](../how-to/troubleshoot.md) before continuing.

## 4. Start the scheduler and print a first page

Edit `.env` so the container prints once when it starts, and give it a schedule and your time zone:

```
CRON_SCHEDULE=17 10 * * 1,4
TZ=America/Los_Angeles
RUN_ON_START=true
```

`17 10 * * 1,4` means 10:17 every Monday and Thursday. Make sure there is paper in the printer, then start it:

```bash
docker compose up -d
docker compose logs -f nozzler
```

The printer should wake up and print the test page, and the log should end like this:

```
INFO    Maintenance page printed (job 1).
SCHED   Run finished, exit code 0
SCHED   Next run: 2026-12-07 10:17 PST
```

Press Ctrl+C to stop following the log. The container keeps running.

Look at the printed page. The solid bars should be even, and the thin lines in the nozzle check grid should all be there. Gaps mean some nozzles are already clogged. See [Tune the schedule and ink use](../how-to/tune-maintenance.md).

## 5. Turn off the print-on-start

You don't want a page every time the host reboots or the image is rebuilt. Set this in `.env`:

```
RUN_ON_START=false
```

Then apply it. Compose recreates the container when its settings change:

```bash
docker compose up -d
```

## 6. Set up alerts and test one for real

Add your webhook URL to `.env` and apply it again:

```
WEBHOOK_URL=https://webhook.site/your-unique-id
```

```bash
docker compose up -d
```

Now take the paper out of the printer and run a print on demand:

```bash
docker compose exec nozzler python /app/nozzler.py
```

Many inkjets only notice they are out of paper when they try to feed a sheet, so watch the output: the job starts, the printer stops, and Nozzler reports it.

```
INFO    Submitted job 2
ERROR   paper_out: Printer is out of paper (while printing job 2). Load paper so maintenance prints can run.
INFO    Webhook sent (paper_out, HTTP 200)
INFO    Canceled job 2 so it does not print unexpectedly later.
```

Check your webhook receiver: you should see a JSON message with `"event": "paper_out"`. Put the paper back. The printer may also show a paper error on its panel; clear it there.

## What you have now

A container that prints a maintenance page twice a week, alerts you when it can't, and keeps running across reboots (`restart: unless-stopped`).

Where to go next:

- Send alerts to Home Assistant, Node-RED, Discord or ntfy: [Receive alerts](../how-to/receive-alerts.md)
- Print a colorful photo below the pattern: [Enable photo mode](../how-to/enable-photo-mode.md)
- See every setting: [Configuration reference](../reference/configuration.md)
- Understand how it works: [Architecture](../explanation/architecture.md)
