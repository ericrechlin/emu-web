#!/usr/bin/env python3
"""Run emu-web from this folder: a local web server with the two headers the
emulators need (Cross-Origin-Opener-Policy / Cross-Origin-Embedder-Policy).
GPL-2.0-or-later.

    python3 serve.py [PORT] [--lan] [--no-browser]

Serves this folder on http://127.0.0.1:PORT/ (default 8000, or the next free
port) and opens it in the default browser. Only this computer can connect.
--lan also listens on the network. Other devices then reach it over plain
http, where browsers do not allow WebAssembly threads; the page runs its
single-thread build there instead (same authentic speed, lower maximum
speed; see README.md).
"""
import functools
import http.server
import mimetypes
import socket
import sys
import threading
import webbrowser
from pathlib import Path

for ext, mime in ((".webmanifest", "application/manifest+json"), (".wasm", "application/wasm"),
                  (".js", "text/javascript"), (".kml", "text/plain"),
                  (".kmi", "text/plain"), (".md", "text/plain")):
    mimetypes.add_type(mime, ext)
ROOT = Path(__file__).resolve().parent


class Handler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Cross-Origin-Embedder-Policy", "require-corp")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def log_message(self, fmt, *args):
        pass


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    host = "0.0.0.0" if "--lan" in sys.argv else "127.0.0.1"
    first = int(args[0]) if args else 8000
    handler = functools.partial(Handler, directory=str(ROOT))
    for port in range(first, first + 50):
        try:
            server = http.server.ThreadingHTTPServer((host, port), handler)
            break
        except OSError:
            continue
    else:
        sys.exit(f"no free port in {first}..{first + 49}")
    url = f"http://127.0.0.1:{port}/"
    print(f"emu-web is running at {url}  (Ctrl+C to stop)")
    if host != "127.0.0.1":
        print(f"also listening on the network ({socket.gethostname()}:{port}); other devices get the "
              "single-thread build (lower maximum speed), see README.md")
    if "--no-browser" not in sys.argv:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
