# Printer compatibility reference

## Requirements

Nozzler works with any printer that:

1. Is reachable over the network and supports **IPP**, the Internet Printing Protocol (RFC 8011). Printers advertised as supporting **IPP Everywhere**, **AirPrint** or **Mopria** all do.
2. Accepts at least one of these document formats: `image/jpeg`, `application/pdf` or `image/pwg-raster`. IPP Everywhere and AirPrint printers accept JPEG.

USB-only printers work if they are shared through a CUPS server: point Nozzler at the server with `PRINTER_PATH=/printers/<queue-name>`.

Nozzler doesn't support raw port 9100 (JetDirect), LPD, or printers that need a username and password for IPP.

## Tested printers

| Printer | Connection | Notes |
|---|---|---|
| Epson ET-2760 | Wi-Fi, `ipps://` | Firmware refuses unencrypted IPP (HTTP 426); Nozzler switches automatically. Reports paper-out only once a job tries to feed |
| CUPS `ippeveprinter` simulator | `ipp://` | Reference IPP Everywhere implementation, used in development |

## Protocol details

| | |
|---|---|
| IPP version sent | 2.0 |
| Operations used | `Get-Printer-Attributes`, `Print-Job`, `Get-Job-Attributes`, `Cancel-Job` |
| Requesting user name | `nozzler` |
| Default port | 631, for both `ipp://` and `ipps://` |
| Paths tried, in order | `/ipp/print`, `/ipp`, `/ipp/printer`, `/` (unless `PRINTER_PATH` is set) |
| TLS | Certificates are not verified; printers almost always use self-signed certificates |

## Document formats

| Format | Preference | Notes |
|---|---|---|
| `image/jpeg` | 1st | Page rendered at 300 dpi. Sent with `print-scaling=fit` when supported |
| `application/pdf` | 2nd | Single page, exact paper size |
| `image/pwg-raster` | 3rd | Generated in pure Python at the lowest supported resolution of 300 dpi or more. Color (`srgb_8`) when supported; otherwise grayscale (`sgray_8`) with a warning, since color nozzles would not be exercised |

Override the choice with `DOC_FORMAT`.

## Job attributes sent

Only attributes the printer reports as supported are sent, so unsupported ones are never rejected.

| Attribute | Value |
|---|---|
| `media` | `MEDIA`, or the printer's `media-default`, or `na_letter_8.5x11in` |
| `print-color-mode` | `color` |
| `print-scaling` | `fit` (JPEG and PDF only) |
| `print-quality` | From `PRINT_QUALITY`, if set |

## How printer status is classified

Nozzler reads `printer-state-reasons`. Printers add a suffix to each reason: `-error`, `-warning` or `-report`. Nozzler strips the suffix to get the base keyword, then classifies it:

| Class | Base keywords | Result |
|---|---|---|
| Paper out | `media-empty`, `media-needed`, with any suffix | `paper_out` event, no print (or job canceled), exit 2 |
| Error | `media-jam`, `cover-open`, `door-open`, `interlock-open`, `input-tray-missing`, `output-area-full`, `output-tray-missing`, `marker-supply-empty`, `toner-empty`, `marker-waste-full`, `offline`, `shutdown`, `paused`, `spool-area-full`, `other`, and any other reason ending in `-error` | `printer_error` event, no print (or job canceled), exit 2 |
| Warning | `marker-supply-low`, `toner-low`, `media-low`, `marker-waste-almost-full`, `developer-low`, `opc-near-eol`, and any other reason ending in `-warning` | Logged; `printer_warning` event if `NOTIFY_WARNINGS` is on; printing continues |
| Ignored | Other reasons ending in `-report`, unrecognized reasons with no suffix, and `none` | Logged only |

A printer that reports `printer-is-accepting-jobs = false` is treated as an error.

Ink levels come from `marker-names`, `marker-colors` and `marker-levels`. Negative levels (which IPP uses for "unknown") are reported as `null`.
