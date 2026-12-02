#!/usr/bin/env python3
"""Scenario tests: a mock IPP printer + a webhook receiver.

Run:  python3 tests/test_scenarios.py
No real printer needed. Each scenario starts a fresh mock printer that
misbehaves in a specific way, runs nozzler against it, and checks the
exit code and the webhook events it sent.
"""
from __future__ import annotations

import json
import os
import socket
import ssl
import subprocess
import tempfile
import struct
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import nozzler as pk  # noqa: E402


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


_tls_ctx = None


def tls_context() -> ssl.SSLContext:
    """Self-signed cert, like a printer's."""
    global _tls_ctx
    if _tls_ctx is None:
        d = tempfile.mkdtemp()
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-subj", "/CN=EPSON-test", "-keyout", f"{d}/k.pem", "-out", f"{d}/c.pem"],
                       check=True, capture_output=True)
        _tls_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        _tls_ctx.load_cert_chain(f"{d}/c.pem", f"{d}/k.pem")
    return _tls_ctx


class MockPrinter:
    """Tiny IPP printer. `scenario` controls its behavior."""

    def __init__(self, scenario: str):
        self.scenario = scenario
        self.jobs: dict[int, dict] = {}
        self.polls = 0
        self.canceled: list[int] = []
        self.received_formats: list[str] = []
        self.port = free_port()
        mock = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                if mock.scenario == "tls_only" and not isinstance(self.connection, ssl.SSLSocket):
                    # Like newer Epson firmware: plain IPP refused with 426.
                    self.rfile.read(int(self.headers["Content-Length"]))
                    self.send_response(426, "Upgrade Required")
                    self.send_header("Upgrade", "TLS/1.2,HTTP/1.1")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if self.path != "/ipp/print":
                    self.send_response(404)
                    self.end_headers()
                    return
                body = self.rfile.read(int(self.headers["Content-Length"]))
                op = struct.unpack(">H", body[2:4])[0]
                req_id = struct.unpack(">I", body[4:8])[0]
                _, groups = pk.parse_response(body)  # same wire format as a response
                resp = mock.handle(op, groups)
                out = struct.pack(">BBHI", 2, 0, resp.pop("_status", 0), req_id)
                out += bytes([pk.TAG_OPERATION])
                out += pk._enc_attr(pk.TAG_CHARSET, "attributes-charset", "utf-8")
                out += pk._enc_attr(pk.TAG_LANGUAGE, "attributes-natural-language", "en")
                for gtag, attrs in resp.items():
                    out += bytes([gtag])
                    for tag, name, val in attrs:
                        out += pk._enc_attr(tag, name, val)
                out += bytes([pk.TAG_END])
                self.send_response(200)
                self.send_header("Content-Type", "application/ipp")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

        server_cls = ThreadingHTTPServer
        if scenario == "tls_only":
            ctx = tls_context()

            class PlainOrTls(ThreadingHTTPServer):
                """One port, two protocols: TLS if the client starts a handshake."""

                def get_request(self):
                    sock, addr = self.socket.accept()
                    if sock.recv(1, socket.MSG_PEEK) == b"\x16":
                        sock = ctx.wrap_socket(sock, server_side=True)
                    return sock, addr

            server_cls = PlainOrTls
        self.server = server_cls(("127.0.0.1", self.port), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self):
        self.server.shutdown()

    def printer_attrs(self):
        s = self.scenario
        reasons = ["none"]
        state = 3
        if s == "paper_out_before":
            reasons, state = ["media-empty-error", "media-needed-error"], 5
        elif s == "jam_before":
            reasons, state = ["media-jam-error"], 5
        elif s == "low_ink":
            reasons = ["marker-supply-low-warning"]
        elif s == "paper_out_during" and self.jobs:
            reasons, state = ["media-needed-error"], 5
        return {pk.TAG_PRINTER: [
            (pk.TAG_ENUM, "printer-state", state),
            (pk.TAG_KEYWORD, "printer-state-reasons", reasons),
            (pk.TAG_TEXT, "printer-make-and-model", "Mock Epson ET-2760"),
            (pk.TAG_BOOLEAN, "printer-is-accepting-jobs", True),
            (pk.TAG_MIME, "document-format-supported",
             ["application/octet-stream", "image/pwg-raster", "image/jpeg"]),
            (pk.TAG_KEYWORD, "media-default", "na_letter_8.5x11in"),
            (pk.TAG_KEYWORD, "print-color-mode-supported", ["monochrome", "color"]),
            (pk.TAG_KEYWORD, "pwg-raster-document-type-supported", ["sgray_8", "srgb_8"]),
            (pk.TAG_RESOLUTION, "pwg-raster-document-resolution-supported", [(300, 300), (600, 600)]),
            (pk.TAG_NAME, "marker-names", ["Black ink", "Cyan ink", "Magenta ink", "Yellow ink"]),
            (pk.TAG_NAME, "marker-colors", ["#000000", "#00FFFF", "#FF00FF", "#FFFF00"]),
            (pk.TAG_INTEGER, "marker-levels", [80, 12 if s == "low_ink" else 60, 55, -2]),
            # a collection, to exercise the decoder
            (pk.TAG_BEGIN_COLLECTION, "media-col-default", b""),
        ] + [(pk.TAG_MEMBERNAME, "", "media-type"), (pk.TAG_KEYWORD, "", "stationery"),
             (pk.TAG_END_COLLECTION, "", b"")]}

    def handle(self, op, groups):
        if op == pk.OP_GET_PRINTER_ATTRIBUTES:
            return self.printer_attrs()
        if op == pk.OP_PRINT_JOB:
            if self.scenario == "reject":
                return {"_status": 0x040A}
            self.received_formats.append(groups["operation"]["document-format"])
            jid = len(self.jobs) + 1
            self.jobs[jid] = {"state": 3}
            return {pk.TAG_JOB: [(pk.TAG_INTEGER, "job-id", jid), (pk.TAG_ENUM, "job-state", 3)]}
        if op == pk.OP_GET_JOB_ATTRIBUTES:
            jid = groups["operation"]["job-id"]
            self.polls += 1
            s = self.scenario
            if s == "purged":
                return {"_status": 0x0406}
            if s == "paper_out_during":
                st, rs = 6, ["printer-stopped"]
            elif s == "aborted":
                st, rs = (5, ["job-printing"]) if self.polls < 2 else (8, ["aborted-by-system"])
            elif s == "stuck":
                st, rs = 5, ["job-printing"]
            else:
                st, rs = (5, ["job-printing"]) if self.polls < 2 else (9, ["job-completed-successfully"])
            return {pk.TAG_JOB: [(pk.TAG_ENUM, "job-state", st), (pk.TAG_KEYWORD, "job-state-reasons", rs)]}
        if op == pk.OP_CANCEL_JOB:
            self.canceled.append(groups["operation"]["job-id"])
            return {}
        return {"_status": 0x0501}


class WebhookSink:
    def __init__(self):
        self.events: list[dict] = []
        self.port = free_port()
        sink = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                try:
                    sink.events.append(json.loads(body))
                except ValueError:
                    sink.events.append({"_raw": body.decode(), "_headers": dict(self.headers)})
                self.send_response(204)
                self.end_headers()

        self.server = ThreadingHTTPServer(("127.0.0.1", self.port), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}/hook"


def run(scenario, extra_args=(), webhook_format="generic"):
    printer = MockPrinter(scenario)
    sink = WebhookSink()
    port = printer.port if scenario != "unreachable" else free_port()  # nothing listening
    rc = pk.main(["127.0.0.1", "--port", str(port), "--poll-interval", "0.1", "--job-timeout", "3",
                  "--webhook-url", sink.url, "--webhook-format", webhook_format, *extra_args])
    printer.stop()
    sink.server.shutdown()
    return rc, sink.events, printer


def events_of(evts):
    return [e.get("event", e.get("embeds", [{}])[0].get("title", e.get("_raw"))) for e in evts]


CASES = [
    # name, scenario, args, expected rc, expected events
    ("happy path, quiet", "ok", [], 0, []),
    ("happy path, notify success", "ok", ["--notify-success"], 0, ["print_success"]),
    ("paper out before printing", "paper_out_before", [], 2, ["paper_out"]),
    ("paper out discovered mid-job", "paper_out_during", [], 2, ["paper_out"]),
    ("paper jam", "jam_before", [], 2, ["printer_error"]),
    ("printer unreachable", "unreachable", [], 3, ["printer_unreachable"]),
    ("unreachable, alert disabled", "unreachable", ["--no-notify-unreachable"], 3, []),
    ("job aborted", "aborted", [], 4, ["print_failed"]),
    ("job never finishes", "stuck", [], 4, ["print_failed"]),
    ("format rejected", "reject", [], 4, ["print_failed"]),
    ("job purged from history", "purged", [], 0, []),
    ("TLS-only printer (HTTP 426), auto-switch", "tls_only", [], 0, []),
    ("TLS-only printer, --tls set up front", "tls_only", ["--tls"], 0, []),
    ("low ink, warnings on", "low_ink", ["--notify-warnings"], 0, ["printer_warning"]),
    ("low ink, warnings off", "low_ink", [], 0, []),
    ("status only", "ok", ["--status-only"], 0, []),
    ("status only, paper out", "paper_out_before", ["--status-only"], 2, ["paper_out"]),
]


def main():
    import logging
    logging.disable(logging.CRITICAL)
    failures = 0
    for name, scenario, args, want_rc, want_events in CASES:
        rc, evts, printer = run(scenario, args)
        got = events_of(evts)
        ok = rc == want_rc and got == want_events
        if scenario in ("paper_out_during", "stuck"):
            ok = ok and printer.canceled == [1]  # job canceled so it won't print later
        failures += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {name:34} rc={rc} events={got}"
              + ("" if ok else f"   (wanted rc={want_rc} events={want_events}, canceled={printer.canceled})"))

    # payload shape checks
    rc, evts, printer = run("paper_out_before")
    e = evts[0]
    ok = (e["severity"] == "critical" and e["printer"]["host"] == "127.0.0.1"
          and "media-empty-error" in e["printer"]["state_reasons"]
          and e["printer"]["markers"][0] == {"name": "Black ink", "color": "#000000", "level": 80}
          and e["printer"]["markers"][3]["level"] is None)
    failures += not ok
    print(f"{'PASS' if ok else 'FAIL'}  generic payload shape")
    print("      " + json.dumps(e)[:300] + "...")

    rc, evts, _ = run("paper_out_before", webhook_format="discord")
    ok = evts and evts[0]["embeds"][0]["title"].endswith("paper out") and evts[0]["embeds"][0]["color"] == 0xE74C3C
    failures += not ok
    print(f"{'PASS' if ok else 'FAIL'}  discord payload shape")

    rc, evts, _ = run("paper_out_before", webhook_format="ntfy")
    ok = evts and "out of paper" in evts[0]["_raw"] and evts[0]["_headers"].get("Priority") == "high"
    failures += not ok
    print(f"{'PASS' if ok else 'FAIL'}  ntfy payload shape")

    # mock prefers JPEG when offered; --keep-job leaves the job alone
    rc, evts, printer = run("ok")
    ok = printer.received_formats == ["image/jpeg"]
    failures += not ok
    print(f"{'PASS' if ok else 'FAIL'}  picks JPEG when available")
    rc, evts, printer = run("paper_out_during", ["--keep-job"])
    ok = rc == 2 and printer.canceled == []
    failures += not ok
    print(f"{'PASS' if ok else 'FAIL'}  --keep-job leaves job queued")

    # ---- photo mode (mock Unsplash) ----------------------------------------
    from mock_unsplash import MockUnsplash

    def photo_run(mode, key="test-key"):
        u = MockUnsplash(mode)
        rc, evts, printer = run("ok", ["--pattern", "photo", "--unsplash-key", key, "--unsplash-api", u.url])
        u.stop()
        return rc, evts, u

    rc, evts, u = photo_run("ok")
    ok = rc == 0 and u.download_hits == ["mockVivid2"] and u.api_calls == 1
    failures += not ok
    print(f"{'PASS' if ok else 'FAIL'}  photo: picks most colorful, tracks download  hits={u.download_hits}")
    for mode, key, label in (("ok", "wrong-key", "bad key"), ("ratelimit", "test-key", "rate limited"),
                             ("broken-images", "test-key", "image CDN failing")):
        rc, evts, u = photo_run(mode, key)
        ok = rc == 0 and u.download_hits == [] and evts == []
        failures += not ok
        print(f"{'PASS' if ok else 'FAIL'}  photo: {label:18} -> falls back to test pattern, still prints")
    ok = pk.main(["127.0.0.1", "--pattern", "photo"]) == pk.EXIT_USAGE
    failures += not ok
    print(f"{'PASS' if ok else 'FAIL'}  photo: missing key is a config error (exit 1)")
    ok = pk.main(["127.0.0.1", "--no-such-option"]) == pk.EXIT_USAGE and pk.main(["--version"]) == pk.EXIT_OK
    failures += not ok
    print(f"{'PASS' if ok else 'FAIL'}  bad option exits 1, --version exits 0")

    print(f"\n{'ALL PASSED' if not failures else f'{failures} FAILED'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
