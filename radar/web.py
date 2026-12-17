"""Dashboard web kecil (stdlib http.server). Jalankan di belakang SSH tunnel / Tailscale, bukan internet publik."""
from __future__ import annotations

import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .config import Config
from .marketplaces import REGISTRY
from .report import render_html, to_json
from .scoring import compute_scores
from .storage import Storage

log = logging.getLogger(__name__)


def make_handler(cfg: Config):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # noqa: N802
            log.info("web: " + fmt, *args)

        def _send(self, code: int, body: str, ctype: str) -> None:
            data = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):  # noqa: N802
            u = urlparse(self.path)
            q = parse_qs(u.query)
            mp = (q.get("mp") or [None])[0]
            if mp and mp not in REGISTRY:
                mp = None
            db = Storage(cfg.storage.db_url)
            try:
                scores = compute_scores(db, cfg.scoring, mp)
                if u.path == "/api/scores":
                    return self._send(200, to_json(scores), "application/json; charset=utf-8")
                if u.path in ("/", "/index.html"):
                    links = [("Semua", "/")] + [(n.capitalize(), f"/?mp={n}") for n in REGISTRY]
                    body = render_html(scores, db.recent_runs(15), db.recent_events(15),
                                       subtitle=f"Jendela {cfg.scoring.window_days} hari · "
                                                f"{mp or 'semua marketplace'} · {len(scores)} produk",
                                       filter_links=links)
                    return self._send(200, body, "text/html; charset=utf-8")
                if u.path == "/healthz":
                    return self._send(200, "ok", "text/plain")
                return self._send(404, "not found", "text/plain")
            finally:
                db.close()

    return Handler


def serve(cfg: Config, host: str = "127.0.0.1", port: int = 8080) -> None:
    httpd = ThreadingHTTPServer((host, port), make_handler(cfg))
    print(f"Dashboard: http://{host}:{port}/  (Ctrl+C untuk berhenti)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
