"""Mock of the Unsplash API endpoints nozzler uses.

Serves /photos/random (JSON shaped like the real API), image URLs, and the
download-tracking endpoint. Three candidate photos with very different
colorfulness let tests check that the most colorful one is picked.
"""
from __future__ import annotations

import io
import json
import math
import random
import socket
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PIL import Image, ImageDraw, ImageFilter


def make_image(kind: str, size=(1200, 1800)) -> Image.Image:
    w, h = size
    rnd = random.Random(kind)
    if kind == "gray":
        img = Image.new("RGB", size, (128, 128, 128))
        d = ImageDraw.Draw(img)
        for _ in range(40):
            v = rnd.randint(60, 200)
            x, y, r = rnd.randint(0, w), rnd.randint(0, h), rnd.randint(40, 300)
            d.ellipse([x - r, y - r, x + r, y + r], fill=(v, v, v + 5))
        return img.filter(ImageFilter.GaussianBlur(20))
    if kind == "muted":
        img = Image.new("RGB", size, (150, 140, 120))
        d = ImageDraw.Draw(img)
        for _ in range(40):
            v = rnd.randint(90, 190)
            x, y, r = rnd.randint(0, w), rnd.randint(0, h), rnd.randint(40, 300)
            d.ellipse([x - r, y - r, x + r, y + r], fill=(v + 20, v, v - 25))
        return img.filter(ImageFilter.GaussianBlur(20))
    # "vivid": abstract, painterly, lots of saturated color
    img = Image.new("RGB", size)
    px = img.load()
    for y in range(0, h, 4):
        for x in range(0, w, 4):
            r = int(127 + 127 * math.sin(x / 140 + y / 260))
            g = int(127 + 127 * math.sin(y / 170 + 2.1))
            b = int(127 + 127 * math.sin((x + y) / 210 + 4.2))
            for dy in range(4):
                for dx in range(4):
                    if x + dx < w and y + dy < h:
                        px[x + dx, y + dy] = (r, g, b)
    d = ImageDraw.Draw(img)
    palette = [(255, 40, 80), (255, 200, 0), (0, 200, 255), (120, 0, 255), (0, 230, 120), (255, 110, 0)]
    for _ in range(70):
        c = rnd.choice(palette)
        x, y, r = rnd.randint(0, w), rnd.randint(0, h), rnd.randint(30, 220)
        d.ellipse([x - r, y - r, x + r, y + r], fill=c)
    return img.filter(ImageFilter.GaussianBlur(6))


class MockUnsplash:
    def __init__(self, mode: str = "ok", key: str = "test-key"):
        self.mode, self.key = mode, key
        self.download_hits: list[str] = []
        self.api_calls = 0
        self.images = {k: make_image(k) for k in ("gray", "muted", "vivid")}
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        self.port = s.getsockname()[1]
        s.close()
        mock = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def send(self, code, body=b"", ctype="application/json"):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                u = urllib.parse.urlsplit(self.path)
                q = dict(urllib.parse.parse_qsl(u.query))
                if u.path == "/photos/random":
                    mock.api_calls += 1
                    if self.headers.get("Authorization") != f"Client-ID {mock.key}":
                        return self.send(401, b'{"errors":["OAuth error: The access token is invalid"]}')
                    if mock.mode == "ratelimit":
                        return self.send(403, b"Rate Limit Exceeded", "text/plain")
                    n = int(q.get("count", 1))
                    return self.send(200, json.dumps(mock.photos()[:n]).encode())
                if u.path.startswith("/img/"):
                    kind = u.path.split("/")[2]
                    if mock.mode == "broken-images":
                        return self.send(500, b"oops", "text/plain")
                    img = mock.images[kind]
                    if "w" in q:  # thumbnail vs. sized request, like imgix
                        img = img.resize((int(q["w"]), int(q.get("h", int(q["w"]) * 1.5))))
                    buf = io.BytesIO()
                    img.save(buf, "JPEG", quality=85)
                    return self.send(200, buf.getvalue(), "image/jpeg")
                if u.path.startswith("/photos/") and u.path.endswith("/download"):
                    mock.download_hits.append(u.path.split("/")[2])
                    return self.send(200, b'{"url":"x"}')
                self.send(404, b"{}")

        self.server = ThreadingHTTPServer(("127.0.0.1", self.port), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def stop(self) -> None:
        self.server.shutdown()

    def photos(self) -> list[dict]:
        base = self.url
        out = []
        meta = {
            "gray": ("Foggy pier at dawn", None, {}),
            "muted": ("Desert road", {"name": "Moab, Utah, United States", "city": "Moab", "country": "United States"},
                      {"make": "FUJIFILM", "model": "X-T4", "exposure_time": "1/250", "aperture": "8.0",
                       "focal_length": "23.0", "iso": 160}),
            "vivid": ("Paint swirls in a dozen bright colors, photographed from above on a studio table",
                      {"name": "Lisbon, Portugal", "city": "Lisbon", "country": "Portugal"},
                      {"make": "SONY", "model": "ILCE-7M3", "exposure_time": "1/125", "aperture": "5.6",
                       "focal_length": "35.0", "iso": 400}),
        }
        for i, kind in enumerate(("gray", "muted", "vivid")):
            desc, loc, exif = meta[kind]
            pid = f"mock{kind.title()}{i}"
            out.append({
                "id": pid, "created_at": "2025-06-14T09:30:00Z", "width": 4000, "height": 6000,
                "color": {"gray": "#8c8c8c", "muted": "#a6967a", "vivid": "#d9408c"}[kind],
                "likes": 1234 * (i + 1), "description": desc if kind != "muted" else None,
                "alt_description": "a long empty road through red rock country",
                "urls": {"raw": f"{base}/img/{kind}?ixid=abc123&ixlib=rb-4.0.3",
                         "full": f"{base}/img/{kind}?ixid=abc123&q=85",
                         "regular": f"{base}/img/{kind}?ixid=abc123&w=1080",
                         "small": f"{base}/img/{kind}?ixid=abc123&w=400",
                         "thumb": f"{base}/img/{kind}?ixid=abc123&w=200"},
                "links": {"html": f"https://unsplash.com/photos/{pid}",
                          "download_location": f"{base}/photos/{pid}/download?ixid=abc123"},
                "user": {"name": {"gray": "Ana Ruiz", "muted": "Tom Becker", "vivid": "Priya Natarajan"}[kind],
                         "links": {"html": f"https://unsplash.com/@{kind}"}},
                "location": loc, "exif": exif,
            })
        return out
