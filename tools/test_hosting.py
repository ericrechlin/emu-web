#!/usr/bin/env python3
"""How emu-web behaves on the ways people actually host it. GPL-2.0-or-later.

    python3 tools/test_hosting.py --package DIR [--browsers chromium,firefox]
        [--windows] [--apache] [--alt-rom HP17B.ROM=PATH] [--evidence DIR]

DIR is an extracted release folder (index.html, build/, calculators/,
bundled-roms/, serve.py, serve.ps1, .htaccess ...). Each scenario starts its
own server and a fresh browser context, loads the page, and waits until it
either reaches "ready" (globalThis.__emuwebReady, with a calculator started
by itself) or shows the #coi-help explanation. Pages that should work then
check the HP-71B the page started with the bundled ROM: "Memory Lost" after
a cold start, then 2+3 ENDLINE shows 5 (read through the page's Copy display
button, or straight from its copy callback where an insecure origin has no
Clipboard API). Isolated pages must run the threaded build; plain http from
a LAN address must run the cooperative one. Pages that cannot work (file://,
a forced threaded build in a frame) must show the explanation for the right
reason, with a Retry button, and never loop.

Scenarios:
  headers-localhost   release serve.py on 127.0.0.1 (headers, no service worker)
  static-subdir       python -m http.server, no headers, page in /sub/emu-web/
  https-subdir        https://emu.test:PORT/sub/emu-web/ (self-signed), no headers
  shift-reload        https-subdir, then a cache-bypassing reload (Shift+Reload)
  sw-bypassed-retry   https-subdir with service workers bypassed: cooperative build, then isolated on reload
  sw-blocked          https-subdir in a context that blocks service workers: cooperative build
  lan-http            plain http on this machine's LAN address, no headers: cooperative build
  lan-http-headers    same, served by release serve.py --lan (headers sent): cooperative build
  file                index.html opened from disk (file://)
  framed              the page inside an iframe of another origin (?build=threads must explain)
  windows-ps1         serve.ps1 under Windows PowerShell 5.1 (--windows)
  apache-htaccess     Apache 2 with the release .htaccess (--apache)
  rom-override        a user ROM replaces the bundled one and is remembered
Exit status 0 only if every scenario met its expectation.
"""
import argparse
import glob
import hashlib
import json
import os
import shutil
import signal
import socket
import ssl
import subprocess
import sys

import topbar_controls
import tempfile
import threading
import time
import http.server
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOST_NAME = "emu.test"
KML71_PREFIX = "real71b-"  # any HP-71B faceplate (the default is the Adaptive one)
KEYS = {"+": "Shift+Equal", "\n": "Enter"}


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def lan_address():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))          # TEST-NET: no packet is sent
            ip = s.getsockname()[0]
        except OSError:
            return None
    return None if ip.startswith(("127.", "169.254.")) else ip


def wait_port(host, port, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((host, port), timeout=1):
                return True
        except OSError:
            time.sleep(0.2)
    return False


class Plain(http.server.SimpleHTTPRequestHandler):
    """A static server that sends no isolation headers (like most hosts)."""
    def log_message(self, *a):
        pass


class Server(http.server.ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        # The page reloads itself to become isolated; the browser then drops
        # the transfers that it no longer needs. Anything else is reported.
        if not isinstance(sys.exc_info()[1], (ConnectionError, ssl.SSLEOFError)):
            super().handle_error(request, client_address)


def serve_static(directory, host, port, tls=None):
    handler = lambda *a, **k: Plain(*a, directory=str(directory), **k)
    httpd = Server((host, port), handler)
    if tls:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(*tls)
        httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


class Env:
    def __init__(self, package, work):
        self.package = package.resolve()
        self.work = work
        self.site = work / "site"                     # /sub/emu-web -> package
        (self.site / "sub").mkdir(parents=True)
        (self.site / "sub" / "emu-web").symlink_to(self.package)
        cert, key = work / "cert.pem", work / "key.pem"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
                        "-subj", f"/CN={HOST_NAME}", "-addext", f"subjectAltName=DNS:{HOST_NAME}",
                        "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
        self.tls = (str(cert), str(key))
        self.servers, self.procs = [], []

    def static(self, host="127.0.0.1", tls=False):
        port = free_port()
        self.servers.append(serve_static(self.site, host, port, self.tls if tls else None))
        return port

    def proc(self, args, port, host="127.0.0.1", **kw):
        p = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, **kw)
        self.procs.append(p)
        if not wait_port(host, port):
            raise RuntimeError(f"server did not start: {args}: {p.stderr.read(2000) if p.poll() is not None else ''}")
        return p

    def close(self):
        for s in self.servers:
            s.shutdown()
        for p in self.procs:
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(5)
                except subprocess.TimeoutExpired:
                    p.kill()


class Scenario:
    def __init__(self, browser_name, name, expect):
        self.row = {"browser": browser_name, "scenario": name, "expect": expect, "checks": [], "ok": False}

    def check(self, name, ok, info=""):
        self.row["checks"].append({"check": name, "ok": bool(ok), "info": str(info)[:300]})
        print(f"[{self.row['browser']}/{self.row['scenario']}] {'PASS' if ok else 'FAIL'} {name} {str(info)[:160]}",
              file=sys.stderr)
        return ok


def settle(page, timeout=60):
    """Wait until the page is ready or explains why it cannot start."""
    page.wait_for_function(
        "() => { const h = document.getElementById('coi-help');"
        " return globalThis.__emuwebReady === true || (h && !h.hidden); }", timeout=timeout * 1000)
    if page.evaluate("!document.getElementById('coi-help').hidden"):
        details = page.text_content("#coi-details") or ""
        reason = details.split("\n", 1)[0].replace("reason: ", "")
        return {"state": "help", "reason": reason.split(" ", 1)[0], "details": details,
                "title": page.text_content("#coi-help h2"), "text": page.inner_text("#coi-help")}
    return {"state": "ready", "isolated": page.evaluate("crossOriginIsolated"),
            "coop": page.evaluate("globalThis.__emuwebBuild.coop"),
            "controlled": page.evaluate("!!(navigator.serviceWorker && navigator.serviceWorker.controller)"),
            "url": page.url}


def display(page, settle_s=0.4):
    time.sleep(settle_s)
    if not page.evaluate("isSecureContext"):                 # no Clipboard API: the copy callback itself
        page.evaluate("lastCopied = null; cc('emuStackCopy', null, [], [])")
        for _ in range(60):
            text = page.evaluate("lastCopied")
            if text is not None:
                return text
            time.sleep(0.05)
        return None
    page.evaluate("window.__emuwebPane.show('stackfiles')")
    page.click("#b-copy")
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        st = page.text_content("#status") or ""
        if "copy returned nothing" in st or "clipboard" in st:
            break
        time.sleep(0.05)
    text = page.evaluate("navigator.clipboard.readText()")
    page.evaluate("document.getElementById('status').textContent = ''")
    return text


def wait_display(page, want, timeout=15):
    deadline = time.monotonic() + timeout
    got = None
    while time.monotonic() < deadline:
        got = display(page)
        if got == want:
            return got
    return got


def boot_hp71(sc, page, shots, tag):
    """The page started the HP-71B on its bundled ROM: check the firmware runs."""
    sc.check("started-by-itself", page.input_value("#skin").startswith(KML71_PREFIX), page.input_value("#skin"))
    page.wait_for_function("document.getElementById('status').textContent.endsWith('running')", timeout=60000)
    sc.check("rom-source-bundled", page.get_attribute("#status", "data-rom-source") == "bundled",
             page.get_attribute("#status", "data-rom-source"))
    sc.check("cold-start", wait_display(page, "Memory Lost") == "Memory Lost")
    page.keyboard.press("Escape", delay=70)
    sc.check("ready-prompt", wait_display(page, ">", 8) == ">")
    page.focus("#screen")
    for ch in "2+3\n":
        page.keyboard.press(KEYS.get(ch, ch), delay=70)
        time.sleep(0.12)
    got = wait_display(page, "5", 8)
    if shots:
        page.screenshot(path=str(shots / f"{tag}-hp71.png"))
    return sc.check("firmware-2+3=5", got == "5", repr(got))


def run_scenario(pw_browser, bname, name, url, expect, env, shots, *, ctx_opts=None, before=None, after=None,
                 boot=True, origin=None, coop=False):
    sc = Scenario(bname, name, expect)
    ctx = pw_browser.new_context(viewport={"width": 1100, "height": 900}, **(ctx_opts or {}))
    if bname == "chromium" and origin:
        ctx.grant_permissions(["clipboard-read", "clipboard-write"], origin=origin)
    page = ctx.new_page()
    navs, errors = [], []
    # Document loads of the top page (history.replaceState is not a load).
    page.on("request", lambda r: r.is_navigation_request() and r.frame == page.main_frame and navs.append(r.url))
    page.on("pageerror", lambda e: errors.append(str(e)[:200]))
    try:
        if before:
            before(page)
        page.goto(url, wait_until="domcontentloaded")
        res = settle(page)
        sc.row["result"] = res
        sc.row["navigations"] = len(navs)
        if shots:
            page.screenshot(path=str(shots / f"{bname}-{name}.png"))
        if expect == "ready":
            sc.check("reaches-ready", res["state"] == "ready", res.get("reason") or res.get("url"))
            if res["state"] == "ready":
                want_coop = coop
                sc.check("build", res["coop"] == want_coop and res["isolated"] != want_coop,
                         f"coop={res['coop']} isolated={res['isolated']}")
                sc.check("url-clean", "coi=" not in res["url"], res["url"])
                if boot:
                    boot_hp71(sc, page, shots, f"{bname}-{name}")
        else:
            reasons = expect if isinstance(expect, (list, tuple)) else [expect]
            sc.check("explains", res["state"] == "help", res.get("title"))
            if res["state"] == "help":
                sc.check("reason", res["reason"] in reasons, f"{res['reason']} (expected {reasons})")
                sc.check("retry-button", page.is_visible("#coi-retry"))
                sc.check("bounded-reloads", len(navs) <= 3, f"{len(navs)} navigations")
        if after:
            after(sc, page, res)
    except Exception as e:                                   # a hang or crash is a failure, recorded
        sc.check("no-exception", False, repr(e))
    finally:
        sc.row["page_errors"] = errors
        sc.row["ok"] = all(c["ok"] for c in sc.row["checks"]) and bool(sc.row["checks"])
        ctx.close()
    return sc.row


def main():
    from playwright.sync_api import sync_playwright

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--package", type=Path, required=True)
    ap.add_argument("--browsers", default="chromium,firefox")
    ap.add_argument("--windows", action="store_true", help="also run serve.ps1 under Windows PowerShell (WSL)")
    ap.add_argument("--apache", action="store_true", help="also serve through Apache 2 with .htaccess")
    ap.add_argument("--alt-rom", help="NAME=PATH: a different valid ROM to upload over the bundled NAME (Emu42)")
    ap.add_argument("--only", help="comma-separated scenario names")
    ap.add_argument("--evidence", type=Path)
    a = ap.parse_args()
    pkg = a.package.resolve()
    if not (pkg / "index.html").is_file() or not (pkg / "bundled-roms").is_dir():
        sys.exit(f"{pkg} is not an extracted release folder")
    shots = None
    if a.evidence:
        shots = a.evidence.resolve()
        shots.mkdir(parents=True, exist_ok=True)
    only = set(a.only.split(",")) if a.only else None
    want = lambda n: only is None or n in only
    work = Path(tempfile.mkdtemp(prefix="emu-web-hosting-"))
    env = Env(pkg, work)
    rows = []
    lan = lan_address()
    try:
        with sync_playwright() as pw:
            for bname in a.browsers.split(","):
                if bname == "chromium":
                    cands = sorted(glob.glob(str(Path.home() / ".cache/ms-playwright/chromium-*/chrome-linux*/chrome")))
                    browser = pw.chromium.launch(executable_path=os.environ.get("EMU_WEB_CHROMIUM") or (cands[-1] if cands else None),
                                                 args=[f"--host-resolver-rules=MAP {HOST_NAME} 127.0.0.1",
                                                       "--ignore-certificate-errors"])
                else:
                    ff = sorted(glob.glob(str(Path.home() / ".cache/ms-playwright/firefox-*/firefox/firefox")))
                    browser = pw.firefox.launch(executable_path=os.environ.get("EMU_WEB_FIREFOX") or (ff[-1] if ff else None),
                                                firefox_user_prefs={
                        "network.dns.localDomains": HOST_NAME,
                        "devtools.serviceWorkers.testing.enabled": True,   # SW despite the self-signed cert
                        "dom.events.asyncClipboard.readText": True,
                        "dom.events.testing.asyncClipboard": True,
                    })
                https_opts = {"ignore_https_errors": True}
                run = lambda *args, **kw: rows.append(run_scenario(browser, bname, *args, env=env, shots=shots, **kw))

                if want("headers-localhost"):
                    port = free_port()
                    env.proc([sys.executable, str(pkg / "serve.py"), str(port), "--no-browser"], port)
                    base = f"http://127.0.0.1:{port}"
                    def no_reload(sc, page, res):
                        sc.check("no-service-worker-reload", sc.row["navigations"] == 1, sc.row["navigations"])
                    run("headers-localhost", f"{base}/?emu=emu71", "ready", origin=base, after=no_reload)

                if want("static-subdir"):
                    port = env.static()
                    base = f"http://127.0.0.1:{port}"
                    run("static-subdir", f"{base}/sub/emu-web/?emu=emu71", "ready", origin=base)

                https_port = env.static(tls=True)
                hbase = f"https://{HOST_NAME}:{https_port}"
                hurl = f"{hbase}/sub/emu-web/?emu=emu71"
                if want("https-subdir"):
                    run("https-subdir", hurl, "ready", origin=hbase, ctx_opts=https_opts)

                if want("shift-reload") and bname == "chromium":
                    def shift_reload(sc, page, res):
                        cdp = page.context.new_cdp_session(page)
                        cdp.send("Page.reload", {"ignoreCache": True})
                        page.wait_for_load_state("domcontentloaded")
                        r2 = settle(page)
                        sc.check("recovers-after-shift-reload", r2["state"] == "ready" and r2["isolated"], r2)
                    run("shift-reload", hurl, "ready", origin=hbase, ctx_opts=https_opts, boot=False, after=shift_reload)

                if want("sw-bypassed-retry") and bname == "chromium":
                    state = {}
                    def bypass(page):
                        state["cdp"] = page.context.new_cdp_session(page)
                        state["cdp"].send("Network.enable")
                        state["cdp"].send("Network.setBypassServiceWorker", {"bypass": True})
                    def reload_isolated(sc, page, res):
                        state["cdp"].send("Network.setBypassServiceWorker", {"bypass": False})
                        page.reload(wait_until="domcontentloaded")
                        r2 = settle(page)
                        sc.check("isolated-once-the-worker-runs", r2["state"] == "ready" and r2["isolated"]
                                 and not r2["coop"], r2)
                    # The worker cannot take over: the page runs the cooperative build at once.
                    run("sw-bypassed-retry", hurl, "ready", origin=hbase, coop=True,
                        ctx_opts=https_opts, before=bypass, after=reload_isolated)

                if want("sw-blocked"):
                    run("sw-blocked", hurl, "ready", origin=hbase, coop=True,
                        ctx_opts={**https_opts, "service_workers": "block"})

                if lan and want("lan-http"):
                    port = env.static(host=lan)
                    def asset_cache(sc, page, res):
                        kind = page.evaluate("globalThis.__emuwebAssets.kind")
                        sc.check("asset-cache-indexeddb", kind == "indexeddb", kind)
                    run("lan-http", f"http://{lan}:{port}/sub/emu-web/?emu=emu71", "ready", after=asset_cache, coop=True)
                if lan and want("lan-http-headers"):
                    port = free_port()
                    env.proc([sys.executable, str(pkg / "serve.py"), str(port), "--lan", "--no-browser"], port, host=lan)
                    run("lan-http-headers", f"http://{lan}:{port}/?emu=emu71", "ready", coop=True)

                if want("file"):
                    def names_launchers(sc, page, res):
                        t = res.get("text", "")
                        sc.check("names-launchers", "start-windows.cmd" in t and "serve.py" in t)
                    run("file", (pkg / "index.html").as_uri() + "?emu=emu71", "file", after=names_launchers)

                if want("framed"):
                    outer = work / "outer"
                    outer.mkdir(exist_ok=True)
                    oport = free_port()
                    (outer / "index.html").write_text(
                        f'<!doctype html><iframe src="{hurl}&build=threads" width="1000" height="800"></iframe>')
                    env.servers.append(serve_static(outer, "127.0.0.1", oport))
                    sc = Scenario(bname, "framed", "framed")
                    ctx = browser.new_context(**https_opts)
                    page = ctx.new_page()
                    try:
                        page.goto(f"http://127.0.0.1:{oport}/", wait_until="domcontentloaded")
                        frame = page.wait_for_selector("iframe", timeout=20000).content_frame()
                        frame.wait_for_load_state("domcontentloaded")
                        sc.row["frame_url"] = frame.url
                        frame.wait_for_function("!document.getElementById('coi-help').hidden", timeout=60000)
                        details = frame.text_content("#coi-details") or ""
                        sc.check("explains-framed", details.startswith("reason: framed"), details.split("\n", 1)[0])
                        sc.check("open-in-tab-link", frame.is_visible("#coi-help a[target=_blank]"))
                        if shots:
                            page.screenshot(path=str(shots / f"{bname}-framed.png"))
                    except Exception as e:
                        sc.check("no-exception", False, repr(e))
                    sc.row["ok"] = all(c["ok"] for c in sc.row["checks"])
                    rows.append(sc.row)
                    ctx.close()

                if a.windows and want("windows-ps1") and bname == "chromium":
                    # The script picks the first free port from 8765 and prints its URL.
                    winpath = subprocess.run(["wslpath", "-w", str(pkg / "serve.ps1")], capture_output=True,
                                             text=True, check=True).stdout.strip()
                    ps = subprocess.Popen(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                           winpath, "-Port", "8765", "-NoBrowser"],
                                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
                    env.procs.append(ps)
                    line = ps.stdout.readline()
                    base = line.split("running at ", 1)[-1].split()[0].rstrip("/") if "running at" in line else None
                    if not base or not wait_port("127.0.0.1", int(base.rsplit(":", 1)[1])):
                        raise RuntimeError(f"serve.ps1 did not start: {line!r}")
                    run("windows-ps1", f"{base}/?emu=emu71", "ready", origin=base)

                if a.apache and want("apache-htaccess") and bname == "chromium":
                    port = free_port()
                    conf = work / "apache.conf"
                    mods = "/usr/lib/apache2/modules"
                    conf.write_text("\n".join([
                        f"ServerRoot {work}", f"Listen 127.0.0.1:{port}", "ServerName localhost",
                        f"PidFile {work}/apache.pid", f"ErrorLog {work}/apache-error.log",
                        f"LoadModule mpm_event_module {mods}/mod_mpm_event.so",
                        f"LoadModule authz_core_module {mods}/mod_authz_core.so",
                        f"LoadModule mime_module {mods}/mod_mime.so",
                        f"LoadModule headers_module {mods}/mod_headers.so",
                        f"LoadModule dir_module {mods}/mod_dir.so",
                        "TypesConfig /etc/mime.types", "DirectoryIndex index.html",
                        f"DocumentRoot {env.site}",
                        f'<Directory "{env.site}">', "  Options FollowSymLinks", "  AllowOverride All",
                        "  Require all granted", "</Directory>", ""]))
                    env.proc(["apache2", "-f", str(conf), "-DFOREGROUND"], port)
                    base = f"http://127.0.0.1:{port}"
                    def headers_only(sc, page, res):
                        sc.check("isolated-by-htaccess-headers", sc.row["navigations"] == 1 and not res.get("controlled"),
                                 f"navigations={sc.row['navigations']} controlled={res.get('controlled')}")
                    run("apache-htaccess", f"{base}/sub/emu-web/?emu=emu71", "ready", origin=base, after=headers_only)

                if a.alt_rom and want("rom-override") and bname == "chromium":
                    name, path = a.alt_rom.split("=", 1)
                    alt = Path(path).read_bytes()
                    up = work / "upload"
                    up.mkdir(exist_ok=True)
                    (up / name).write_bytes(alt)
                    alt_sha = hashlib.sha256(alt).hexdigest()
                    index, = (pkg / "bundled-roms" / "emu42").glob("*index.json")
                    bundled = json.loads(index.read_text())["roms"][name]
                    port = env.static()
                    base = f"http://127.0.0.1:{port}"
                    url = f"{base}/sub/emu-web/?emu=emu42"
                    sc = Scenario(bname, "rom-override", "user ROM wins and persists")
                    ctx = browser.new_context()
                    page = ctx.new_page()
                    fs_sha = ("async (p) => { const b = Module.FS.readFile(p);"
                              " const d = await crypto.subtle.digest('SHA-256', b);"
                              " return [...new Uint8Array(d)].map(x => x.toString(16).padStart(2, '0')).join(''); }")
                    try:
                        page.goto(url, wait_until="domcontentloaded")
                        settle(page)
                        page.select_option("#calc", "17B")
                        kml = page.input_value("#skin")
                        sc.check("bundled-first", True, kml)
                        page.wait_for_function("document.getElementById('status').textContent.endsWith('running')", timeout=60000)
                        sc.check("bundled-used", page.get_attribute("#status", "data-rom-source") == "bundled")
                        sc.check("bundled-bytes", page.evaluate(fs_sha, f"/assets/calculators/{name}") == bundled["sha256"])
                        page.set_input_files("#f-rom", str(up / name))
                        page.wait_for_function("document.getElementById('status').textContent.startsWith('ROM ')", timeout=10000)
                        sc.check("upload-stored", "stored" in page.text_content("#status"), page.text_content("#status"))
                        sc.check("user-bytes-in-place", page.evaluate(fs_sha, f"/assets/calculators/{name}") == alt_sha)
                        page.reload(wait_until="domcontentloaded")
                        settle(page)
                        page.select_option("#calc", "17B")
                        label = page.evaluate(f"[...document.querySelectorAll('#skin option')].find(o => o.value === {json.dumps(kml)}).textContent")
                        sc.check("label-your-rom", "your ROM" in label, label)
                        topbar_controls.click(page, "#b-new")
                        page.click("#confirm-ok")
                        page.wait_for_function("document.getElementById('status').textContent.endsWith('running')", timeout=60000)
                        sc.check("user-rom-after-reload", page.get_attribute("#status", "data-rom-source") == "user")
                        sc.check("user-bytes-after-reload", page.evaluate(fs_sha, f"/assets/calculators/{name}") == alt_sha)
                        if shots:
                            page.screenshot(path=str(shots / f"{bname}-rom-override.png"))
                    except Exception as e:
                        sc.check("no-exception", False, repr(e))
                    sc.row.update(alt_sha256=alt_sha, bundled_sha256=bundled["sha256"])
                    sc.row["ok"] = all(c["ok"] for c in sc.row["checks"])
                    rows.append(sc.row)
                    ctx.close()
                browser.close()
    finally:
        env.close()
        shutil.rmtree(work, ignore_errors=True)
    report = {"package": str(pkg), "lan_address": lan, "rows": rows,
              "passed": sum(r["ok"] for r in rows), "total": len(rows)}
    print(json.dumps(report, indent=1))
    if shots:
        (shots / "results.json").write_text(json.dumps(report, indent=1) + "\n")
    return 0 if rows and all(r["ok"] for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
