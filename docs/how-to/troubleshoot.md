# Troubleshoot

Start with a verbose dry run. It checks the printer without printing or sending webhooks, and shows each connection attempt:

```bash
docker compose exec nozzler python /app/nozzler.py --dry-run -v
```

## Connection problems

### "HTTP 426 Upgrade Required"

The printer is reachable but only accepts encrypted IPP. Many newer printers, including recent Epson firmware, ship that way. Current versions of Nozzler switch to encrypted IPP (`ipps://`) automatically. Set this to skip the first unencrypted attempt:

```
PRINTER_TLS=true
```

### "Connection refused", "timed out" or "No route to host"

The printer did not answer at all.

- Confirm the IP from the printer's own network status page, not just the router. Give the printer a DHCP reservation so it doesn't change.
- Make sure the printer is on. Sleep mode is fine, since printers wake for network jobs. A printer that has fully powered itself off is not: turn off the printer's **Power Off Timer** (on Epson, in the printer's settings menu or its web page at `http://<printer-ip>`).
- Test from the Docker host: `curl -k -s -o /dev/null -w "%{http_code}\n" https://<printer-ip>:631/ipp/print`. Any HTTP code (even 400 or 405) means the IPP endpoint is there; `000` means nothing answered.
- If the printer is on a separate VLAN or guest network, allow TCP port 631 from the Docker host.

### "No IPP printer found ... (tried /ipp/print, /ipp, /ipp/printer, /)"

The printer answers but not at any usual IPP path. Find the right one on the printer's web page or in its AirPrint/Bonjour details (`rp=` value), then set it:

```
PRINTER_PATH=/ipp/print
```

For a USB printer shared through CUPS, point Nozzler at the CUPS server and queue instead: `PRINTER_IP=<cups-host>` and `PRINTER_PATH=/printers/<queue-name>`.

### "The printer answered but refused the request: HTTP 401/403"

The printer requires authentication for IPP, which Nozzler does not support. Allow IPP printing without a password in the printer's security settings.

## Printing problems

### The job never finishes ("did not finish within 300s")

Look at the printer's panel for an error. If the printer is just slow (photo mode at high quality on an older printer), raise `JOB_TIMEOUT`.

### "Printer rejected the job: client-error-document-format-not-supported"

Force a different format, trying each in turn:

```bash
docker compose exec nozzler python /app/nozzler.py --format application/pdf
docker compose exec nozzler python /app/nozzler.py --format image/pwg-raster
```

Then put the one that works in `.env` as `DOC_FORMAT`.

### The page prints in grayscale

The log says `Printer's PWG raster mode is grayscale only`. Force JPEG with `DOC_FORMAT=image/jpeg` if the printer accepts it. Otherwise the color nozzles are not being exercised. See [printer compatibility](../reference/printer-compatibility.md).

### Paper-out is not detected until a print starts

That is normal for most inkjets; see [Architecture](../explanation/architecture.md#paper-out-is-checked-twice). `--status-only` checks cannot catch it on those printers.

## Docker problems

### Compose tries to pull `nozzler` from Docker Hub

The service needs `build: .` and `pull_policy: build`. Use the `docker-compose.yml` from the repository.

### Settings in `.env` are ignored

- The service needs `env_file: .env`. Compose's automatic `.env` loading only fills `${VAR}` placeholders in the compose file; it doesn't pass variables into the container.
- Remove quotes around values. `CRON_SCHEDULE="17 10 * * 1"` arrives with the quote characters and is rejected.
- Run `docker compose up -d` after editing `.env`, so the container is recreated.

### Prints happen at the wrong time

Set `TZ` (for example `TZ=America/Los_Angeles`). Without it the schedule runs in UTC. The log shows how each run time was interpreted: `SCHED   Next run: 2026-12-07 10:17 PST`.

### "Invalid CRON_SCHEDULE"

The schedule must have exactly five fields: minute, hour, day of month, month, day of week. Shortcuts like `@daily` and six-field (seconds) schedules are not accepted.

### Unexpected pages after a reboot or rebuild

`RUN_ON_START=true` prints whenever the container starts. Set it to `false` once you have confirmed things work.

## Webhook problems

- Check the log for `Webhook sent` or `Webhook attempt 1 failed: ...`.
- The URL must be reachable from inside the container. `localhost` there means the container itself; use the host's LAN IP or hostname instead.
- `--dry-run` never sends webhooks. Use the test in [Receive alerts](receive-alerts.md#test-your-setup).

## Photo mode problems

See [Enable photo mode](enable-photo-mode.md#if-something-goes-wrong).
