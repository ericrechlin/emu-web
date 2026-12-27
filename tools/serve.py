#!/usr/bin/env python3
"""Local dev server for emu-web with the cross-origin isolation headers
required by SharedArrayBuffer (Emscripten -pthread builds).

  python3 tools/serve.py [PORT] [--bind ADDR] [--plain]

--plain omits the isolation headers, like an ordinary static web host; the
page then runs the cooperative (-coop) builds. With --bind set to a LAN
address, the page runs in a non-localhost plain HTTP context."""
import argparse
import http.server
from io import BytesIO
import mimetypes
import sys
from pathlib import Path
from urllib.parse import unquote

from artifact_notices import hosted_files

mimetypes.add_type("application/wasm", ".wasm")
mimetypes.add_type("application/manifest+json", ".webmanifest")

ROOT = Path(__file__).resolve().parent.parent

# URL prefix -> on-disk directory (relative to repo root)
REWRITES = [("/calculators", "web/calculators"), ("/build", "build"), ("/roms", "local-roms"),
            ("/bundled-roms", "web/bundled-roms")]

class Handler(http.server.SimpleHTTPRequestHandler):
    def send_head(self):
        if self.path.startswith("/LICENSES/"):
            name = self.path.split("?", 1)[0].removeprefix("/LICENSES/")
            data = hosted_files().get(name)
            if data is None:
                self.send_error(404)
                return None
            self.send_response(200)
            self.send_header("Content-Type", ("text/html" if name == "index.html" else "text/plain") + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            return BytesIO(data)
        return super().send_head()

    def do_GET(self):
        # Trace beacon: /trace?stage=<progress marker from wasm/JS>
        if self.path.startswith("/trace?"):
            self.log_message("TRACE %s", self.path.split("=", 1)[-1][:120])
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        super().do_GET()

    def translate_path(self, path):
        path = unquote(path)
        if "?" in path:
            path = path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            return str(ROOT / "web" / "index.html")
        top = path.lstrip("/")
        if top and "/" not in top and (ROOT / "web" / top).is_file():
            return str(ROOT / "web" / top)          # app.js, style.css, sha256.js, ...
        for prefix, target in REWRITES:
            if path == prefix or path.startswith(prefix + "/"):
                return str(ROOT / target / path[len(prefix) + 1:])
        return super().translate_path(path)

    isolate = True

    def end_headers(self):
        if self.isolate:
            self.send_header("Cross-Origin-Opener-Policy", "same-origin")
            self.send_header("Cross-Origin-Embedder-Policy", "require-corp")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="emu-web dev server")
    ap.add_argument("port", nargs="?", type=int, default=8421)
    ap.add_argument("--bind", default="127.0.0.1", help="address to listen on (default 127.0.0.1)")
    ap.add_argument("--plain", action="store_true", help="no COOP/COEP headers (plain static host)")
    args = ap.parse_args()
    Handler.isolate = not args.plain
    print(f"emu-web dev server: http://{args.bind}:{args.port}/ "
          f"({'no isolation headers' if args.plain else 'COOP+COEP enabled'})", flush=True)
    http.server.ThreadingHTTPServer((args.bind, args.port), Handler).serve_forever()
