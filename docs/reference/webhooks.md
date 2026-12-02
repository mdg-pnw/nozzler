# Webhooks reference

Nozzler sends an HTTP `POST` to `WEBHOOK_URL` for each event below. For setup recipes, see [Receive alerts](../how-to/receive-alerts.md).

## Events

| Event | Severity | Sent when | Controlled by |
|---|---|---|---|
| `paper_out` | `critical` | The printer reports `media-empty` or `media-needed`, before or during the print | Always |
| `printer_error` | `critical` | The printer reports an error state (jam, cover open, ink empty, offline, ...) or is not accepting jobs. See [status codes](printer-compatibility.md#how-printer-status-is-classified) | Always |
| `printer_unreachable` | `critical` | No answer on the network, or the printer refused the connection with an HTTP error | `NOTIFY_UNREACHABLE` (default on) |
| `print_failed` | `critical` | The job was rejected, aborted or canceled, the connection dropped while sending it, or it didn't finish within `JOB_TIMEOUT` | Always |
| `printer_warning` | `warning` | The printer reports a warning such as low ink. Doesn't stop the print | `NOTIFY_WARNINGS` (default off) |
| `print_success` | `info` | The maintenance page finished printing | `NOTIFY_SUCCESS` (default off) |

At most one problem event is sent per run, since the run stops at the first problem. A `printer_warning` can be sent in addition, before the print.

## Delivery

- Up to 2 attempts, 2 seconds apart, each with a 15-second timeout.
- Any response below 400 counts as delivered (redirects are followed).
- A failed delivery is logged (`Webhook could not be delivered`) but doesn't change the exit code.
- `--dry-run` never sends webhooks.

## `generic` format

`Content-Type: application/json`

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
    "markers": [
      {"name": "Black", "color": "#000000", "level": 80},
      {"name": "Yellow", "color": "#FFFF00", "level": null}
    ]
  },
  "timestamp": "2026-12-02T19:40:56+00:00",
  "source": "nozzler/1.0.0",
  "reasons": ["media-needed-error"],
  "job_id": 42
}
```

| Field | Type | Description |
|---|---|---|
| `event` | string | One of the events above |
| `severity` | string | `critical`, `warning` or `info` |
| `message` | string | A complete sentence, ready to use as a notification body |
| `printer.host` | string | The address Nozzler was given |
| `printer.state` | string | `idle`, `processing` or `stopped`. Absent for `printer_unreachable` |
| `printer.state_reasons` | string[] | Raw IPP `printer-state-reasons`, excluding `none` |
| `printer.state_message` | string | The printer's own status text, often empty |
| `printer.make_model` | string | As reported by the printer |
| `printer.accepting_jobs` | boolean | Whether the printer accepts new jobs |
| `printer.markers` | object[] | Ink or toner supplies. `level` is a percentage, or `null` when the printer doesn't report it |
| `timestamp` | string | ISO 8601, UTC |
| `source` | string | `nozzler/<version>` |
| `reasons` | string[] | Present on `paper_out`, `printer_error` and `printer_warning`: the reasons that caused the event |
| `job_id` | integer | Present on events about a specific print job |
| `job_state_reasons` | string[] | Present on `print_failed` when the job was aborted or canceled |

For `printer_unreachable`, `printer` contains only `host`.

## `discord` format

A Discord webhook message with one embed:

| Embed part | Content |
|---|---|
| Sender name | `Nozzler` |
| Title | `Printer <host>: <event with spaces>`, e.g. `Printer 192.168.1.50: paper out` |
| Description | The `message` sentence |
| Color | Red for `critical`, yellow for `warning`, green for `info` |
| Fields | Model, State, Reasons (if any), Ink (supplies with known levels) |
| Timestamp | Event time |

## `ntfy` format

The body is the plain-text `message`. Headers:

| Header | Value |
|---|---|
| `Title` | `Printer <host>: <event with spaces>` |
| `Tags` | `printer` |
| `Priority` | `high` for `critical`, `default` for `warning`, `low` for `info` |
