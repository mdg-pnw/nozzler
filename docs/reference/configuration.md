# Configuration reference

Every option of `nozzler.py` can be given on the command line or as an environment variable. The Docker scheduler's own variables are listed in the [Docker reference](docker.md#scheduler-variables).

## Rules

- **Precedence:** a command-line option wins over the environment variable, which wins over the default.
- **On/off variables** accept `true`, `1`, `yes` or `on`, in any case. Anything else means off.
- **`.env` files:** one `NAME=value` per line, values unquoted. Quotes are passed through literally by `docker run --env-file`.
- **The notification options** also have a `--no-` form (for example `--no-notify-unreachable`) to switch them off for one run even when the environment variable turns them on.

## Printer connection

| Option | Env var | Default | Description |
|---|---|---|---|
| `printer` (positional) | `PRINTER_IP` | | Printer IP address or hostname. Required, as an argument or the env var |
| `--port` | `PRINTER_PORT` | `631` | IPP port |
| `--path` | `PRINTER_PATH` | auto | IPP resource path. When unset, tries `/ipp/print`, `/ipp`, `/ipp/printer` and `/` in that order. Use `/printers/<name>` for a CUPS queue |
| `--tls` | `PRINTER_TLS` | off | Use encrypted IPP (`ipps://`). Self-signed certificates are accepted. When off, a printer that answers HTTP 426 is switched to `ipps://` automatically |
| `--timeout` | `PRINTER_TIMEOUT` | `10` | Network timeout in seconds for each request to the printer. Sending the print job allows at least 120 seconds |

## Test page

| Option | Env var | Default | Description |
|---|---|---|---|
| `--pattern` | `PATTERN` | `compact` | `compact`: C/M/Y/K bars and a nozzle check grid. `full`: adds R/G/B bars and a gray ramp. `photo`: the compact pattern plus an Unsplash photo and its details |
| `--bar-height` | `BAR_HEIGHT` | `0.4` | Height of each solid color bar, in inches |
| `--media` | `MEDIA` | printer's `media-default` | Paper size as a PWG self-describing media name, e.g. `na_letter_8.5x11in`, `iso_a4_210x297mm`. Falls back to Letter if the printer reports none |
| `--format` | `DOC_FORMAT` | auto | Force `image/jpeg`, `application/pdf` or `image/pwg-raster`. Auto picks the first of these the printer supports, in that order |
| `--quality` | `PRINT_QUALITY` | printer's default | `draft`, `normal` or `high`. Ignored if the printer doesn't list the value as supported |
| `--save-pattern FILE` | `SAVE_PATTERN` | | Also write the generated document to `FILE`, in the format being sent to the printer |

## Photo page

These apply when `--pattern photo` is set.

| Option | Env var | Default | Description |
|---|---|---|---|
| `--unsplash-key` | `UNSPLASH_ACCESS_KEY` | | Unsplash Access Key. Required for photo mode; its absence is a configuration error |
| `--unsplash-query` | `UNSPLASH_QUERY` | `colorful` | Search term for the random photos. Empty means any photo |
| `--unsplash-candidates` | `UNSPLASH_CANDIDATES` | `10` | Number of random photos to fetch and score, 1 to 30. The most colorful is printed |
| `--unsplash-api` | `UNSPLASH_API_URL` | `https://api.unsplash.com` | API base URL. Only for pointing tests at a mock server; hidden from `--help` |

## Behavior

| Option | Env var | Default | Description |
|---|---|---|---|
| `--status-only` | `STATUS_ONLY` | off | Check status and send alerts, but don't print |
| `--dry-run` | `DRY_RUN` | off | Check status and build the page, but send no print job and no webhook. Photo mode still fetches a photo |
| `--job-timeout` | `JOB_TIMEOUT` | `300` | Seconds to wait for the print to finish before reporting `print_failed` and canceling the job |
| `--poll-interval` | `POLL_INTERVAL` | `5` | Seconds between job status checks while printing |
| `--keep-job` | `KEEP_JOB` | off | On paper-out, an error or a timeout, leave the job queued instead of canceling it |

## Notifications

| Option | Env var | Default | Description |
|---|---|---|---|
| `--webhook-url` | `WEBHOOK_URL` | | Where alerts are sent. Without it, alerts are only logged |
| `--webhook-format` | `WEBHOOK_FORMAT` | `generic` | `generic` (JSON), `discord` or `ntfy`. See [webhooks](webhooks.md) |
| `--notify-success` / `--no-notify-success` | `NOTIFY_SUCCESS` | off | Also send `print_success` after a successful print |
| `--notify-warnings` / `--no-notify-warnings` | `NOTIFY_WARNINGS` | off | Also send `printer_warning`, e.g. for low ink |
| `--notify-unreachable` / `--no-notify-unreachable` | `NOTIFY_UNREACHABLE` | on | Send `printer_unreachable` when the printer can't be reached |

## Other

| Option | Env var | Default | Description |
|---|---|---|---|
| `-v`, `--verbose` | `VERBOSE` | off | Debug logging, including each IPP path tried |
| `--version` | | | Print the version and exit |
| `-h`, `--help` | | | Show all options and exit |

## Exit codes

| Code | Meaning |
|---|---|
| `0` | Printed successfully, or status OK with `--status-only`, or `--dry-run` completed |
| `1` | Usage or configuration error (unknown option, `--pattern photo` without a key), or an internal error |
| `2` | Printer needs attention: paper out, jam, ink empty, not accepting jobs, or another error state |
| `3` | Printer unreachable, or it refused the connection with an HTTP error |
| `4` | Print job rejected, aborted, canceled, or not finished within `--job-timeout` |
