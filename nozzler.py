#!/usr/bin/env python3
"""
nozzler.py - Keep an inkjet print head from drying out.

Prints a small color test pattern on a schedule and checks printer status,
sending a webhook when the printer needs attention (out of paper, jammed,
unreachable, ...).

It speaks plain IPP (Internet Printing Protocol, RFC 8011) directly to the
printer, so it works with any network printer that supports driverless
printing: IPP Everywhere, AirPrint, or Mopria. No CUPS, no drivers.

Only dependency: Pillow (used to draw the test pattern).

Exit codes:
    0  success (printed, or status OK in --status-only mode)
    1  usage / internal error
    2  printer needs attention (out of paper, jam, ink empty, ...)
    3  printer unreachable
    4  print job failed or did not finish in time
"""

from __future__ import annotations

import argparse
import datetime as dt
import http.client
import io
import json
import logging
import os
import re
import socket
import ssl
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any

__version__ = "1.0.0"

log = logging.getLogger("nozzler")

EXIT_OK, EXIT_USAGE, EXIT_ATTENTION, EXIT_UNREACHABLE, EXIT_JOB_FAILED = 0, 1, 2, 3, 4


# =============================================================================
# Minimal IPP/1.1 + 2.0 encoder/decoder
# =============================================================================
# IPP is a simple binary format carried over HTTP POST. Implementing the small
# subset we need avoids pulling in CUPS or an async IPP library.

# Delimiter tags
TAG_OPERATION, TAG_JOB, TAG_END, TAG_PRINTER = 0x01, 0x02, 0x03, 0x04
# Value tags
TAG_UNSUPPORTED, TAG_UNKNOWN, TAG_NOVALUE = 0x10, 0x12, 0x13
TAG_INTEGER, TAG_BOOLEAN, TAG_ENUM = 0x21, 0x22, 0x23
TAG_OCTET, TAG_DATETIME, TAG_RESOLUTION, TAG_RANGE = 0x30, 0x31, 0x32, 0x33
TAG_BEGIN_COLLECTION, TAG_TEXT_LANG, TAG_NAME_LANG, TAG_END_COLLECTION = 0x34, 0x35, 0x36, 0x37
TAG_TEXT, TAG_NAME, TAG_KEYWORD, TAG_URI = 0x41, 0x42, 0x44, 0x45
TAG_URISCHEME, TAG_CHARSET, TAG_LANGUAGE, TAG_MIME, TAG_MEMBERNAME = 0x46, 0x47, 0x48, 0x49, 0x4A

# Operations
OP_PRINT_JOB = 0x0002
OP_CANCEL_JOB = 0x0008
OP_GET_JOB_ATTRIBUTES = 0x0009
OP_GET_PRINTER_ATTRIBUTES = 0x000B

PRINTER_STATES = {3: "idle", 4: "processing", 5: "stopped"}
JOB_STATES = {3: "pending", 4: "pending-held", 5: "processing", 6: "processing-stopped",
              7: "canceled", 8: "aborted", 9: "completed"}

STATUS_NAMES = {
    0x0000: "successful-ok",
    0x0001: "successful-ok-ignored-or-substituted-attributes",
    0x0002: "successful-ok-conflicting-attributes",
    0x0400: "client-error-bad-request",
    0x0401: "client-error-forbidden",
    0x0402: "client-error-not-authenticated",
    0x0403: "client-error-not-authorized",
    0x0405: "client-error-not-possible",
    0x0406: "client-error-not-found",
    0x040A: "client-error-document-format-not-supported",
    0x040B: "client-error-attributes-or-values-not-supported",
    0x0500: "server-error-internal-error",
    0x0501: "server-error-operation-not-supported",
    0x0506: "server-error-not-accepting-jobs",
    0x0507: "server-error-busy",
}


class IppError(Exception):
    """IPP-level error (the printer answered, but not with success)."""

    def __init__(self, status: int, message: str = ""):
        self.status = status
        name = STATUS_NAMES.get(status, f"0x{status:04x}")
        super().__init__(f"{name}{': ' + message if message else ''}")


class PrinterUnreachable(Exception):
    """Network-level failure: no route, refused, timeout, bad HTTP, ...

    http_status is set when the printer did answer, but with an HTTP error.
    """

    def __init__(self, message: str, http_status: int | None = None):
        super().__init__(message)
        self.http_status = http_status


class TlsRequired(PrinterUnreachable):
    """HTTP 426: the printer only accepts IPP over TLS (ipps://)."""


def _enc_attr(tag: int, name: str, values: Any) -> bytes:
    """Encode one attribute (possibly multi-valued)."""
    if not isinstance(values, (list, tuple)):
        values = [values]
    out = bytearray()
    for i, v in enumerate(values):
        n = name.encode() if i == 0 else b""
        if tag in (TAG_INTEGER, TAG_ENUM):
            data = struct.pack(">i", v)
        elif tag == TAG_BOOLEAN:
            data = b"\x01" if v else b"\x00"
        elif tag == TAG_RESOLUTION:
            data = struct.pack(">iib", v[0], v[1], 3)  # 3 = dots per inch
        else:
            data = v.encode() if isinstance(v, str) else bytes(v)
        out += struct.pack(">BH", tag, len(n)) + n + struct.pack(">H", len(data)) + data
    return bytes(out)


def build_request(operation: int, request_id: int, printer_uri: str,
                  op_attrs: list[tuple[int, str, Any]] | None = None,
                  job_attrs: list[tuple[int, str, Any]] | None = None) -> bytes:
    body = bytearray(struct.pack(">BBHI", 2, 0, operation, request_id))
    body.append(TAG_OPERATION)
    body += _enc_attr(TAG_CHARSET, "attributes-charset", "utf-8")
    body += _enc_attr(TAG_LANGUAGE, "attributes-natural-language", "en")
    body += _enc_attr(TAG_URI, "printer-uri", printer_uri)
    for tag, name, val in op_attrs or []:
        body += _enc_attr(tag, name, val)
    if job_attrs:
        body.append(TAG_JOB)
        for tag, name, val in job_attrs:
            body += _enc_attr(tag, name, val)
    body.append(TAG_END)
    return bytes(body)


def _dec_value(tag: int, data: bytes) -> Any:
    if tag in (TAG_INTEGER, TAG_ENUM) and len(data) == 4:
        return struct.unpack(">i", data)[0]
    if tag == TAG_BOOLEAN:
        return data != b"\x00"
    if tag == TAG_RESOLUTION and len(data) == 9:
        x, y, units = struct.unpack(">iib", data)
        return (x, y, "dpi" if units == 3 else "dpcm")
    if tag == TAG_RANGE and len(data) == 8:
        return struct.unpack(">ii", data)
    if tag in (TAG_TEXT_LANG, TAG_NAME_LANG) and len(data) >= 4:
        ln = struct.unpack(">H", data[:2])[0]
        tl = struct.unpack(">H", data[2 + ln:4 + ln])[0]
        return data[4 + ln:4 + ln + tl].decode("utf-8", "replace")
    if tag in (TAG_UNSUPPORTED, TAG_UNKNOWN, TAG_NOVALUE):
        return None
    if tag in (TAG_OCTET, TAG_DATETIME):
        return data
    return data.decode("utf-8", "replace")


def parse_response(raw: bytes) -> tuple[int, dict[str, dict[str, Any]]]:
    """Return (status_code, {group_name: {attr: value-or-list}}).

    Multiple groups of the same kind (e.g. several job groups) are merged;
    we never request more than one, so that is fine.
    """
    if len(raw) < 9:
        raise PrinterUnreachable(f"short IPP response ({len(raw)} bytes)")
    _ver_major, _ver_minor, status, _req_id = struct.unpack(">BBHI", raw[:8])
    groups: dict[str, dict[str, Any]] = {}
    group_names = {TAG_OPERATION: "operation", TAG_JOB: "job", TAG_PRINTER: "printer", 0x05: "unsupported"}
    pos = 8
    current: dict[str, Any] | None = None
    last_name = ""
    # Stack for collections: list of (dict, current_member_name)
    stack: list[list[Any]] = []

    def store(target: dict[str, Any], name: str, value: Any, additional: bool) -> None:
        if additional and name in target:
            if isinstance(target[name], list) and target.get("__multi__" + name):
                target[name].append(value)
            else:
                target[name] = [target[name], value]
                target["__multi__" + name] = True
        else:
            target[name] = value

    while pos < len(raw):
        tag = raw[pos]
        pos += 1
        if tag == TAG_END:
            break
        if tag < 0x10:  # delimiter
            current = groups.setdefault(group_names.get(tag, f"group-{tag}"), {})
            continue
        name_len = struct.unpack(">H", raw[pos:pos + 2])[0]
        pos += 2
        name = raw[pos:pos + name_len].decode("utf-8", "replace")
        pos += name_len
        val_len = struct.unpack(">H", raw[pos:pos + 2])[0]
        pos += 2
        data = raw[pos:pos + val_len]
        pos += val_len
        if current is None:
            current = groups.setdefault("operation", {})

        if stack:  # inside a collection
            coll, member = stack[-1]
            if tag == TAG_MEMBERNAME:
                stack[-1][1] = data.decode()
                continue
            if tag == TAG_END_COLLECTION:
                stack.pop()
                continue
            if tag == TAG_BEGIN_COLLECTION:
                new: dict[str, Any] = {}
                store(coll, member, new, member in coll)
                stack.append([new, ""])
                continue
            store(coll, member, _dec_value(tag, data), member in coll)
            continue

        additional = name_len == 0
        attr_name = last_name if additional else name
        last_name = attr_name
        if tag == TAG_BEGIN_COLLECTION:
            new = {}
            store(current, attr_name, new, additional)
            stack.append([new, ""])
            continue
        store(current, attr_name, _dec_value(tag, data), additional)

    # strip bookkeeping keys
    def clean(d: Any) -> Any:
        if isinstance(d, dict):
            return {k: clean(v) for k, v in d.items() if not k.startswith("__multi__")}
        if isinstance(d, list):
            return [clean(x) for x in d]
        return d

    return status, clean(groups)


def as_list(v: Any) -> list[Any]:
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


class IppClient:
    def __init__(self, host: str, port: int, path: str, tls: bool, timeout: float):
        self.host, self.port, self.path, self.tls, self.timeout = host, port, path, tls, timeout
        self._req_id = 0

    @property
    def uri(self) -> str:
        scheme = "ipps" if self.tls else "ipp"
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"{scheme}://{host}:{self.port}{self.path}"

    def _post(self, body: bytes, timeout: float | None = None) -> bytes:
        t = timeout or self.timeout
        try:
            if self.tls:
                # Printers almost always use self-signed certificates.
                ctx = ssl.create_default_context()
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
                conn: http.client.HTTPConnection = http.client.HTTPSConnection(
                    self.host, self.port, timeout=t, context=ctx)
            else:
                conn = http.client.HTTPConnection(self.host, self.port, timeout=t)
            conn.request("POST", self.path, body=body,
                         headers={"Content-Type": "application/ipp",
                                  "User-Agent": f"nozzler/{__version__}"})
            resp = conn.getresponse()
            data = resp.read()
            conn.close()
        except (OSError, socket.timeout, http.client.HTTPException, ssl.SSLError) as e:
            raise PrinterUnreachable(f"{self.uri}: {e}") from e
        if resp.status == 426:
            raise TlsRequired(f"{self.uri}: HTTP 426 {resp.reason}", 426)
        if resp.status != 200:
            raise PrinterUnreachable(f"{self.uri}: HTTP {resp.status} {resp.reason}", resp.status)
        return data

    def call(self, operation: int, op_attrs=None, job_attrs=None, document: bytes = b"",
             timeout: float | None = None) -> dict[str, dict[str, Any]]:
        self._req_id += 1
        body = build_request(operation, self._req_id, self.uri, op_attrs, job_attrs) + document
        status, groups = parse_response(self._post(body, timeout))
        if status >= 0x0100:
            msg = groups.get("operation", {}).get("status-message", "")
            raise IppError(status, msg if isinstance(msg, str) else "")
        return groups

    def get_printer_attributes(self) -> dict[str, Any]:
        groups = self.call(OP_GET_PRINTER_ATTRIBUTES, op_attrs=[
            (TAG_KEYWORD, "requested-attributes", "all"),
        ])
        return groups.get("printer", {})

    def print_job(self, document: bytes, doc_format: str, job_name: str,
                  job_attrs: list[tuple[int, str, Any]]) -> int:
        groups = self.call(OP_PRINT_JOB, op_attrs=[
            (TAG_NAME, "requesting-user-name", "nozzler"),
            (TAG_NAME, "job-name", job_name),
            (TAG_MIME, "document-format", doc_format),
        ], job_attrs=job_attrs, document=document, timeout=max(self.timeout, 120))
        job_id = groups.get("job", {}).get("job-id")
        if not isinstance(job_id, int):
            raise IppError(0x0500, "printer did not return a job-id")
        return job_id

    def get_job_attributes(self, job_id: int) -> dict[str, Any]:
        groups = self.call(OP_GET_JOB_ATTRIBUTES, op_attrs=[
            (TAG_INTEGER, "job-id", job_id),
            (TAG_NAME, "requesting-user-name", "nozzler"),
            (TAG_KEYWORD, "requested-attributes", ["job-state", "job-state-reasons",
                                                   "job-state-message", "job-impressions-completed"]),
        ])
        return groups.get("job", {})

    def cancel_job(self, job_id: int) -> None:
        self.call(OP_CANCEL_JOB, op_attrs=[
            (TAG_INTEGER, "job-id", job_id),
            (TAG_NAME, "requesting-user-name", "nozzler"),
        ])


def connect(host: str, port: int, path: str | None, tls: bool, timeout: float) -> tuple[IppClient, dict[str, Any]]:
    """Find a working IPP endpoint and return (client, printer attributes).

    IPP Everywhere / AirPrint / Mopria printers almost always answer at
    /ipp/print. A few use /ipp or /ipp/printer, and CUPS queues live under
    /printers/<name>. If --path is given we use only that.

    If the printer answers plain ipp:// with HTTP 426 (Upgrade Required), it
    only accepts encrypted IPP, so we switch to ipps:// on the same port.
    Many newer printers ship with unencrypted IPP turned off.
    """
    paths = [path] if path else ["/ipp/print", "/ipp", "/ipp/printer", "/"]
    last_err: Exception | None = None
    for p in paths:
        client = IppClient(host, port, p, tls, timeout)
        try:
            attrs = client.get_printer_attributes()
            if attrs:
                log.debug("IPP endpoint found at %s", client.uri)
                return client, attrs
        except IppError as e:
            last_err = e
            log.debug("%s: %s", client.uri, e)
            continue
        except TlsRequired:
            if tls:
                raise
            log.info("Printer requires encrypted IPP (HTTP 426); switching to ipps://. "
                     "Set PRINTER_TLS=true to skip this step.")
            return connect(host, port, path, True, timeout)
        except PrinterUnreachable as e:
            last_err = e
            # A network failure will not be fixed by trying another path,
            # but an HTTP 404 might be.
            if e.http_status in (400, 404):
                continue
            raise
    if isinstance(last_err, PrinterUnreachable):
        raise last_err
    raise PrinterUnreachable(f"no IPP printer found at {host}:{port} (tried {', '.join(paths)}): {last_err}")


# =============================================================================
# Printer status classification
# =============================================================================
# printer-state-reasons keywords (RFC 8011 + PWG 5100.x). Printers append
# -report / -warning / -error; we strip that to get the base keyword.

PAPER_OUT_REASONS = {"media-empty", "media-needed"}
ERROR_REASONS = {
    "media-jam", "cover-open", "door-open", "interlock-open", "input-tray-missing",
    "output-area-full", "output-tray-missing", "marker-supply-empty", "toner-empty",
    "marker-waste-full", "offline", "shutdown", "paused", "spool-area-full", "other",
}
WARNING_REASONS = {"marker-supply-low", "toner-low", "media-low", "marker-waste-almost-full",
                   "developer-low", "opc-near-eol"}


def base_reason(reason: str) -> tuple[str, str]:
    """'media-empty-error' -> ('media-empty', 'error')."""
    for suffix in ("-error", "-warning", "-report"):
        if reason.endswith(suffix):
            return reason[: -len(suffix)], suffix[1:]
    return reason, ""


@dataclass
class PrinterStatus:
    state: str
    reasons: list[str]
    message: str
    make_model: str
    accepting: bool
    markers: list[dict[str, Any]] = field(default_factory=list)

    @property
    def paper_out(self) -> list[str]:
        return [r for r in self.reasons if base_reason(r)[0] in PAPER_OUT_REASONS]

    @property
    def errors(self) -> list[str]:
        out = []
        for r in self.reasons:
            base, sev = base_reason(r)
            if base in PAPER_OUT_REASONS or sev in ("report",):
                continue
            if base in ERROR_REASONS or sev == "error":
                out.append(r)
        return out

    @property
    def warnings(self) -> list[str]:
        out = []
        for r in self.reasons:
            base, sev = base_reason(r)
            if r in self.errors or base in PAPER_OUT_REASONS or sev == "report":
                continue
            if base in WARNING_REASONS or sev == "warning":
                out.append(r)
        return out

    def to_dict(self) -> dict[str, Any]:
        return {"state": self.state, "state_reasons": self.reasons, "state_message": self.message,
                "make_model": self.make_model, "accepting_jobs": self.accepting, "markers": self.markers}


def parse_status(attrs: dict[str, Any]) -> PrinterStatus:
    reasons = [r for r in as_list(attrs.get("printer-state-reasons")) if r and r != "none"]
    names = as_list(attrs.get("marker-names"))
    colors = as_list(attrs.get("marker-colors"))
    levels = as_list(attrs.get("marker-levels"))
    markers = []
    for i, name in enumerate(names):
        lvl = levels[i] if i < len(levels) else None
        markers.append({
            "name": name,
            "color": colors[i] if i < len(colors) else None,
            # -1 = unavailable, -2 = unknown, -3 = "some remaining"
            "level": lvl if isinstance(lvl, int) and lvl >= 0 else None,
        })
    msg = attrs.get("printer-state-message") or ""
    return PrinterStatus(
        state=PRINTER_STATES.get(attrs.get("printer-state"), str(attrs.get("printer-state"))),
        reasons=reasons,
        message=msg if isinstance(msg, str) else "",
        make_model=str(attrs.get("printer-make-and-model") or attrs.get("printer-name") or "unknown"),
        accepting=bool(attrs.get("printer-is-accepting-jobs", True)),
        markers=markers,
    )


# =============================================================================
# Test pattern
# =============================================================================
# Design goal: fire every nozzle of every color, using little ink.
#
# Inkjet heads print in horizontal passes. Each color has a vertical column of
# nozzles; a solid bar that is taller than one pass and spans the page width
# makes every nozzle of that color fire many times. Solid C/M/Y/K bars do the
# real maintenance work. The thin line grid underneath is for *you*: gaps or
# missing lines in it are an early sign of a clog, just like the printer's
# built-in nozzle check.

PAGE_SIZES_IN = {"letter": (8.5, 11.0), "a4": (210 / 25.4, 297 / 25.4)}
MEDIA_NAMES = {"letter": "na_letter_8.5x11in", "a4": "iso_a4_210x297mm"}

# sRGB values that map to (nearly) a single ink on a CMYK inkjet.
SWATCHES_PRIMARY = [("Cyan", (0, 255, 255)), ("Magenta", (255, 0, 255)),
                    ("Yellow", (255, 255, 0)), ("Black", (0, 0, 0))]
SWATCHES_SECONDARY = [("Red", (255, 0, 0)), ("Green", (0, 255, 0)), ("Blue", (0, 0, 255))]


def media_size_inches(media: str) -> tuple[float, float] | None:
    """Parse a PWG self-describing media name, e.g. na_letter_8.5x11in."""
    m = re.search(r"_(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)(in|mm)$", media or "")
    if not m:
        return None
    w, h = float(m.group(1)), float(m.group(2))
    if m.group(3) == "mm":
        w, h = w / 25.4, h / 25.4
    return w, h


def _font(size: int):
    from PIL import ImageFont
    try:
        return ImageFont.load_default(size=size)  # Pillow >= 10.1
    except TypeError:
        return ImageFont.load_default()


def render_pattern(page_in: tuple[float, float], dpi: int, style: str, bar_height_in: float,
                   title_lines: list[str]):
    """Draw the test page. Returns (Pillow RGB image of the full page,
    y pixel where the pattern ends) so a photo section can go below it."""
    from PIL import Image, ImageDraw

    W, H = int(round(page_in[0] * dpi)), int(round(page_in[1] * dpi))
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    margin = int(0.5 * dpi)
    x0, x1 = margin, W - margin
    y = margin

    title_font, label_font = _font(max(12, dpi // 6)), _font(max(10, dpi // 10))
    for i, line in enumerate(title_lines):
        d.text((x0, y), line, fill="black", font=title_font if i == 0 else label_font)
        y += int((dpi // 6 if i == 0 else dpi // 9) * 1.4)
    y += int(0.1 * dpi)

    bar_h = max(1, int(bar_height_in * dpi))
    label_w = int(1.0 * dpi)
    gap = int(0.08 * dpi)

    swatches = SWATCHES_PRIMARY + (SWATCHES_SECONDARY if style == "full" else [])
    for name, rgb in swatches:
        d.text((x0, y + bar_h // 2 - dpi // 20), name, fill="black", font=label_font)
        d.rectangle([x0 + label_w, y, x1, y + bar_h - 1], fill=rgb)
        y += bar_h + gap

    # Nozzle-check style grid: staggered short vertical strokes per color.
    # A clogged nozzle shows up as a missing / broken stroke.
    y += int(0.1 * dpi)
    d.text((x0, y), "Nozzle check: look for gaps or missing lines", fill="black", font=label_font)
    y += int(0.2 * dpi)
    stroke_h = int(0.15 * dpi)
    line_w = max(1, dpi // 150)
    step = max(4, dpi // 25)
    for _name, rgb in SWATCHES_PRIMARY:
        for row in range(3):
            yy = y + row * (stroke_h // 2)
            off = (row * step) // 3
            for x in range(x0 + label_w + off, x1, step):
                d.rectangle([x, yy, x + line_w - 1, yy + stroke_h - 1], fill=rgb)
        d.text((x0, y + stroke_h // 2), _name, fill="black", font=label_font)
        y += stroke_h * 2 + gap

    if style == "full":
        # Neutral gray ramp: shows color balance and banding.
        y += gap
        ramp_h = int(0.3 * dpi)
        span = x1 - (x0 + label_w)
        d.text((x0, y + ramp_h // 2 - dpi // 20), "Gray ramp", fill="black", font=label_font)
        for i in range(span):
            v = int(255 * i / max(1, span - 1))
            d.line([(x0 + label_w + i, y), (x0 + label_w + i, y + ramp_h - 1)], fill=(v, v, v))
        y += ramp_h

    return img, y


# ---------------------------------------------------------------------------
# Photo section: a colorful Unsplash photo under the test pattern
# ---------------------------------------------------------------------------
# The test pattern stays exactly as it is (it guarantees every nozzle fires
# and shows clogs). The photo fills the otherwise blank lower half, laying
# down far more ink across all channels at varied densities: a heavier
# workout for the head.

class PhotoUnavailable(Exception):
    """Could not get a photo; the caller falls back to the test pattern."""


def _http_get(url: str, headers: dict[str, str] | None = None, timeout: float = 30) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": f"nozzler/{__version__}", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def colorfulness(img) -> float:
    """Hasler & Suesstrunk (2003) colorfulness metric. ~0 = gray, >80 = very colorful."""
    im = img.convert("RGB")
    im.thumbnail((120, 120))
    rg, yb = [], []
    for r, g, b in im.getdata():
        rg.append(r - g)
        yb.append(0.5 * (r + g) - b)
    n = len(rg)

    def mean_std(xs: list[float]) -> tuple[float, float]:
        m = sum(xs) / n
        return m, (sum((x - m) ** 2 for x in xs) / n) ** 0.5

    (m_rg, s_rg), (m_yb, s_yb) = mean_std(rg), mean_std(yb)
    return (s_rg ** 2 + s_yb ** 2) ** 0.5 + 0.3 * (m_rg ** 2 + m_yb ** 2) ** 0.5


def _with_params(url: str, **params: Any) -> str:
    """Add/replace query params on an Unsplash image URL (keeps ixid etc.)."""
    parts = urllib.parse.urlsplit(url)
    q = dict(urllib.parse.parse_qsl(parts.query))
    q.update({k: str(v) for k, v in params.items()})
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(q)))


def fetch_unsplash_photo(access_key: str, query: str, candidates: int, box_px: tuple[int, int],
                         api_base: str = "https://api.unsplash.com", timeout: float = 30):
    """Return (Pillow image cropped to box_px, photo metadata dict).

    Asks for several random photos in one API call, scores each thumbnail for
    colorfulness, and keeps the best. Thumbnails come from the image CDN,
    which does not count against Unsplash's API rate limit.
    """
    from PIL import Image, ImageOps

    auth = {"Authorization": f"Client-ID {access_key}", "Accept-Version": "v1"}
    params = {"orientation": "portrait", "content_filter": "high", "count": max(1, min(30, candidates))}
    if query:
        params["query"] = query
    url = f"{api_base.rstrip('/')}/photos/random?{urllib.parse.urlencode(params)}"
    try:
        photos = json.loads(_http_get(url, auth, timeout))
    except urllib.error.HTTPError as e:
        hint = {401: " (check UNSPLASH_ACCESS_KEY)", 403: " (rate limit reached?)",
                404: " (no photos match the query?)"}.get(e.code, "")
        raise PhotoUnavailable(f"Unsplash API HTTP {e.code}{hint}") from e
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise PhotoUnavailable(f"Unsplash API request failed: {e}") from e
    if isinstance(photos, dict):
        photos = [photos]
    if not photos:
        raise PhotoUnavailable("Unsplash returned no photos")

    scored = []
    for p in photos:
        try:
            thumb = Image.open(io.BytesIO(_http_get(p["urls"]["thumb"], timeout=timeout)))
            scored.append((colorfulness(thumb), p))
        except Exception as e:  # one bad thumbnail should not sink the run
            log.debug("thumbnail for %s failed: %s", p.get("id"), e)
    if not scored:
        raise PhotoUnavailable("could not download any thumbnails")
    scored.sort(key=lambda t: t[0], reverse=True)
    score, photo = scored[0]
    log.info("Picked Unsplash photo %s (colorfulness %.0f, best of %d)", photo.get("id"), score, len(scored))

    # Let Unsplash's CDN crop to the exact box; crop=entropy keeps the busiest region.
    w, h = box_px
    img_url = _with_params(photo["urls"]["raw"], w=w, h=h, fit="crop", crop="entropy", fm="jpg", q=85)
    try:
        img = Image.open(io.BytesIO(_http_get(img_url, timeout=max(timeout, 60)))).convert("RGB")
    except Exception as e:
        raise PhotoUnavailable(f"photo download failed: {e}") from e
    img = ImageOps.fit(img, box_px, Image.Resampling.LANCZOS)  # exact size, whatever the CDN sent

    # Unsplash API guideline: report each download (tracking only).
    dl = (photo.get("links") or {}).get("download_location")
    if dl:
        try:
            _http_get(dl, auth, timeout)
        except Exception as e:
            log.debug("download tracking call failed: %s", e)
    photo["_colorfulness"] = round(score, 1)
    return img, photo


def _wrap(draw, text: str, font, width: int) -> list[str]:
    lines, cur = [], ""
    for word in text.split():
        trial = f"{cur} {word}".strip()
        if draw.textlength(trial, font=font) <= width or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


def _palette(img, n: int = 6) -> list[tuple[int, int, int]]:
    from PIL import Image
    small = img.copy()
    small.thumbnail((150, 150))
    q = small.quantize(colors=n + 2, method=Image.Quantize.MEDIANCUT)
    pal = q.getpalette() or []
    counts = sorted(q.getcolors() or [], reverse=True)
    return [tuple(pal[i * 3:i * 3 + 3]) for _c, i in counts[:n]]


def _photo_details(photo: dict[str, Any]) -> list[tuple[str, str]]:
    """(label, value) rows for the details column, skipping empty fields."""
    rows: list[tuple[str, str]] = []
    loc = photo.get("location") or {}
    place = loc.get("name") or ", ".join(x for x in (loc.get("city"), loc.get("country")) if x)
    ex = photo.get("exif") or {}
    camera = " ".join(x for x in (ex.get("make"), ex.get("model")) if x)
    if camera and ex.get("make") and ex.get("model", "").lower().startswith(ex["make"].lower()):
        camera = ex["model"]
    settings = "  ".join(x for x in (
        f"f/{ex['aperture']}" if ex.get("aperture") else "",
        f"{ex['exposure_time']}s" if ex.get("exposure_time") else "",
        f"{ex['focal_length']}mm" if ex.get("focal_length") else "",
        f"ISO {ex['iso']}" if ex.get("iso") else "") if x)
    taken = (photo.get("created_at") or "")[:10]
    size = f"{photo['width']} x {photo['height']} px" if photo.get("width") and photo.get("height") else ""
    for label, value in (("Location", place), ("Camera", camera), ("Settings", settings),
                         ("Published", taken), ("Original size", size),
                         ("Likes", f"{photo['likes']:,}" if isinstance(photo.get("likes"), int) else ""),
                         ("Colorfulness", str(photo.get("_colorfulness", "")))):
        if value:
            rows.append((label, value))
    return rows


def photo_section_boxes(page_px: tuple[int, int], top_y: int, dpi: int):
    """Split the space under the test pattern: photo on the left (~58%),
    details on the right. Returns (photo_box, details_box) as (l, t, r, b)."""
    W, H = page_px
    margin = int(0.5 * dpi)
    top = top_y + int(0.3 * dpi)
    bottom = H - margin
    split = margin + int((W - 2 * margin) * 0.58)
    gap = int(0.25 * dpi)
    return (margin, top, split, bottom), (split + gap, top, W - margin, bottom)


def draw_photo_section(page, dpi: int, photo_box, details_box, photo_img, photo: dict[str, Any]) -> None:
    """Paste the photo on the left and write its details on the right."""
    from PIL import ImageDraw

    d = ImageDraw.Draw(page)
    pw, ph = photo_box[2] - photo_box[0], photo_box[3] - photo_box[1]
    page.paste(photo_img.resize((pw, ph)), (photo_box[0], photo_box[1]))

    col_x, y, col_w, bottom = details_box[0], details_box[1], details_box[2] - details_box[0], details_box[3]
    f_title, f_head = _font(int(dpi * 0.13)), _font(int(dpi * 0.1))
    f_body, f_small = _font(int(dpi * 0.08)), _font(int(dpi * 0.065))
    gray = (90, 90, 90)

    def text_block(text: str, font, fill="black", spacing: float = 1.3, max_lines: int = 99) -> None:
        nonlocal y
        lines = _wrap(d, text, font, col_w)
        if len(lines) > max_lines:
            lines = lines[:max_lines]
            lines[-1] = lines[-1].rstrip(".,;: ") + "..."
        for line in lines:
            if y + font.size > bottom:
                return
            d.text((col_x, y), line, font=font, fill=fill)
            y += int(font.size * spacing)

    # Title and credit (credit is required by the Unsplash API guidelines)
    title = (photo.get("description") or photo.get("alt_description") or "Untitled").strip()
    text_block(title[:1].upper() + title[1:], f_title, spacing=1.25, max_lines=4)
    y += int(0.05 * dpi)
    user = photo.get("user") or {}
    text_block(f"Photo by {user.get('name') or 'unknown'} on Unsplash", f_head)
    y += int(0.1 * dpi)

    for label, value in _photo_details(photo):
        text_block(label.upper(), f_small, gray, spacing=1.15)
        text_block(value, f_body, max_lines=2)
        y += int(0.04 * dpi)
    link = (photo.get("links") or {}).get("html", "")
    if link:
        text_block(link.replace("https://", ""), f_small, gray)
    y += int(0.1 * dpi)

    # Palette from the actual pixels (Unsplash's dominant color first), one
    # labeled row per color, as many as fit in the remaining space.
    swatches = _palette(photo_img, 8)
    if isinstance(photo.get("color"), str) and re.fullmatch(r"#[0-9a-fA-F]{6}", photo["color"]):
        hexc = photo["color"]
        swatches = [tuple(int(hexc[i:i + 2], 16) for i in (1, 3, 5))] + swatches
    row_h = int(0.2 * dpi)
    avail = bottom - y - int(f_small.size * 1.2) - int(0.04 * dpi)
    rows = max(0, min(len(swatches), avail // row_h))
    if rows:
        text_block("PALETTE", f_small, gray, spacing=1.15)
        y += int(0.04 * dpi)
        sw_w = int(col_w * 0.6)
        for i, rgb in enumerate(swatches[:rows]):
            d.rectangle([col_x, y, col_x + sw_w, y + row_h - int(0.04 * dpi)], fill=rgb)
            label = "#%02X%02X%02X" % rgb + ("  dominant" if i == 0 and photo.get("color") else "")
            d.text((col_x + sw_w + int(0.07 * dpi), y + (row_h - f_small.size) // 2 - int(0.02 * dpi)),
                   label, font=f_small, fill=gray)
            y += row_h


# ---------------------------------------------------------------------------
# PWG Raster (PWG 5102.4) encoder - the format every IPP Everywhere printer
# must accept. Pure Python, no CUPS libraries.
# ---------------------------------------------------------------------------

def _packbits_line(line: bytes, bpp: int) -> bytes:
    """Encode one raster line with PWG's pixel-oriented PackBits."""
    n = len(line) // bpp
    px = [line[i * bpp:(i + 1) * bpp] for i in range(n)]
    out = bytearray()
    i = 0
    while i < n:
        j = i + 1
        while j < n and j - i < 128 and px[j] == px[i]:
            j += 1
        if j - i >= 2:
            out.append(j - i - 1)          # 0..127 => repeat count-1
            out += px[i]
            i = j
            continue
        start = i
        k = i + 1
        while k < n and k - start < 128 and not (k + 1 < n and px[k] == px[k + 1]):
            k += 1
        count = k - start
        if count == 1:
            out.append(0)
            out += px[start]
        else:
            out.append(257 - count)         # 129..255 => literal run
            for p in px[start:k]:
                out += p
        i = k
    return bytes(out)


def encode_pwg_raster(img, dpi: int, media_name: str, color: bool = True) -> bytes:
    """Encode a Pillow image as a single-page 8-bit PWG raster.

    color=True  -> srgb_8 (3 bytes/pixel, ColorSpace 19)
    color=False -> sgray_8 (1 byte/pixel, ColorSpace 18), for printers whose
                   pwg-raster-document-type-supported lacks srgb_8.
    """
    img = img.convert("RGB" if color else "L")
    w, h = img.size
    bpp = 3 if color else 1
    hdr = bytearray(1796)
    hdr[0:9] = b"PwgRaster"                                   # MediaClass
    hdr[128:128 + 10] = b"stationery"                          # MediaType
    struct.pack_into(">II", hdr, 276, dpi, dpi)                # HWResolution
    struct.pack_into(">II", hdr, 352, int(round(w * 72 / dpi)), int(round(h * 72 / dpi)))  # PageSize (pt)
    struct.pack_into(">I", hdr, 372, w)                        # Width
    struct.pack_into(">I", hdr, 376, h)                        # Height
    struct.pack_into(">I", hdr, 384, 8)                        # BitsPerColor
    struct.pack_into(">I", hdr, 388, 8 * bpp)                  # BitsPerPixel
    struct.pack_into(">I", hdr, 392, w * bpp)                  # BytesPerLine
    struct.pack_into(">I", hdr, 396, 0)                        # ColorOrder chunky
    struct.pack_into(">I", hdr, 400, 19 if color else 18)      # ColorSpace sRGB / sGray
    struct.pack_into(">I", hdr, 420, bpp)                      # NumColors
    struct.pack_into(">I", hdr, 452, 1)                        # TotalPageCount
    struct.pack_into(">i", hdr, 456, 1)                        # CrossFeedTransform
    struct.pack_into(">i", hdr, 460, 1)                        # FeedTransform
    struct.pack_into(">IIII", hdr, 464, 0, 0, w, h)            # ImageBox L,T,R,B
    struct.pack_into(">I", hdr, 480, 0x00FFFFFF)               # AlternatePrimary
    name = media_name.encode()[:63]
    hdr[1732:1732 + len(name)] = name                          # PageSizeName

    raw = img.tobytes()
    stride = w * bpp
    out = bytearray(b"RaS2")
    out += hdr
    y = 0
    cache: dict[bytes, bytes] = {}
    while y < h:
        line = raw[y * stride:(y + 1) * stride]
        rep = 1
        while y + rep < h and rep < 256 and raw[(y + rep) * stride:(y + rep + 1) * stride] == line:
            rep += 1
        enc = cache.get(line)
        if enc is None:
            enc = _packbits_line(line, bpp)
            if len(cache) < 64:
                cache[line] = enc
        out.append(rep - 1)
        out += enc
        y += rep
    return bytes(out)


# Formats we can produce, in order of preference. JPEG and PWG raster are
# required by IPP Everywhere; JPEG is also required by AirPrint. PDF is common
# on office printers.
FORMAT_PREFERENCE = ["image/jpeg", "application/pdf", "image/pwg-raster"]


def choose_format(supported: list[str], forced: str | None) -> str:
    if forced:
        return forced
    for f in FORMAT_PREFERENCE:
        if f in supported:
            return f
    raise IppError(0x040A, "printer supports none of: " + ", ".join(FORMAT_PREFERENCE)
                   + f" (it reports: {', '.join(supported) or 'nothing'})")


def choose_pwg_resolution(attrs: dict[str, Any]) -> int:
    res = [r for r in as_list(attrs.get("pwg-raster-document-resolution-supported")) if isinstance(r, tuple)]
    dpis = sorted({r[0] for r in res if r[0] == r[1] and r[2] == "dpi"})
    for d in dpis:
        if d >= 300:
            return d
    return dpis[-1] if dpis else 300


def pwg_supports_color(attrs: dict[str, Any]) -> bool:
    types = as_list(attrs.get("pwg-raster-document-type-supported"))
    return not types or "srgb_8" in types


def build_document(fmt: str, img, dpi: int, media_name: str, pwg_color: bool = True) -> bytes:
    buf = io.BytesIO()
    if fmt == "image/jpeg":
        img.save(buf, "JPEG", quality=90, dpi=(dpi, dpi))
    elif fmt == "application/pdf":
        img.save(buf, "PDF", resolution=dpi)
    elif fmt == "image/pwg-raster":
        return encode_pwg_raster(img, dpi, media_name, pwg_color)
    else:
        raise ValueError(f"cannot generate {fmt}")
    return buf.getvalue()


# =============================================================================
# Notifications
# =============================================================================

SEVERITY_COLOR = {"critical": 0xE74C3C, "warning": 0xF1C40F, "info": 0x2ECC71}


def send_webhook(url: str, fmt: str, event: str, severity: str, message: str,
                 printer_host: str, status: PrinterStatus | None, extra: dict[str, Any],
                 timeout: float = 15) -> bool:
    payload: dict[str, Any] = {
        "event": event,
        "severity": severity,
        "message": message,
        "printer": {"host": printer_host, **(status.to_dict() if status else {})},
        "timestamp": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "source": f"nozzler/{__version__}",
        **extra,
    }
    title = f"Printer {printer_host}: {event.replace('_', ' ')}"
    headers = {"User-Agent": f"nozzler/{__version__}"}

    if fmt == "discord":
        fields = []
        if status:
            fields.append({"name": "Model", "value": status.make_model[:1024], "inline": True})
            fields.append({"name": "State", "value": status.state, "inline": True})
            if status.reasons:
                fields.append({"name": "Reasons", "value": ", ".join(status.reasons)[:1024]})
            ink = ", ".join(f"{m['name']}: {m['level']}%" for m in status.markers if m["level"] is not None)
            if ink:
                fields.append({"name": "Ink", "value": ink[:1024]})
        body = json.dumps({"username": "Nozzler", "embeds": [{
            "title": title[:256], "description": message[:4000],
            "color": SEVERITY_COLOR.get(severity, 0x95A5A6), "fields": fields,
            "timestamp": payload["timestamp"]}]}).encode()
        headers["Content-Type"] = "application/json"
    elif fmt == "ntfy":
        body = message.encode()
        headers.update({"Title": title, "Tags": "printer",
                        "Priority": {"critical": "high", "warning": "default"}.get(severity, "low")})
    else:  # generic JSON
        body = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"

    for attempt in (1, 2):
        try:
            req = urllib.request.Request(url, data=body, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                log.info("Webhook sent (%s, HTTP %s)", event, resp.status)
                return True
        except (urllib.error.URLError, OSError) as e:
            log.warning("Webhook attempt %d failed: %s", attempt, e)
            time.sleep(2)
    log.error("Webhook could not be delivered: %s", event)
    return False


# =============================================================================
# Main flow
# =============================================================================

class Runner:
    def __init__(self, args: argparse.Namespace):
        self.a = args

    def notify(self, event: str, severity: str, message: str,
               status: PrinterStatus | None = None, **extra: Any) -> None:
        log_fn = log.error if severity == "critical" else log.warning if severity == "warning" else log.info
        log_fn("%s: %s", event, message)
        if not self.a.webhook_url:
            return
        if self.a.dry_run:
            log.info("[dry-run] would send webhook: %s", event)
            return
        send_webhook(self.a.webhook_url, self.a.webhook_format, event, severity, message,
                     self.a.printer, status, extra)

    def attention_needed(self, st: PrinterStatus, when: str) -> int | None:
        """Notify and return an exit code if the printer can't print right now."""
        if st.paper_out:
            self.notify("paper_out", "critical",
                        f"Printer is out of paper ({when}). Load paper so maintenance prints can run.",
                        st, reasons=st.paper_out)
            return EXIT_ATTENTION
        if st.errors:
            self.notify("printer_error", "critical",
                        f"Printer reports a problem ({when}): {', '.join(st.errors)}"
                        + (f" - {st.message}" if st.message else ""), st, reasons=st.errors)
            return EXIT_ATTENTION
        if not st.accepting:
            self.notify("printer_error", "critical", f"Printer is not accepting jobs ({when}).", st)
            return EXIT_ATTENTION
        return None

    def run(self) -> int:
        a = self.a
        try:
            client, attrs = connect(a.printer, a.port, a.path, a.tls, a.timeout)
        except PrinterUnreachable as e:
            if e.http_status:
                why = (f"The printer answered but refused the request: {e}. "
                       "Check the IPP path (PRINTER_PATH) and encryption (PRINTER_TLS) settings.")
            else:
                why = f"Could not reach the printer: {e}. It may be off, asleep, or off the network."
            if a.notify_unreachable:
                self.notify("printer_unreachable", "critical", why)
            else:
                log.error("Printer unreachable: %s", e)
            return EXIT_UNREACHABLE

        st = parse_status(attrs)
        ink = ", ".join(f"{m['name']}={m['level']}%" for m in st.markers if m["level"] is not None)
        log.info("Connected to %s (%s): state=%s reasons=%s%s", client.uri, st.make_model, st.state,
                 ",".join(st.reasons) or "none", f" ink: {ink}" if ink else "")

        if st.warnings and a.notify_warnings:
            self.notify("printer_warning", "warning",
                        f"Printer warning: {', '.join(st.warnings)}", st, reasons=st.warnings)

        rc = self.attention_needed(st, "before printing")
        if rc is not None:
            return rc

        if a.status_only:
            log.info("Status OK (status-only mode, nothing printed).")
            return EXIT_OK

        # ---- build the document ------------------------------------------
        supported = [str(f) for f in as_list(attrs.get("document-format-supported"))]
        fmt = choose_format(supported, a.format)
        media = a.media or (attrs.get("media-default") if isinstance(attrs.get("media-default"), str) else None) \
            or MEDIA_NAMES["letter"]
        page_in = media_size_inches(media) or PAGE_SIZES_IN["letter"]
        dpi = choose_pwg_resolution(attrs) if fmt == "image/pwg-raster" else 300
        now = dt.datetime.now().astimezone()
        title_lines = ["Print head maintenance page",
                       f"{now:%Y-%m-%d %H:%M %Z}  |  {st.make_model}  |  {a.printer}"]
        img, pattern_bottom = render_pattern(page_in, dpi, "compact" if a.pattern == "photo" else a.pattern,
                                             a.bar_height, title_lines)
        if a.pattern == "photo":
            photo_box, details_box = photo_section_boxes(img.size, pattern_bottom, dpi)
            try:
                photo_img, photo = fetch_unsplash_photo(
                    a.unsplash_key, a.unsplash_query, a.unsplash_candidates,
                    (photo_box[2] - photo_box[0], photo_box[3] - photo_box[1]),
                    a.unsplash_api, timeout=max(a.timeout, 30))
                draw_photo_section(img, dpi, photo_box, details_box, photo_img, photo)
            except PhotoUnavailable as e:
                # The maintenance print matters more than the picture.
                log.warning("No photo (%s); printing the test pattern alone.", e)
        pwg_color = pwg_supports_color(attrs)
        if fmt == "image/pwg-raster" and not pwg_color:
            log.warning("Printer's PWG raster mode is grayscale only; color nozzles will not be exercised. "
                        "Try --format image/jpeg if the printer supports it.")
        doc = build_document(fmt, img, dpi, media, pwg_color)
        log.info("Test page: %s, %s, %d dpi, %.1f KB", fmt, media, dpi, len(doc) / 1024)
        if a.save_pattern:
            with open(a.save_pattern, "wb") as fh:
                fh.write(doc)
            log.info("Saved document to %s", a.save_pattern)

        if a.dry_run:
            log.info("[dry-run] not sending the job.")
            return EXIT_OK

        # ---- submit ----------------------------------------------------------
        job_attrs: list[tuple[int, str, Any]] = [(TAG_KEYWORD, "media", media)]
        if "print-color-mode-supported" in attrs:
            modes = as_list(attrs.get("print-color-mode-supported"))
            if "color" in modes:
                job_attrs.append((TAG_KEYWORD, "print-color-mode", "color"))
        if "print-scaling-supported" in attrs and fmt != "image/pwg-raster":
            if "fit" in as_list(attrs.get("print-scaling-supported")):
                job_attrs.append((TAG_KEYWORD, "print-scaling", "fit"))
        if a.quality and "print-quality-supported" in attrs:
            q = {"draft": 3, "normal": 4, "high": 5}[a.quality]
            if q in as_list(attrs.get("print-quality-supported")):
                job_attrs.append((TAG_ENUM, "print-quality", q))

        try:
            job_id = client.print_job(doc, fmt, f"Print head maintenance {now:%Y-%m-%d}", job_attrs)
        except IppError as e:
            self.notify("print_failed", "critical", f"Printer rejected the job: {e}", st)
            return EXIT_JOB_FAILED
        except PrinterUnreachable as e:
            self.notify("print_failed", "critical", f"Lost connection while sending the job: {e}", st)
            return EXIT_JOB_FAILED
        log.info("Submitted job %d", job_id)

        return self.monitor(client, job_id)

    def monitor(self, client: IppClient, job_id: int) -> int:
        """Watch the job. Many printers only notice they are out of paper
        when they try to feed a sheet, so this is where paper-out is usually
        detected."""
        a = self.a
        deadline = time.monotonic() + a.job_timeout
        last_state = None
        st: PrinterStatus | None = None
        while True:
            time.sleep(a.poll_interval)
            try:
                job = client.get_job_attributes(job_id)
            except IppError as e:
                if e.status == 0x0406:  # job already purged from history = done
                    log.info("Job %d no longer listed by printer; assuming it finished.", job_id)
                    job = {"job-state": 9}
                else:
                    log.warning("Get-Job-Attributes failed: %s", e)
                    job = {}
            except PrinterUnreachable as e:
                log.warning("Status poll failed: %s", e)
                job = {}

            try:
                st = parse_status(client.get_printer_attributes())
            except (IppError, PrinterUnreachable) as e:
                log.debug("printer status poll failed: %s", e)

            state = JOB_STATES.get(job.get("job-state"), None)
            jreasons = [r for r in as_list(job.get("job-state-reasons")) if r and r != "none"]
            if state and state != last_state:
                log.info("Job %d: %s%s", job_id, state, f" ({', '.join(jreasons)})" if jreasons else "")
                last_state = state

            if state == "completed":
                if a.notify_success:
                    self.notify("print_success", "info", f"Maintenance page printed (job {job_id}).",
                                st, job_id=job_id)
                else:
                    log.info("Maintenance page printed (job %d).", job_id)
                return EXIT_OK
            if state in ("canceled", "aborted"):
                self.notify("print_failed", "critical",
                            f"Job {job_id} was {state}" + (f": {', '.join(jreasons)}" if jreasons else "."),
                            st, job_id=job_id, job_state_reasons=jreasons)
                return EXIT_JOB_FAILED

            # Problem detected while the job is in progress?
            job_paper = [r for r in jreasons if base_reason(r)[0] in PAPER_OUT_REASONS]
            if st and (st.paper_out or st.errors) or job_paper:
                if st is None:
                    st = PrinterStatus("stopped", job_paper, "", "unknown", True)
                elif job_paper and not st.paper_out:
                    st.reasons = st.reasons + job_paper
                rc = self.attention_needed(st, f"while printing job {job_id}")
                if rc is not None:
                    self._cancel(client, job_id)
                    return rc

            if time.monotonic() > deadline:
                self.notify("print_failed", "critical",
                            f"Job {job_id} did not finish within {a.job_timeout}s "
                            f"(last state: {last_state or 'unknown'}).", st, job_id=job_id)
                self._cancel(client, job_id)
                return EXIT_JOB_FAILED

    def _cancel(self, client: IppClient, job_id: int) -> None:
        if self.a.keep_job:
            log.info("Leaving job %d queued (--keep-job); it will print once the problem is fixed.", job_id)
            return
        try:
            client.cancel_job(job_id)
            log.info("Canceled job %d so it does not print unexpectedly later.", job_id)
        except (IppError, PrinterUnreachable) as e:
            log.warning("Could not cancel job %d: %s", job_id, e)


def env(name: str, default: Any = None) -> Any:
    return os.environ.get(name, default)


def env_bool(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    return default if v is None else v.strip().lower() in ("1", "true", "yes", "on")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Print a color test page to keep an inkjet print head from drying out, "
                    "and alert via webhook when the printer needs attention. "
                    "Every option can also be set with the environment variable shown.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    p.add_argument("printer", nargs="?", default=env("PRINTER_IP"),
                   help="printer IP address or hostname [PRINTER_IP]")
    p.add_argument("--port", type=int, default=int(env("PRINTER_PORT", 631)), help="IPP port [PRINTER_PORT]")
    p.add_argument("--path", default=env("PRINTER_PATH"),
                   help="IPP resource path, e.g. /ipp/print or /printers/Epson (auto-detected if unset) [PRINTER_PATH]")
    p.add_argument("--tls", action="store_true", default=env_bool("PRINTER_TLS", False),
                   help="use ipps:// (TLS; certificate is not verified) [PRINTER_TLS]")
    p.add_argument("--timeout", type=float, default=float(env("PRINTER_TIMEOUT", 10)),
                   help="network timeout in seconds [PRINTER_TIMEOUT]")

    g = p.add_argument_group("test page")
    g.add_argument("--pattern", choices=["compact", "full", "photo"], default=env("PATTERN", "compact"),
                   help="compact = C/M/Y/K bars + nozzle grid; full adds R/G/B bars and a gray ramp; "
                        "photo = compact pattern plus a colorful Unsplash photo and its details below it [PATTERN]")
    g.add_argument("--bar-height", type=float, default=float(env("BAR_HEIGHT", 0.4)),
                   help="height of each solid color bar in inches [BAR_HEIGHT]")
    g.add_argument("--media", default=env("MEDIA"),
                   help="PWG media name, e.g. na_letter_8.5x11in or iso_a4_210x297mm "
                        "(default: printer's media-default) [MEDIA]")
    g.add_argument("--format", choices=FORMAT_PREFERENCE, default=env("DOC_FORMAT"),
                   help="force a document format (default: best one the printer supports) [DOC_FORMAT]")
    g.add_argument("--quality", choices=["draft", "normal", "high"], default=env("PRINT_QUALITY"),
                   help="print quality (default: printer default) [PRINT_QUALITY]")
    g.add_argument("--save-pattern", metavar="FILE", default=env("SAVE_PATTERN"),
                   help="also write the generated document to FILE [SAVE_PATTERN]")

    g = p.add_argument_group("photo page (--pattern photo)")
    g.add_argument("--unsplash-key", default=env("UNSPLASH_ACCESS_KEY"),
                   help="Unsplash API access key (free at unsplash.com/developers) [UNSPLASH_ACCESS_KEY]")
    g.add_argument("--unsplash-query", default=env("UNSPLASH_QUERY", "colorful"),
                   help="search term for random photos; empty for any photo [UNSPLASH_QUERY]")
    g.add_argument("--unsplash-candidates", type=int, default=int(env("UNSPLASH_CANDIDATES", 10)),
                   help="random photos to consider (1-30); the most colorful wins [UNSPLASH_CANDIDATES]")
    g.add_argument("--unsplash-api", default=env("UNSPLASH_API_URL", "https://api.unsplash.com"),
                   help=argparse.SUPPRESS)  # for testing against a mock

    g = p.add_argument_group("behavior")
    g.add_argument("--status-only", action="store_true", default=env_bool("STATUS_ONLY", False),
                   help="check status and alert, but do not print [STATUS_ONLY]")
    g.add_argument("--dry-run", action="store_true", default=env_bool("DRY_RUN", False),
                   help="check status and build the page, but send no job and no webhook [DRY_RUN]")
    g.add_argument("--job-timeout", type=int, default=int(env("JOB_TIMEOUT", 300)),
                   help="seconds to wait for the job to finish [JOB_TIMEOUT]")
    g.add_argument("--poll-interval", type=float, default=float(env("POLL_INTERVAL", 5)),
                   help="seconds between job status checks [POLL_INTERVAL]")
    g.add_argument("--keep-job", action="store_true", default=env_bool("KEEP_JOB", False),
                   help="on paper-out/error, leave the job queued instead of canceling it [KEEP_JOB]")

    g = p.add_argument_group("notifications")
    g.add_argument("--webhook-url", default=env("WEBHOOK_URL"), help="webhook URL [WEBHOOK_URL]")
    g.add_argument("--webhook-format", choices=["generic", "discord", "ntfy"],
                   default=env("WEBHOOK_FORMAT", "generic"), help="payload format [WEBHOOK_FORMAT]")
    g.add_argument("--notify-success", action=argparse.BooleanOptionalAction,
                   default=env_bool("NOTIFY_SUCCESS", False), help="notify after a successful print [NOTIFY_SUCCESS]")
    g.add_argument("--notify-warnings", action=argparse.BooleanOptionalAction,
                   default=env_bool("NOTIFY_WARNINGS", False),
                   help="notify on warnings such as low ink [NOTIFY_WARNINGS]")
    g.add_argument("--notify-unreachable", action=argparse.BooleanOptionalAction,
                   default=env_bool("NOTIFY_UNREACHABLE", True),
                   help="notify when the printer cannot be reached [NOTIFY_UNREACHABLE]")

    p.add_argument("-v", "--verbose", action="store_true", default=env_bool("VERBOSE", False))
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = p.parse_args(argv)
    if not args.printer:
        p.error("a printer IP address is required (argument or PRINTER_IP)")
    if args.pattern == "photo" and not args.unsplash_key:
        p.error("--pattern photo needs an Unsplash access key (--unsplash-key or UNSPLASH_ACCESS_KEY)")
    if args.path and not args.path.startswith("/"):
        args.path = "/" + args.path
    return args


def main(argv: list[str] | None = None) -> int:
    try:
        args = parse_args(argv)
    except SystemExit as e:
        # argparse exits with 2 on bad arguments, which would collide with
        # EXIT_ATTENTION. --help and --version exit with 0.
        return EXIT_OK if e.code in (0, None) else EXIT_USAGE
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
    try:
        return Runner(args).run()
    except IppError as e:
        log.error("%s", e)
        return EXIT_JOB_FAILED
    except KeyboardInterrupt:
        return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
