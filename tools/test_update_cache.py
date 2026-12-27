#!/usr/bin/env python3
"""After an update, the browser shows the new faceplate. GPL-2.0-or-later.

    python3 tools/test_update_cache.py [--evidence DIR] [--keep]

Stages two release folders from this tree, with the page files stamped by
tools/stamp-release.py as tools/package-release.sh stamps them:
- Release N, its files dated 20 days back, as on a host where a release has
  been up for a while.
- Release N+1, dated now, whose HP 50g Adaptive faceplate has its body painted
  green.
The server answers like the hpcalc.org portal (Apache, as measured):
- .js, .css, .ico and .png are sent with Cache-Control: max-age=604800, public.
- Everything else, the entry page included, gets only Last-Modified and an
  ETag, so browsers cache it heuristically.
Conditional requests get 304.

The steps:
1. Release N is loaded.
2. The server switches to N+1 and the page is reloaded once. The new faceplate
   must show (green on the calculator), it must have been requested by its
   content (a hash in the name), and the page's file cache must hold only the new copy.
3. A second reload of the unchanged N+1 must download nothing. The only
   requests are the entry page and service worker, each answered 304.

Scenarios, each in its own fresh browser profile:
  portal           the portal's headers; no isolation headers, so coi-sw.js
                   controls the page
  portal-isolated  the portal's headers plus the isolation headers (the
                   release .htaccess honored), no service worker
  stale-entry      a host that keeps every file for a year, the entry page
                   included. A new visit keeps the complete older version
                   until a reload brings the new one. The legacy address
                   with ?emu= and the canonical one have separate cache entries.

Needs make all (build/emu48) and web/bundled-roms (tools/fetch-bundled-roms.py).
Exit 0 only if every check passed.
"""
import argparse
import functools
import http.server
import io
import json
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
FAMILY, KML, FACE = "emu48", "real50g-adaptive.kml", "real50g-adaptive.face"
OLD_FILL, NEW_FILL = ("path #37373a texture sheen 14 2 4201 M 109.33 58.48", "path #00c000 M 109.33 58.48")
PAGE_FILES = ["index.html", "style.css", "app.js", "printer82240.js", "real82240b.png",
              "app.webmanifest", "apple-touch-icon.png", "icon-192.png", "icon-512.png", "icon-maskable.png",
              "real82240b-switch-off.png", "real82240b-light-off.png", "sha256.js", "coi-sw.js"]


def stage(root, build_id, new_face):
    """A release folder with the page files copied and stamped. Release N
    copies what the HP 50g uses and dates its files 20 days back."""
    root.mkdir(parents=True)
    copy = not new_face
    def place(src, dst):
        if src.is_dir():
            shutil.copytree(src, dst)
        else:
            shutil.copy2(src, dst)
    for name in PAGE_FILES:
        shutil.copy2(WEB / name, root / name)
    (root / "build").mkdir()
    for target in ("emu48", "printer"):
        (root / "build" / target).mkdir()
        for item in (ROOT / "build" / target).iterdir():
            if item.suffix in (".js", ".wasm"):
                place(item, root / "build" / target / item.name)
    (root / "bundled-roms").mkdir()
    place(WEB / "bundled-roms" / FAMILY, root / "bundled-roms" / FAMILY)
    calculators = root / "calculators"
    calculators.mkdir()
    for family in (WEB / "calculators").iterdir():
        if family.name != FAMILY:
            place(family, calculators / family.name)
    own = calculators / FAMILY
    own.mkdir()
    for item in (WEB / "calculators" / FAMILY).iterdir():
        if item.name not in (FACE, "assets.json"):
            place(item, own / item.name)
    face = (WEB / "calculators" / FAMILY / FACE).read_bytes()
    if new_face:
        assert face.count(OLD_FILL.encode()) == 1, "the faceplate line to recolor is missing"
        face = face.replace(OLD_FILL.encode(), NEW_FILL.encode())
    (own / FACE).write_bytes(face)
    assets = json.loads((WEB / "calculators" / FAMILY / "assets.json").read_text())
    assets[FACE].update(bytes=len(face), sha256=hashlib.sha256(face).hexdigest())
    (own / "assets.json").write_text(json.dumps(assets, indent=1))
    subprocess.run([sys.executable, "-I", str(ROOT / "tools/stamp-release.py"), str(root), build_id],
                   check=True, stdout=subprocess.DEVNULL)
    page = (root / "index.html").read_text()
    def stamped(name):
        path, = root.glob("*-" + name)
        assert path.name == hashlib.sha256(path.read_bytes()).hexdigest()[:16] + "-" + name
        return path
    manifest = stamped("app.webmanifest")
    assert f'rel="manifest" href="{manifest.name}"' in page
    apple = stamped("apple-touch-icon.png")
    assert f'href="{apple.name}"' in page and Image.open(apple).size == (180, 180)
    app = json.loads(manifest.read_bytes())
    # An empty id uses the resolved start URL. "./" as an id would identify the origin root.
    assert [app[k] for k in ("id", "start_url", "scope", "display")] == ["", "./", "./", "standalone"]
    for tile, size, purpose in [("192", 192, "any"), ("512", 512, "any"), ("maskable", 512, "maskable")]:
        path = stamped(f"icon-{tile}.png")
        item, = (i for i in app["icons"] if i["src"] == path.name)
        assert item.get("purpose", "any") == purpose and item["sizes"] == f"{size}x{size}"
        with Image.open(path) as icon:
            assert icon.size == (size, size) and icon.format == "PNG"
            if purpose == "maskable":
                assert icon.mode == "RGB"
    if copy:                             # release N has been up for 20 days
        old = time.time() - 20 * 86400
        for path in root.rglob("*"):
            if not path.is_symlink():
                os.utime(path, (old, old))
    return assets[FACE]["sha256"]


PORTAL_MAX_AGE = (".js", ".css", ".ico", ".png")


class Site:
    """One server whose folder can be switched between releases."""
    def __init__(self, isolation, year_for_all):
        self.root, self.log = None, []
        site = self

        class Handler(http.server.SimpleHTTPRequestHandler):
            def __init__(self, *a, **k):
                super().__init__(*a, directory=str(site.root), **k)

            def send_head(self):
                # ETag and If-None-Match, as Apache answers them
                path = Path(self.translate_path(self.path))
                if path.is_dir():
                    path = path / "index.html"
                if path.is_file():
                    st = path.stat()
                    self.etag = f'"{int(st.st_mtime):x}-{st.st_size:x}"'
                    if self.headers.get("If-None-Match") == self.etag:
                        self.send_response(304)
                        self.end_headers()
                        return None
                    tag = self.headers.get("If-None-Match")
                    if tag:                       # a stale tag: answer in full
                        del self.headers["If-None-Match"]
                else:
                    self.etag = None
                return super().send_head()

            def end_headers(self):
                name = self.path.split("?", 1)[0]
                if year_for_all:
                    self.send_header("Cache-Control", "public, max-age=31536000, immutable")
                elif name.endswith(PORTAL_MAX_AGE):
                    self.send_header("Cache-Control", "max-age=604800, public")
                if getattr(self, "etag", None):
                    self.send_header("ETag", self.etag)
                if isolation:
                    self.send_header("Cross-Origin-Opener-Policy", "same-origin")
                    self.send_header("Cross-Origin-Embedder-Policy", "require-corp")
                    self.send_header("Cross-Origin-Resource-Policy", "same-origin")
                super().end_headers()

            def log_request(self, code="-", size="-"):
                site.log.append((self.path, int(getattr(code, "value", code))))

            def log_message(self, fmt, *args):
                pass

        Handler.extensions_map = {**Handler.extensions_map, ".wasm": "application/wasm",
                                  ".webmanifest": "application/manifest+json",
                                  ".js": "text/javascript", ".kml": "text/plain", ".kmi": "text/plain"}
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def green_pixels(page):
    image = Image.open(io.BytesIO(page.locator("#screen").screenshot())).convert("RGB")
    return sum(1 for r, g, b in image.get_flattened_data() if g > 150 and r < 60 and b < 60)


def show_face(page, want_green, timeout=30):
    """Wait for the page and its HP 50g, then for the faceplate to settle."""
    page.wait_for_function("() => globalThis.__emuwebReady === true", timeout=90000)
    page.wait_for_function(f"() => currentModel && currentModel.kml === {json.dumps(KML)}", timeout=60000)
    deadline, count = time.monotonic() + timeout, 0
    time.sleep(2)
    while time.monotonic() < deadline:
        count = green_pixels(page)
        if (count > 20000) == want_green:
            break
        time.sleep(0.5)
    return count


def cached_face(page):
    return page.evaluate("""async () => {
      if (!globalThis.caches) return null;
      const cache = await caches.open("emu-web-assets-v1"), out = [];
      for (const rq of await cache.keys())
        if (rq.url.includes("/real50g-adaptive.face"))
          out.push((await cache.match(rq)).headers.get("x-emu-sha256"));
      return out;
    }""")


def run(pw, name, base, evidence, results, old_sha, new_sha):
    isolation = name != "portal"
    site = Site(isolation, year_for_all=name == "stale-entry")
    site.root = base / "N"
    profile = tempfile.mkdtemp(prefix="cache-profile-", dir=base)
    ctx = pw.chromium.launch_persistent_context(profile, headless=True, viewport={"width": 1000, "height": 1000})
    checks = []

    def check(what, ok, detail=""):
        checks.append((what, bool(ok), detail))
        print(f"  {'PASS' if ok else 'FAIL'} {name}: {what}{' — ' + str(detail) if detail else ''}", flush=True)

    try:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        canonical = f"http://127.0.0.1:{site.port}/#50g"
        url = f"http://127.0.0.1:{site.port}/?emu={FAMILY}#50g"
        page.goto(url, wait_until="domcontentloaded")
        count = show_face(page, want_green=False)
        check("release N shows its faceplate", count < 500, f"{count} green pixels")
        check("release N cached its faceplate", cached_face(page) == [old_sha], cached_face(page))
        check("the model URL is canonical", page.url == canonical, page.url)
        if evidence:
            page.locator("#screen").screenshot(path=str(evidence / f"{name}-N.png"))
        check("release N is controlled as expected",
              page.evaluate("!!(navigator.serviceWorker && navigator.serviceWorker.controller)") == (not isolation))

        site.root, site.log = base / "N1", []
        if name == "stale-entry":
            page.goto("about:blank")                              # a new visit, entry page from the cache
            page.goto(url, wait_until="domcontentloaded")
            count = show_face(page, want_green=False)
            stamp = page.evaluate("BUILD")
            check("the cached page uses its original faceplate",
                  stamp == "release-n" and count < 500 and cached_face(page) == [old_sha], stamp)
            check("the cached page did not fetch the new faceplate", not any(new_sha[:16] in p for p, _ in site.log))
        page.reload(wait_until="domcontentloaded")
        count = show_face(page, want_green=True)
        check("one reload shows the new faceplate", count > 20000, f"{count} green pixels")
        stamp = page.evaluate("document.querySelector('meta[name=\"emu-web-build\"]').content")
        check("the entry page is release N+1", stamp == "release-n1", stamp)
        face_requests = [p for p, _ in site.log if FACE in p]
        check("the new faceplate was requested by its content",
              any(f"/{new_sha[:16]}-{FACE}" in p for p in face_requests), face_requests)
        page.wait_for_timeout(1000)
        check("the old faceplate left the page's file cache", cached_face(page) == [new_sha], cached_face(page))
        if evidence:
            page.locator("#screen").screenshot(path=str(evidence / f"{name}-N1.png"))

        site.log = []                                             # a second, unchanged reload
        page.reload(wait_until="domcontentloaded")
        count = show_face(page, want_green=True)
        page.wait_for_timeout(1500)
        check("the second reload shows the new faceplate",
              count > 20000 and page.evaluate("BUILD") == "release-n1" and cached_face(page) == [new_sha],
              f"{count} green pixels")
        allowed = lambda p: p.split("?")[0] in ("/", "/index.html") or p.endswith("-coi-sw.js")
        check("the second reload downloads nothing",
              all(code == 304 for _, code in site.log) and all(allowed(p) for p, _ in site.log), site.log)
        if name == "stale-entry":
            # replaceModelUrl removes ?emu= from the address bar. Reloading /
            # cannot invalidate the immutable response for /?emu=emu48.
            for address, expected, digest, green in ((url, "release-n", old_sha, False),
                                                     (canonical, "release-n1", new_sha, True)):
                site.log = []
                page.goto("about:blank")
                page.goto(address, wait_until="domcontentloaded")
                count = show_face(page, want_green=green)
                stamp = page.evaluate("BUILD")
                asset = page.evaluate("key => assetIndex[key].sha256", FACE)
                cached = cached_face(page)
                check(f"revisiting {address} shows the complete {expected}",
                      stamp == expected and asset == digest and cached == [digest]
                      and (count > 20000 if green else count < 500),
                      (stamp, asset, cached, count))
                check(f"revisiting {address} downloads nothing", not site.log, site.log)
    except Exception as e:                                        # a hang is a failure
        check("completes", False, str(e)[:300])
    finally:
        ctx.close()
        site.close()
    results[name] = checks


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--evidence", type=Path)
    ap.add_argument("--keep", action="store_true", help="keep the staged releases")
    ap.add_argument("--only", help="comma-separated scenarios")
    args = ap.parse_args()
    for need in (ROOT / "build" / FAMILY / f"{FAMILY}.wasm", WEB / "bundled-roms" / FAMILY / "index.json"):
        if not need.exists():
            sys.exit(f"missing {need}: run make all and tools/fetch-bundled-roms.py")
    if args.evidence:
        args.evidence.mkdir(parents=True, exist_ok=True)
    base = Path(tempfile.mkdtemp(prefix="emu-web-update-"))
    results = {}
    try:
        old = stage(base / "N", "release-n", new_face=False)
        new = stage(base / "N1", "release-n1", new_face=True)
        assert old != new
        # Keep the old URLs available to a tab that still has the old page.
        for path in (base / "N").rglob("*"):
            target = base / "N1" / path.relative_to(base / "N")
            if path.is_file() and not target.exists():
                shutil.copy2(path, target)
        names = ["portal", "portal-isolated", "stale-entry"]
        if args.only:
            names = [n for n in names if n in args.only.split(",")]
        with sync_playwright() as pw:
            for name in names:
                run(pw, name, base, args.evidence, results, old, new)
    finally:
        if not args.keep:
            shutil.rmtree(base, ignore_errors=True)
    failed = [(n, w) for n, cs in results.items() for w, ok, _ in cs if not ok]
    if args.evidence:
        (args.evidence / "update-cache.json").write_text(json.dumps(
            {n: [{"check": w, "ok": ok, "detail": d} for w, ok, d in cs] for n, cs in results.items()},
            indent=1, default=str))
    print("ALL PASS" if not failed and results else f"FAILED: {failed}")
    sys.exit(1 if failed or not results else 0)


if __name__ == "__main__":
    main()
