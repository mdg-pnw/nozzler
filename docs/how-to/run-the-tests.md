# Run the tests

The test suite needs no printer and no internet access. It starts a mock IPP printer and a mock Unsplash API on localhost, runs Nozzler against them, and checks exit codes, webhook events and job handling.

## Run the suite

From the repository root:

```bash
pip install -r requirements.txt
python3 tests/test_scenarios.py
```

`openssl` must be on the path; the TLS test uses it to make a throwaway self-signed certificate. The suite takes about 30 seconds and ends with `ALL PASSED`, or lists failures with what was expected:

```
PASS  paper out discovered mid-job       rc=2 events=['paper_out']
PASS  TLS-only printer (HTTP 426), auto-switch rc=0 events=[]
...
ALL PASSED
```

The process exits with 0 when everything passes and 1 otherwise, so it works in CI.

## What is covered

| Area | Scenarios |
|---|---|
| Printing | Normal print, job purged from the printer's history, format rejected, job aborted, job that never finishes |
| Printer problems | Paper out before printing, paper out discovered mid-job (job canceled, or kept with `--keep-job`), jam, low ink with warnings on and off |
| Connection | Unreachable printer (alert on and off), TLS-only printer answering HTTP 426 (auto-switch, and `--tls` up front) |
| Modes | `--status-only` with and without a problem |
| Webhooks | Generic, Discord and ntfy payload shapes |
| Formats | JPEG chosen when available |
| Photo mode | Most colorful candidate chosen and download tracked; bad key, rate limit and failing image CDN all fall back to the plain pattern; missing key is a configuration error |

## Add a scenario

Printer behaviors live in `MockPrinter` in `tests/test_scenarios.py`. Each scenario name changes what the mock reports in `printer_attrs()` or how `handle()` answers job requests. To add one:

1. Add the behavior to `MockPrinter`, keyed on a new scenario name.
2. Add a row to `CASES`: name, scenario, extra command-line options, expected exit code, expected webhook events.

## Testing against a simulated real printer

The mock printer is small on purpose. For an end-to-end check against a full IPP implementation, CUPS's `ippeveprinter` simulates an IPP Everywhere printer (Debian/Ubuntu package `cups-ipp-utils`):

```bash
ippeveprinter -p 8631 -f image/jpeg,image/pwg-raster -k -d /tmp/spool "TestPrinter" &
python3 nozzler.py 127.0.0.1 --port 8631
```

`-k` keeps the received files in `/tmp/spool` so you can inspect them. To check PWG raster output on its own, CUPS's `pwgtopdf` filter (package `cups-filters`) converts it to PDF.
