# Architecture

This page explains how Nozzler is put together and why. For the facts without the reasoning, see the [reference](../reference/configuration.md).

## The shape of a run

```
scheduler.py (Docker) or cron
        │
        ▼
nozzler.py <printer>
  ├─ 1. Get-Printer-Attributes ──► no answer? ─────────────► printer_unreachable
  │                             ──► paper out / error? ────► alert, stop (no print)
  ├─ 2. Choose a format the printer accepts (JPEG > PDF > PWG raster)
  ├─ 3. Draw the page at the printer's paper size (+ photo, in photo mode)
  ├─ 4. Print-Job
  └─ 5. Poll the job until it finishes
          └─ paper out / error appears mid-job? ──► alert, cancel the job
```

Each run is independent. Nozzler keeps no state between runs: it asks the printer what is true right now, acts on it, and exits with a code that says what happened.

## Why IPP

Nozzler needs to do two things: print, and find out what is wrong when printing can't happen. Most ways of talking to a printer only do one:

| Approach | Prints | Reports status | Cost |
|---|---|---|---|
| Raw port 9100 | Yes | No | Needs printer-specific data |
| SNMP | No | Yes | A second protocol to support |
| CUPS (`lp`) | Yes | Partly, through CUPS | A daemon and a driver inside the container |
| Vendor protocol (ESC/P-R) | Yes | Yes | Works for one brand only |
| **IPP** | **Yes** | **Yes** | One protocol, any brand |

IPP does both through the same connection. The printer reports structured status (`printer-state-reasons` such as `media-empty-error`) and ink levels, and accepts the job. Because AirPrint, Mopria and IPP Everywhere are all built on IPP, almost every network printer from the last decade supports it, without drivers.

Nozzler implements just the slice of IPP it needs: four operations and the binary encoding, about 200 lines of Python with no library. That keeps the Docker image small and leaves nothing printer-specific in the code.

## Encryption: try plain, upgrade on request

Some printers accept plain `ipp://`, some only accept encrypted `ipps://` and answer plain requests with HTTP 426 (Upgrade Required). Recent Epson firmware does the latter.

Nozzler tries plain IPP first and switches to encryption when it sees a 426. That way the defaults work on both kinds of printer, and the log tells you to set `PRINTER_TLS=true` to skip the extra request. It doesn't verify the printer's certificate: printers ship with self-signed certificates that no client could verify, so checking would only make encryption unusable. The encryption still protects the connection against passive eavesdropping on your network.

The 426 case is also why an HTTP error is reported differently from silence. A printer that answers with an error is clearly on and reachable, so the alert says "refused the request" and points at the settings, not at the power switch.

## Paper-out is checked twice

You might expect a printer to know when its paper tray is empty. Many inkjets, including Epsons, don't: they only find out when they try to pull in a sheet. So Nozzler checks in two places:

1. **Before printing.** This catches whatever the printer already knows: a jam, an open cover, empty ink, or paper-out on printers that can sense it.
2. **While the job runs.** If the job stops with `media-needed` or `media-empty`, that is the moment many printers discover the empty tray.

As a result, the maintenance print is itself the most reliable paper check. `--status-only` exists for checks between prints, but on printers like these it only catches what the printer has already noticed.

## Stuck jobs are canceled

When a print stops for lack of paper, Nozzler cancels it by default. Otherwise the page would print whenever someone next loads paper, maybe days later and in the middle of another job. Canceling also keeps every run independent: the next scheduled run starts from a clean queue. `--keep-job` leaves the job queued if you prefer it to print as soon as paper goes in.

## Format choice

The page is drawn as an image, then encoded in a format the printer accepts:

1. **JPEG first.** IPP Everywhere and AirPrint both require it, and it is the best-exercised path in real printers.
2. **PDF second.** Common on office printers.
3. **PWG raster last.** It is the raw raster format IPP Everywhere also requires. Nozzler writes it in pure Python, which works but is slower and produces larger files.

If a printer only accepts grayscale PWG raster, Nozzler warns you, because a grayscale page would never fire the color nozzles, which defeats the purpose.

Nozzler only sends job settings the printer says it supports. Printers may reject unknown settings, and a maintenance print must not fail over an optional detail.

## Alerts

Alerts are webhooks because nearly everything can receive one: Home Assistant, Node-RED, Discord, ntfy, n8n. The generic JSON format carries both a ready-made `message` sentence for humans and structured fields (`event`, `state_reasons`, ink levels) for automations.

Nozzler sends only problem events by default. Success and low-ink messages can be turned on, but a notification on every routine print is easy to start ignoring, and then the paper-out alert gets ignored too.

A failed webhook doesn't change the exit code. The exit code describes the printer, and the log records the delivery failure.

## Why the Docker scheduler is a Python loop

The container can schedule itself (`CRON_SCHEDULE`). The obvious way to do that is to run cron inside the container, but cron is a poor fit there:

- It starts jobs with an empty environment, so `WEBHOOK_URL` and every other setting would vanish.
- It logs to syslog, which doesn't exist in a slim container, instead of to `docker logs`.
- As the container's main process it doesn't respond properly to `docker stop`.

`scheduler.py` is a small loop that avoids all three. It reads the cron expression with the `croniter` library, sleeps until the next time, and runs `nozzler.py` as a separate process, so a crash in one run can't take the schedule down. After every run it recalculates the next time from the current clock. That's deliberate: if the host was asleep through two scheduled times, you get the next print on schedule, not a burst of make-up prints.

When `CRON_SCHEDULE` is unset, the same entry point simply runs Nozzler once and passes its exit code through. One image serves both ways of scheduling: by the container itself, or by something outside it (host cron, a Kubernetes CronJob, a systemd timer).
