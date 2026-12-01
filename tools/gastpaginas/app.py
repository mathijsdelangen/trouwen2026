"""Lokale tool om foto's per daggastengroep uit te zoeken en de persoonlijke
pagina's te bouwen. Luistert uitsluitend op 127.0.0.1.

    python app.py            start de interface op http://127.0.0.1:8766
    python app.py scan       scan nieuwe/gewijzigde foto's op gezichten
    python app.py build      bouw alleen de pagina's in <repo>/g
    python app.py status     wat moet er nog gebeuren (scannen, bouwen, publiceren)?
    python app.py publish    zet de gebouwde pagina's op de server en controleer live
    python app.py berichten  maak de WhatsApp-berichten opnieuw (.local/whatsapp-berichten.txt)
"""

from __future__ import annotations

import argparse
import json
import logging
import secrets
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from gasten import OUTPUT, Curator

HERE = Path(__file__).resolve().parent
LOGGER = logging.getLogger(__name__)
PAGE_TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
              ".js": "text/javascript; charset=utf-8", ".jpg": "image/jpeg", ".webp": "image/webp",
              ".mp4": "video/mp4"}
TOOL_CSP = "default-src 'self'; img-src 'self'; frame-ancestors 'none'; base-uri 'none'"
# De gastpagina gebruikt inline --ratio-stijlen en een blob-download, net als live.
PAGE_CSP = "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob:; base-uri 'none'"
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}


def create_server(curator: Curator, port: int) -> ThreadingHTTPServer:
    token = secrets.token_urlsafe(32)
    build = {"status": "idle", "done": 0, "total": 0, "result": None, "error": None}
    build_lock = threading.Lock()

    def run_build() -> None:
        try:
            def progress(done, total):
                build.update(done=done, total=total)
            build["result"] = curator.build(progress=progress)
            build["status"] = "done"
        except Exception as error:  # zichtbaar maken in de interface
            LOGGER.exception("Bouwen mislukt")
            build.update(status="error", error=str(error))

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, status: int, body: bytes, mime: str, cache: bool = False, csp: str = TOOL_CSP) -> None:
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "private, max-age=3600" if cache else "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", csp)
            self.end_headers()
            self.wfile.write(body)

        def json(self, status: int, value) -> None:
            self.send(status, json.dumps(value, ensure_ascii=False).encode(), "application/json")

        def allowed_host(self) -> bool:
            port = self.server.server_port
            return self.headers.get("Host", "") in {f"127.0.0.1:{port}", f"localhost:{port}"}

        def handle_errors(self, action) -> None:
            try:
                action()
            except (KeyError, FileNotFoundError):
                self.json(404, {"error": "Niet gevonden."})
            except ValueError as error:
                self.json(400, {"error": str(error)})
            except Exception:
                LOGGER.exception("Aanvraag mislukt")
                self.json(500, {"error": "Er ging iets mis; zie de terminal."})

        def do_GET(self) -> None:
            if not self.allowed_host():
                return self.json(403, {"error": "Alleen localhost is toegestaan."})
            url = urlsplit(self.path)
            query = {k: v[0] for k, v in parse_qs(url.query).items()}

            def action():
                path = url.path
                if path in STATIC:
                    name, mime = STATIC[path]
                    self.send(200, (HERE / "web" / name).read_bytes(), mime)
                elif path == "/api/overview":
                    self.json(200, {**curator.overview(), "token": token, "build": build})
                elif path == "/api/clusters":
                    self.json(200, curator.clusters(int(query.get("offset", 0))))
                elif path == "/api/candidates":
                    self.json(200, curator.candidates(query["person"]))
                elif path == "/api/photo-faces":
                    self.json(200, curator.photo_faces(query["path"]))
                elif path == "/api/party":
                    self.json(200, {"photos": curator.party_photos(curator.find_party(query["key"]))})
                elif path == "/api/browse":
                    self.json(200, curator.browse(query.get("folder")))
                elif path == "/api/build":
                    self.json(200, build)
                elif path == "/thumb":
                    size = 1600 if query.get("size") == "large" else 480
                    self.send(200, curator.thumbnail(query["path"], size), "image/jpeg", cache=True)
                elif path == "/crop":
                    self.send(200, curator.crop(query["id"]), "image/jpeg", cache=True)
                elif path.startswith("/g/"):
                    # Gebouwde gastpagina's lokaal bekijken, precies zoals op de server.
                    root = OUTPUT.resolve()
                    target = (root / unquote(path[3:])).resolve()
                    if not target.is_relative_to(root):
                        raise ValueError("Ongeldig pad.")
                    if target.is_dir():
                        if not path.endswith("/"):
                            self.send_response(301)
                            self.send_header("Location", path + "/")
                            self.end_headers()
                            return
                        target = target / "index.html"
                    mime = PAGE_TYPES.get(target.suffix)
                    if mime is None:
                        raise FileNotFoundError
                    self.send(200, target.read_bytes(), mime, csp=PAGE_CSP)
                else:
                    self.json(404, {"error": "Niet gevonden."})

            self.handle_errors(action)

        def do_POST(self) -> None:
            port = self.server.server_port
            origin = self.headers.get("Origin")
            if (not self.allowed_host() or self.headers.get("X-Local-Token") != token
                    or (origin and origin not in {f"http://127.0.0.1:{port}", f"http://localhost:{port}"})):
                return self.json(403, {"error": "Ongeldige lokale aanvraag. Vernieuw de pagina."})

            def action():
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 100_000:
                    raise ValueError("Ongeldige aanvraaggrootte.")
                request = json.loads(self.rfile.read(length))
                path = urlsplit(self.path).path
                if path == "/api/faces":
                    person = request.get("person")
                    curator.set_faces(None if person is None else str(person),
                                      [str(f) for f in request.get("yes", [])],
                                      [str(f) for f in request.get("no", [])])
                elif path == "/api/scan":
                    if request.get("stop"):
                        curator.index.stop()
                    else:
                        curator.start_scan()
                elif path == "/api/photo":
                    curator.set_photo(str(request["party"]), str(request["path"]), bool(request["include"]))
                elif path == "/api/base-url":
                    curator.set_base_url(str(request["url"]))
                elif path == "/api/build":
                    with build_lock:
                        if build["status"] == "running":
                            raise ValueError("Er wordt al gebouwd.")
                        build.update(status="running", done=0, total=0, result=None, error=None)
                    threading.Thread(target=run_build, daemon=True).start()
                else:
                    return self.json(404, {"error": "Niet gevonden."})
                self.json(200, {"ok": True})

            self.handle_errors(action)

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", nargs="?", default="serve",
                        choices=["serve", "scan", "build", "status", "publish", "berichten"])
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--remote", default=None, help="andere servermap (alleen om te testen)")
    args = parser.parse_args()
    sys.stdout.reconfigure(errors="replace")
    curator = Curator()
    if args.command in ("status", "publish", "berichten"):
        import publish
        if args.command == "status":
            sys.exit(publish.status(curator))
        if args.command == "publish":
            remote = args.remote or publish.REMOTE
            sys.exit(publish.publish(curator, remote, verify=remote == publish.REMOTE))
        print(f"Geschreven: {publish.messages(curator)}")
        return
    if args.command == "scan":
        curator.start_scan()
        while curator.scan_thread.is_alive():
            curator.scan_thread.join(5)
            status = curator.index.status
            print(f"\r{status['done']}/{status['total']} foto's, {len(curator.index.faces)} gezichten", end="", flush=True)
        print()
        return
    if args.command == "build":
        result = curator.build(progress=lambda d, t: print(f"\r{d}/{t} foto's", end="", flush=True))
        print()
        for page in result["pages"]:
            print(f"{page['names']:<45} {page['count']:>4}  {page['url']}")
        return
    server = create_server(curator, args.port)
    print(f"Open http://127.0.0.1:{args.port}  (stoppen met Ctrl+C)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
