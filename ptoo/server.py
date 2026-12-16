#!/usr/bin/env python3
# =============================================================================
# server.py — o app web local (design.md §App web, D1): HTTP/JSON sobre a session.py
# -----------------------------------------------------------------------------
# ThreadingHTTPServer em 127.0.0.1 (porta livre), stdlib pura. Serve o front
# estático de ptoo/web/ e uma API JSON que só repassa para UMA Session — nenhuma
# lógica de pipeline ou de edição mora aqui (design.md §Sessão).
#
#   GET  /                    index.html          GET  /web/<arquivo>   estáticos
#   GET  /api/ui              grupos, campos e defaults (fonte: panel.py)
#   GET  /api/state           estado da sessão (ou {"open": false})
#   POST /api/open            {"path": "..."}  → {"kind": "image", info…} ou
#                             {"kind": "project", "state"} (imagem com projeto ao lado
#                             abre o projeto)
#   POST /api/upload?name=..  corpo = bytes da imagem          → info da imagem
#   POST /api/run             {"params": {...}, "edits"?: {...}} → state
#                             (sem "edits": reaplica as restrições correntes)
#   POST /api/edit            {"op": ...}                       → state
#   POST /api/rotate          {"deg": graus absolutos}          → state
#   POST /api/ai_points       {"points": [[x, y, 1|0]…], "params"?: {...}} → state (F6.3)
#   POST /api/height_points   {"points": [[x, y, z]…], "params"?: {...}} → state (F8.4)
#   POST /api/clear_constraints                                 → state
#   POST /api/save            {"path"?: "...", "name"?: "..."}
#                             → {"path", "beziers", "project"} (SVG + .ptoo.json)
#   GET  /api/rectified.png · /api/overlay.png · /api/outline.svg
#
# Segurança (é um servidor local que lê e grava arquivos): só escuta em 127.0.0.1;
# recusa Host que não seja o próprio endereço (DNS rebinding); POST exige o
# Content-Type JSON (ou octet-stream no upload), que um formulário de outro site
# não consegue mandar sem preflight CORS — e o servidor não responde CORS.
# =============================================================================

import json
import mimetypes
import os
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from ptoo import panel
from ptoo.session import Session, SessionError

WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
MAX_UPLOAD = 64 * 1024 * 1024
MAX_JSON = 4 * 1024 * 1024


class App:
    """Uma sessão + o lock que serializa o acesso a ela (o Pipeline não é thread-safe)."""

    def __init__(self, session=None):
        self.session = session or Session()
        self.lock = threading.Lock()


class Handler(BaseHTTPRequestHandler):
    server_version = "ptoo"
    protocol_version = "HTTP/1.1"

    # ------------------------------------------------------------------ util
    def log_message(self, fmt, *args):          # silencioso (o terminal é do usuário)
        if getattr(self.server, "verbose", False):
            super().log_message(fmt, *args)

    @property
    def app(self):
        return self.server.app

    def _send(self, status, body, ctype, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, obj, status=HTTPStatus.OK):
        self._send(status, json.dumps(obj).encode("utf-8"), "application/json; charset=utf-8")

    def _error(self, status, code, message):
        self._json({"error": {"code": code, "message": message}}, status)

    def _host_ok(self):
        host = (self.headers.get("Host") or "").strip().lower()
        port = self.server.server_address[1]
        return host in {f"127.0.0.1:{port}", f"localhost:{port}"}

    def _body(self, limit):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if n < 0 or n > limit:
            raise SessionError("bad_request", f"request body too large (limit {limit} bytes)")
        return self.rfile.read(n) if n else b""

    def _json_body(self):
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            raise SessionError("bad_request", "Content-Type must be application/json")
        raw = self._body(MAX_JSON)
        try:
            doc = json.loads(raw.decode("utf-8") or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise SessionError("bad_request", "body is not valid JSON") from None
        if not isinstance(doc, dict):
            raise SessionError("bad_request", "body must be a JSON object")
        return doc

    # ------------------------------------------------------------------ GET
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if not self._host_ok():
            return self._error(HTTPStatus.FORBIDDEN, "bad_host", "unexpected Host header")
        path = urlparse(self.path).path
        try:
            if path in ("/", "/index.html"):
                return self._static("index.html")
            if path.startswith("/web/"):
                return self._static(path[len("/web/"):])
            if path == "/api/ui":
                return self._json(panel.ui_spec())
            s = self.app.session
            with self.app.lock:
                if path == "/api/state":
                    if s.result is None:
                        return self._json({"open": s._pipeline is not None, "name": s.name,
                                           "image": s.image_path})
                    return self._json({"open": True, **s.state(),
                                       "default_svg_path": s.default_svg_path(),
                                       "default_project_path": s.default_project_path()})
                if path == "/api/rectified.png":
                    return self._send(HTTPStatus.OK, s.rectified_png(), "image/png")
                if path == "/api/overlay.png":
                    return self._send(HTTPStatus.OK, s.overlay_png(), "image/png")
                if path == "/api/outline.svg":
                    fname = f"{s.name or 'outline'}.svg".replace('"', "")
                    return self._send(HTTPStatus.OK, s.svg().encode("utf-8"),
                                      "image/svg+xml; charset=utf-8",
                                      {"Content-Disposition": f'attachment; filename="{fname}"'})
        except SessionError as e:
            return self._error(HTTPStatus.BAD_REQUEST, e.code, e.message)
        except Exception as e:                    # noqa: BLE001 — nunca derruba o servidor
            return self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "internal",
                               f"internal error: {type(e).__name__}: {e}")
        self._error(HTTPStatus.NOT_FOUND, "not_found", f"no such resource: {path}")

    def _static(self, rel):
        base = os.path.realpath(WEB_DIR)
        full = os.path.realpath(os.path.join(base, rel))
        if not full.startswith(base + os.sep) or not os.path.isfile(full):
            return self._error(HTTPStatus.NOT_FOUND, "not_found", f"no such file: {rel}")
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if full.endswith(".js"):
            ctype = "text/javascript"            # módulos ES exigem um MIME de JS
        if ctype.startswith("text/"):
            ctype += "; charset=utf-8"
        with open(full, "rb") as fh:
            self._send(HTTPStatus.OK, fh.read(), ctype)

    # ------------------------------------------------------------------ POST
    def do_POST(self):
        if not self._host_ok():
            return self._error(HTTPStatus.FORBIDDEN, "bad_host", "unexpected Host header")
        url = urlparse(self.path)
        s = self.app.session
        try:
            if url.path == "/api/upload":
                ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                if ctype != "application/octet-stream":
                    raise SessionError("bad_request",
                                       "Content-Type must be application/octet-stream")
                name = (parse_qs(url.query).get("name") or ["outline"])[0]
                data = self._body(MAX_UPLOAD)
                with self.app.lock:
                    return self._json(s.open_bytes(data, name=name))
            doc = self._json_body()
            with self.app.lock:
                if url.path == "/api/open":
                    path = doc.get("path")
                    if not isinstance(path, str) or not path.strip():
                        raise SessionError("bad_request", "path is required")
                    got = s.open_path(path.strip())
                    if got["kind"] == "image":
                        return self._json({"kind": "image", **got["info"]})
                    return self._json(got)
                if url.path == "/api/run":
                    return self._json(s.run(doc.get("params"), doc.get("edits")))
                if url.path == "/api/edit":
                    return self._json(s.edit(doc))
                if url.path == "/api/rotate":
                    return self._json(s.rotate(doc.get("deg")))
                if url.path == "/api/ai_points":
                    return self._json(s.set_ai_points(doc.get("points"), doc.get("params")))
                if url.path == "/api/height_points":
                    return self._json(s.set_height_points(doc.get("points"), doc.get("params")))
                if url.path == "/api/clear_constraints":
                    return self._json(s.clear_constraints())
                if url.path == "/api/save":
                    return self._json(s.save(doc.get("path") or None,
                                             name=doc.get("name") or None))
        except SessionError as e:
            return self._error(HTTPStatus.BAD_REQUEST, e.code, e.message)
        except Exception as e:                    # noqa: BLE001 — nunca derruba o servidor
            return self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "internal",
                               f"internal error: {type(e).__name__}: {e}")
        self._error(HTTPStatus.NOT_FOUND, "not_found", f"no such endpoint: {url.path}")


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, app, port=0, verbose=False):
        super().__init__(("127.0.0.1", port), Handler)
        self.app = app
        self.verbose = verbose

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server_address[1]}/"


def serve(image=None, port=0, open_browser=True, verbose=False, out=print):
    """Sobe o app (bloqueia até Ctrl+C). `image` = abre já com essa imagem ou projeto
    (uma imagem com projeto ao lado abre o projeto)."""
    app = App()
    if image:
        got = app.session.open_path(image)       # SessionError sobe p/ a CLI
        if got["kind"] == "project":
            out(f"Opened project {app.session.project_path}")
    srv = Server(app, port=port, verbose=verbose)
    out(f"PtoO app running at {srv.url}  (Ctrl+C to stop)")
    if open_browser:
        threading.Timer(0.3, webbrowser.open, args=(srv.url,)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0
