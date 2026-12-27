#!/usr/bin/env python3
"""What the page shows while a calculator loads over a slow line (1 Mbit/s,
200 ms), and when a file does not come. GPL-2.0-or-later.

    python3 tools/test_loading.py --web FOLDER      the site (web/ or a release)
    python3 tools/test_loading.py --lite FOLDER     the Lite pages

The files come from a server of its own with that delay and speed, so that
workers and service workers are slowed down as well. The check fails when the
ring is missing, comes in the first 0.3 seconds, stays after the calculator is
there, or when a failure, or a file that stands still, leaves the page without a
message and Try again. A connection that breaks by itself while a file stands
still is checked as a failure, and the case is repeated.
"""
import argparse
import functools
import gzip
import http.server
import re
import select
import socket
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

RATE, LATENCY = 125000, .2
WAIT = 90000
STATE = """() => {
  const seen = e => !!e && getComputedStyle(e).display !== 'none' && getComputedStyle(e).visibility !== 'hidden';
  const failed = document.getElementById('face-failed'), ring = document.getElementById('face-loading');
  return { ring: seen(ring), failed: seen(failed) ? failed.querySelector('p').textContent : '',
    buttons: seen(failed) ? [...failed.querySelectorAll('button')].filter(seen).map(b => b.textContent) : [] };
}"""
RECORD = """
  new MutationObserver((_, watch) => {
    const loading = document.getElementById('face-loading');
    if (!loading) return;
    watch.disconnect();
    const began = performance.now(), seen = globalThis.ringSeen = [];
    seen.began = began;
    (function look() {
      const on = getComputedStyle(loading).display !== 'none' && getComputedStyle(loading).visibility !== 'hidden';
      if (seen.at(-1)?.on !== on) seen.push({ on, at: performance.now() - began });
      requestAnimationFrame(look);
    })();
  }).observe(document, { childList: true, subtree: true });
"""


class SlowServer(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, folder, rate=RATE):
        self.rate = rate
        self.lock, self.free, self.packed = threading.Lock(), 0.0, {}
        self.asked, self.crawl = [], None   # crawl: which file comes steadily, but in how many seconds
        self.refuse = self.cut = self.stall = self.resumed = None   # stall: which file, after how many bytes, seconds
        self.refusal = 503
        self.sent = self.done = None   # of the stalled file: "whole" or why not, and when
        super().__init__(("127.0.0.1", 0), functools.partial(SlowHandler, directory=str(folder)))
        threading.Thread(target=self.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server_port}/"

    def wait(self, size):
        with self.lock:
            now = time.monotonic()
            self.free = max(now, self.free) + size / self.rate
            delay = self.free - now
        time.sleep(delay)


class SlowHandler(http.server.SimpleHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map,
                      ".js": "text/javascript", ".wasm": "application/wasm"}

    def log_message(self, *args):
        pass

    def do_GET(self):
        server, path = self.server, Path(self.translate_path(self.path))
        if self.path.startswith("/build/") and not path.exists():   # the source tree keeps them beside web/
            path = Path(self.directory).parent / self.path[1:].split("?")[0]
        path = path / "index.html" if path.is_dir() else path
        server.asked.append(self.path)
        time.sleep(LATENCY)
        refused = server.refuse and re.search(server.refuse, self.path)
        if refused or not path.is_file():
            self.send_response(server.refusal if refused else 404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = server.packed.setdefault(path, None) or gzip.compress(path.read_bytes(), 6)
        server.packed[path] = body
        self.send_response(200)
        for name, value in (("Content-Type", self.guess_type(str(path))), ("Content-Encoding", "gzip"),
                            ("Content-Length", str(len(body))), ("Cache-Control", "no-cache"),
                            ("Cross-Origin-Opener-Policy", "same-origin"),
                            ("Cross-Origin-Embedder-Policy", "require-corp")):
            self.send_header(name, value)
        self.end_headers()
        if server.cut and re.search(server.cut, self.path):
            body = body[:len(body) // 2]
            self.close_connection = True
        stalled = False
        try:
            if server.stall and re.search(server.stall[0], self.path):   # once: a worker may ask for the file again
                stalled = True
                (at, seconds), server.stall = server.stall[1:], None
                self.wfile.write(body[:at])
                time.sleep(seconds)
                server.resumed, body = time.monotonic(), body[at:]
                # The first write to a connection that the other side has closed still succeeds.
                if select.select([self.connection], [], [], 0)[0] and not self.connection.recv(1, socket.MSG_PEEK):
                    raise ConnectionAbortedError("closed by the browser")
            pause = server.crawl[1] / (len(body) / 1024) if server.crawl and re.search(server.crawl[0], self.path) else 0
            for at in range(0, len(body) if pause else 0, 1024):
                time.sleep(pause)
                self.wfile.write(body[at:at + 1024])
            for at in range(len(body) if pause else 0, len(body), 4096):
                server.wait(len(body[at:at + 4096]))
                self.wfile.write(body[at:at + 4096])
            if stalled:
                server.sent, server.done = "whole", time.monotonic()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError) as error:
            if stalled:
                server.sent, server.done = str(error) or type(error).__name__, time.monotonic()


def fresh(browser, **options):
    page = browser.new_context(viewport={"width": 1100, "height": 800}, **options).new_page()
    page.set_default_timeout(WAIT)
    page.errors = []
    page.on("pageerror", lambda error: page.errors.append(str(error)))
    page.lost = []   # (path, why): requests that failed in the browser
    page.on("requestfailed", lambda request: page.lost.append((urlsplit(request.url).path, request.failure)))
    page.add_init_script(RECORD)
    return page


def picture(page, folder, name):
    if folder:
        folder.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=folder / f"{name}.png")


def check_start(page, name):
    """The ring waited 0.3 seconds, turned, and went with the first picture."""
    seen = page.evaluate("ringSeen")
    on = [entry for entry in seen if entry["on"]]
    assert on and not seen[-1]["on"], (name, seen)
    assert on[0]["at"] >= 250, (name, "the ring came at once", seen)
    assert len(on) == 1, (name, "the ring blinked", seen)
    assert not page.errors, (name, page.errors)
    print(f"PASS {name}: ring from {on[0]['at'] / 1000:.1f} to {seen[-1]['at'] / 1000:.1f} s", flush=True)


def check_failure(page, name, text, buttons, folder):
    page.wait_for_function("() => { const f = document.getElementById('face-failed'); return f && !f.hidden; }")
    page.wait_for_timeout(400)
    state = page.evaluate(STATE)
    picture(page, folder, name)
    assert re.search(text, state["failed"]) and not state["ring"], (name, state)
    assert state["buttons"] == buttons, (name, state)
    box = page.locator("#face-failed").bounding_box()
    assert box["x"] >= 0 and box["y"] >= 0 and box["x"] + box["width"] <= page.viewport_size["width"], (name, box)
    print(f"PASS {name}: {state['failed']}", flush=True)


READY = "() => globalThis.__emuwebReady && C.docAvail() && !document.getElementById('face-frame').hasAttribute('data-loading')"
AGAIN, BOTH = ["Try again"], ["Try again", "Dismiss"]


def change(page, name, action, done, folder):
    """A change that downloads: ring over the old calculator, no ring after it."""
    page.evaluate("ringSeen.length = 0")
    page.evaluate(action)
    page.wait_for_function("() => document.querySelector('#face-loading:not([hidden])') &&"
                           " getComputedStyle(document.getElementById('face-loading')).visibility === 'visible'")
    picture(page, folder, name)
    assert page.evaluate("C.docAvail()"), (name, "the old calculator went before the new one was there")
    page.wait_for_function(f"() => {done} && document.getElementById('face-loading').hidden")
    page.wait_for_timeout(400)
    check_start(page, name)


def pick(picker):
    return f"""() => {{ const calc = document.getElementById('calc'); calc.value = '{picker}';
      if (calc.value !== '{picker}') throw new Error('not in the list: {picker}');
      calc.dispatchEvent(new Event('change', {{ bubbles: true }})); }}"""


def running(model):
    return f"currentModel?.modelId === '{model}' && C.docAvail()"


def site(browser, server, folder):
    page = fresh(browser)
    page.goto(server.base + "#48GX")
    page.wait_for_function(READY)
    page.wait_for_timeout(400)
    check_start(page, "site-start")
    change(page, "site-family", pick("emu42/42S"), running("42S"), folder)
    change(page, "site-model", pick("emu42/17BII"), running("17BII"), folder)
    other = page.evaluate("""() => {
      const size = e => e.deps.reduce((sum, name) => sum + (assetIndex[name]?.bytes || 0), 0);
      return catalog.filter(e => e.modelId === '17BII' && e.kml !== currentModel.kml && e.ram === currentModel.ram &&
        size(e) > 150000).sort((a, b) => size(a) - size(b))[0].kml; }""")
    change(page, "site-faceplate", f"() => {{ selectKml('{other}'); }}", f"currentModel.kml === '{other}'", folder)

    # A model that does not come: the old one goes on, Try again gets it.
    server.refuse = r"real27s.*\.face"
    page.evaluate(pick("emu42/27S"))
    check_failure(page, "site-model-fails", r"\.face could not be loaded \(HTTP 503\)", BOTH, folder)
    assert page.evaluate(running("17BII")), "the running calculator went with a failed change"
    server.refuse = None
    page.locator("#face-failed button").first.click()
    page.wait_for_function("() => " + running("27S"))
    assert page.locator("#face-failed").is_hidden()

    # Another family's emulator does not come; Dismiss, by keyboard, returns.
    server.refuse = r"emu71.*\.wasm"
    page.evaluate(pick("emu71/71B"))
    check_failure(page, "site-family-fails", r"^Could not switch to 71B: the emulator could not be loaded \(HTTP 503\)", BOTH, folder)
    server.refuse = None
    page.locator("#face-failed button").last.press("Enter")
    assert page.locator("#face-failed").is_hidden() and page.evaluate(running("27S"))
    assert page.evaluate("document.getElementById('calc').value") == "emu42/27S"
    assert not page.errors, page.errors
    page.context.close()


def check(name, good, detail=""):
    assert good, (name, detail)
    print(f"PASS {name}", flush=True)


MESSAGE = """() => [document.getElementById('page-failed'), document.getElementById('face-failed')]
  .filter(box => box && !box.hidden).map(box => box.innerText).join()"""
WHERE = """() => ({state: document.readyState, elements: document.getElementsByTagName('*').length, body: !!document.body,
  sheet: !!document.querySelector('link[rel="stylesheet"]')?.sheet, script: typeof faceFailed, end: !!document.getElementById('page-end'),
  shown: document.body?.innerText.slice(0, 200), finished: performance.getEntriesByType('resource').map(e => e.name.split('/').pop())})"""
RING = """() => { const ring = document.getElementById('face-loading');
  return !!ring && getComputedStyle(ring).display !== 'none' && getComputedStyle(ring).visibility !== 'hidden'; }"""
# The ring stays hidden for its first 0.3 seconds. Before the page's first frame Firefox calls it visible
# all the same, so it turns only when it has been there in every frame for half a second.
TURNS = """() => { const last = globalThis.ringSeen?.at(-1);
  return !!last?.on && performance.now() - ringSeen.began - last.at > 500; }"""


HASH = "#48GX"
RUNS = READY


def slow_pages(browser, folder):
    """A line that is only slow, and pages that stop for a while and go on, all at once: 3500 bytes
    end before the script beside the ring, 9000 behind it."""
    began, pages = time.monotonic(), []
    for name, rate, stall in (('slow line', 5000, None), ('early stop', 125000, 3500), ('later stop', 125000, 9000)):
        server = SlowServer(folder, rate)
        if stall:
            server.stall = (r'^/(index\.html)?$', stall, 24 if stall == 3500 else 28)
        page = fresh(browser)
        page.goto(server.base + "#48GX", wait_until='commit')
        pages.append((name, server, page))
    for name, server, page in pages[1:]:
        page.wait_for_function(f"() => ({MESSAGE})().includes('the connection was interrupted')")
        early = page.locator('#page-failed').count()
        check(f'{name}: the message comes while it stands', server.resumed is None and early == (name == 'early stop') and
              not page.evaluate(RING), (server.resumed, early))
        page.wait_for_function(f"() => !({MESSAGE})() && ({RING})()")
        took = time.monotonic() - server.resumed
        check(f'{name}: it goes when the page goes on, and the ring turns', took < 4, took)
    page = pages[0][2]
    while time.monotonic() - began < 45:
        page.wait_for_timeout(500)
        if page.evaluate(MESSAGE):
            break
    check('slow line: the ring, no message', not page.evaluate(MESSAGE) and page.evaluate(RING), page.evaluate(MESSAGE))
    page.context.close()
    for name, server, page in pages[1:]:
        page.wait_for_function(READY)
        page.wait_for_timeout(400)
        check(f'{name}: then the calculator, without a message', not page.evaluate(MESSAGE) and not page.evaluate(RING))
        page.evaluate('ringSeen.length = 0')
        page.evaluate(pick("emu42/42S"))
        page.wait_for_function('() => ringSeen.some(entry => entry.on)')
        check(f'{name}: the ring turns at the next change', True)
        page.context.close()


def retry_input(browser, folder, pictures):
    """Retry must save the calculator as it stands when Try again is pressed."""
    server = SlowServer(folder, 5000000)
    page = fresh(browser)
    page.goto(server.base + "#17BII")
    page.wait_for_function(READY)

    def display():
        page.wait_for_function("Mod._emuIsAsleep()")
        return page.evaluate("""async () => {
          await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
          const {x, y, width, height} = lcdMatrix;
          const image = document.createElement("canvas");
          image.width = width;
          image.height = height;
          image.getContext("2d").drawImage(canvas, x, y, width, height, 0, 0, width, height);
          return image.toDataURL();
        }""")

    # Keep the idle save out of the way. Only a switch can save the number.
    page.wait_for_function("!regularSave.running")
    page.evaluate("regularSave.running = true")
    page.focus("#screen")
    for key in ("F2", "Delete", "5", "="):
        page.keyboard.press(key, delay=120)
    first = display()
    server.refuse = r"real27s.*\.face"
    page.select_option("#calc", "emu42/27S")
    check_failure(page, "retry-27s", r"\.face could not be loaded \(HTTP 503\)", BOTH, pictures)
    server.refuse = None
    page.focus("#screen")
    for key in ("Delete", "7", "="):
        page.keyboard.press(key, delay=120)
    saved = display()
    check("17BII accepts 7 while the failure is visible", saved != first)
    picture(page, pictures, "retry-7")

    held = []
    page.route(re.compile(r"real27s.*\.face"), lambda route: held.append(route))
    page.locator("#face-failed button").first.click()
    page.wait_for_function(RING)
    deadline = time.monotonic() + 30
    while not held and time.monotonic() < deadline and not page.errors:
        page.wait_for_timeout(50)
    assert held and page.evaluate(running("17BII")), "the retry did not reach the 27S download"
    page.keyboard.down("8")
    accepted = page.evaluate("heldKeys.size")
    page.keyboard.up("8")
    for route in held:
        route.continue_()
    page.wait_for_function("() => " + running("27S"))
    page.select_option("#calc", "emu42/17BII")
    page.wait_for_function("() => " + running("17BII"))
    returned = display()
    picture(page, pictures, "retry-return")
    print("Retry accepted a late key:", bool(accepted), "returned to 7:", returned == saved, flush=True)
    check("the retry protected the outgoing 17BII and saved its 7", not accepted and returned == saved)
    assert not page.errors, page.errors
    page.context.close()


def late(browser, folder):
    """The answer to a choice that another one has replaced: no message, no ring."""
    server = SlowServer(folder, 5000000)
    page = fresh(browser)
    page.goto(server.base + "#17BII", wait_until="commit")
    page.wait_for_function(READY)
    held = []

    def under_way():
        page.wait_for_function(RING)
        until = time.monotonic() + 30
        while not held and time.monotonic() < until:
            page.wait_for_timeout(50)

    def answer(name):
        check(f"{name}: no ring once the choice is made", page.locator("#face-loading").is_hidden())
        check(f"{name}: something was under way", len(held) > 0)
        for route in held:
            route.fulfill(status=503, body="")
        page.wait_for_timeout(700)
        check(f"{name}: the late failure says nothing", not page.evaluate(MESSAGE), page.evaluate(MESSAGE))
        page.unroute_all()
        held.clear()

    page.route(re.compile(r"real27s.*\.face"), lambda route: held.append(route))
    page.evaluate(pick("emu42/27S"))
    under_way()
    page.evaluate(pick("emu42/42S"))
    page.wait_for_function("() => " + running("42S"))
    page.wait_for_timeout(300)
    answer("one model, then another")

    page.route(re.compile(r"real27s.*\.face"), lambda route: held.append(route))
    page.evaluate(pick("emu42/27S"))
    under_way()
    page.evaluate("() => { selectKml(currentModel.kml); }")
    page.wait_for_timeout(300)
    answer("another model, then back")
    check("late: the calculator is still there", page.evaluate(running("42S")))
    check("late: no page errors", not page.errors, page.errors)
    page.context.close()


def starts(browser, server, folder):
    """Each file whose absence stops the start."""
    for name, pattern, text in (
            ("site-script", r"/app\.js", r"app\.js could not be loaded"),
            ("site-engine", r"emu48.*\.wasm", r"the emulator could not be loaded \(HTTP 503\)"),
            ("site-glue", r"/emu48[^/]*\.js", r"the emulator could not be loaded"),
            ("site-face", r"48gx.*\.face", r"\.face could not be loaded \(HTTP 503\)"),
            ("site-rom", r"/rom\.48g", r"ROM rom\.48g could not be loaded \(HTTP 503\)")):
        page = fresh(browser)
        server.refuse = pattern
        page.goto(server.base + "#48GX", wait_until="commit")
        check_failure(page, name, text, AGAIN, folder)
        if name in ("site-script", "site-rom"):
            server.refuse = None
            page.locator("#face-failed button").first.click()
            page.wait_for_function(READY)
            assert page.locator("#face-failed").is_hidden(), name
            print(f"PASS {name}: Try again starts the calculator", flush=True)
        page.context.close()
    server.refuse, server.cut = None, r"^/(index\.html)?$"
    page = fresh(browser)
    page.goto(server.base + "#48GX", wait_until="commit")
    # It breaks off before the stylesheet has come: Chromium then runs none of the scripts behind that.
    box = page.locator("#page-failed, #face-failed:not([hidden])")
    try:
        box.wait_for()
    except Exception:
        raise AssertionError(("site-cut: no message", page.evaluate(WHERE)))
    picture(page, folder, "site-cut")
    assert "the connection was interrupted" in box.inner_text(), box.inner_text()
    assert page.locator("#face-loading").is_hidden(), "the ring still turns"
    server.cut = None
    box.locator("button", has_text="Try again").click()
    page.wait_for_function(READY)
    assert box.count() == 0, "the message stayed"
    print("PASS site-cut: the message, and Try again starts the calculator", flush=True)
    page.context.close()


REPEATS = 2   # of a case whose connection broke by itself
STANDS = 75   # seconds a file stands still; the page may turn its ring for 60


def every_file(browser, folder, output):
    """Everything the page asks for before the first picture, each missing, cut in the middle and standing
    still: the calculator comes, or a message with Try again in place of the ring; and a file that comes
    late after all takes the message back. Prints what is shown and after how many seconds.
    The browser may lose the connection of a file that stands still, e.g. when the network changes. Then
    nothing can come late: the message stays, and the case is repeated."""
    problems = []

    def check(name, good, detail=''):
        print(f"{'PASS' if good else 'FAIL'} {name}" + ('' if good else f': {detail}'), flush=True)
        if not good:
            problems.append(name)

    first = SlowServer(folder, 5000000)
    page = fresh(browser)
    page.goto(first.base + HASH, wait_until='commit')
    page.wait_for_function(RUNS)
    page.context.close()
    asked = list(dict.fromkeys(path.split('?')[0] for path in first.asked))
    check(f'files: the page asks for {len(asked)} before the first picture', len(asked) > 5, asked)

    def half_runs(path, how):
        """Firefox runs the half of a cut script; Chromium throws it away."""
        return how == 'cut' and path.endswith('.js') and browser.browser_type.name == 'firefox'

    def group(cases):
        """[(name, server, page, opened, ends)], all at the same time; then what each shows first."""
        waiting, shown = [], {}
        for name, path, how in cases:
            server = SlowServer(folder, 5000000)
            pattern = rf'^{re.escape(path)}(\?|$)'
            if how == 'missing':
                server.refuse = pattern
            elif how == 'cut':
                server.cut = pattern
            else:
                server.stall = (pattern, 3500 if path == '/' else 0, STANDS)
                if how == 'still, page cut':
                    server.cut = r'^/$'
            page = fresh(browser)
            page.context.expect_page_errors = half_runs(path, how)
            page.goto(server.base + HASH, wait_until='commit')
            waiting.append((name, server, page, time.monotonic()))
        pages, until = list(waiting), time.monotonic() + 100
        while waiting and time.monotonic() < until:
            for case in list(waiting):
                name, server, page, opened = case
                message = page.evaluate(MESSAGE)
                if message or page.evaluate(RUNS):
                    shown[name] = (' '.join(message.split()) or 'the calculator', time.monotonic() - opened, server.resumed)
                    waiting.remove(case)
            time.sleep(.25)
        for name, server, page, opened in waiting:
            check(f'{name}: a message or the calculator', False, page.evaluate(WHERE))
        return [(name, server, page) for name, server, page, _ in pages if name in shown], shown

    def lost(page, path):
        return next((why for name, why in page.lost if name == path), None)

    def replaced(page):
        """Firefox puts its own error page, with its own button, in place of a page whose connection broke."""
        return page.evaluate("() => document.documentURI.startsWith('about:neterror')")

    def after_late(server, page, path):
        """The file came late: True when the calculator is there, None when the connection had broken
        and the page says so. It can also go on without the file, or ask for it again by itself.
        A file that the server has sent whole counts as come, whatever the browser says."""
        limit = time.monotonic() + STANDS + 90
        while time.monotonic() < (min(server.done + 60, limit) if server.done else limit):
            if page.evaluate(f"() => ({RUNS})() && !({MESSAGE})() && !({RING})()"):
                return True
            text = page.evaluate(MESSAGE)
            broken = server.sent not in (None, 'whole') and lost(page, path)
            if broken and path == '/' and replaced(page):
                return None
            if broken and 'Try again' in text and 'unusually long' not in text and not page.evaluate(RING):
                return None
            page.wait_for_timeout(200)
        return False

    repeated = []
    for how in ('missing', 'cut', 'still'):
        # The page itself missing is the server's answer; no script of ours is there to show anything.
        cases = [(f'{how} {path}', path, how) for path in asked if (how, path) != ('missing', '/')]
        if how == 'still':
            cases.append(('still /style.css, page cut', '/style.css', 'still, page cut'))
        todo, broken = [cases[start:start + 8] for start in range(0, len(cases), 8)], {}
        for batch in todo:   # grows by the cases to repeat
            paths, again = {name: path for name, path, _ in batch}, []
            pages, shown = group(batch)
            for name, server, page in pages:
                text, seconds, resumed = shown[name]
                message = text != 'the calculator'
                if message:
                    page.wait_for_timeout(100)
                # Only the message that something is missing takes the ring's place.
                right = page.evaluate(RING) == ('unusually long' in text) or 'style.css' in name
                check(f'{name}: {text} ({seconds:.0f} s)', not message or 'Try again' in text and right, text)
                check(f'{name}: no ROM file is asked for that the site has', 'needs ROM file' not in text, text)
                check(f'{name}: words for the user', not re.search(r'JSON|not defined|undeclared|SyntaxError', text), text)
                if half_runs(paths[name], how) and re.search(r'/(app|sha256)\.js$', paths[name]):
                    check(f'{name}: a half script is noticed at once', 'connection was interrupted' in text and seconds < 20, (text, seconds))
                if how == 'still':
                    check(f'{name}: while it stands', resumed is None, resumed)
            for name, server, page in pages:
                if shown[name][0] != 'the calculator' and how == 'still' and not server.cut:
                    came = after_late(server, page, paths[name])
                    if came is None:
                        text = ' '.join(page.evaluate(MESSAGE).split()) or "the browser's own error page"
                        check(f'{name}: the connection broke (server: {server.sent}; browser: {lost(page, paths[name])}): {text}', True)
                        broken[name] = broken.get(name, 0) + 1
                        if broken[name] <= REPEATS:
                            again.append((name, paths[name], how))
                        else:
                            check(f'{name}: a connection that holds', False, f'broke {broken[name]} times')
                    else:
                        check(f'{name}: it comes after all, the message goes', came,
                              f'server: {server.sent}; browser: {lost(page, paths[name])}; {page.evaluate(WHERE)}')
                elif server.cut and how == 'still':
                    page.wait_for_function(f"() => ({MESSAGE})().includes('the connection was interrupted')")
                    check(f'{name}: and a message at the end', True)
                errors = '; '.join(dict.fromkeys(page.errors))
                if page.context.expect_page_errors:
                    print(f'     {name}: the half script says: {errors or "nothing"}', flush=True)
                else:
                    check(f'{name}: no page errors', not errors, errors)
                page.context.close()
            if again:
                repeated.extend(name for name, _, _ in again)
                todo.append(again)

    # A local checkout without ROMs has no list of them: there the page does ask for the file.
    server = SlowServer(folder, 5000000)
    server.refuse, server.refusal = r'^/bundled-roms/[^/]+/index\.json', 404
    page = fresh(browser)
    page.goto(server.base + HASH, wait_until='commit')
    page.wait_for_function(f"() => ({MESSAGE})()")
    text = ' '.join(page.evaluate(MESSAGE).split())
    check(f'no list of ROM files: {text}', 'needs ROM file' in text, text)
    page.context.close()

    largest = max(first.packed, key=lambda path: len(first.packed[path]))
    server = SlowServer(folder, 5000000)
    server.crawl = (rf'/{re.escape(largest.name)}(\?|$)', 90)
    page = fresh(browser)
    page.goto(server.base + HASH, wait_until='commit')
    page.wait_for_function(TURNS)
    texts, began = set(), time.monotonic()
    while page.evaluate(RING) and time.monotonic() - began < 150:
        texts.add(' '.join(page.evaluate(MESSAGE).split()))
        page.wait_for_timeout(500)
    took = time.monotonic() - began
    check(f'slow {largest.name}: the ring turns all the {took:.0f} s and nothing false is said', took > 80 and
          all(not text or 'If the connection is only slow, it goes on by itself.' in text for text in texts), texts)
    page.wait_for_function(RUNS)
    page.wait_for_timeout(600)
    check(f'slow {largest.name}: then the calculator alone', not page.evaluate(MESSAGE) and not page.evaluate(RING))
    page.context.close()
    print(f"repeated after a broken connection: {', '.join(repeated) or 'none'}", flush=True)
    assert not problems, problems


def lite(browser, server, folder, names):
    for name in names:
        page = fresh(browser)
        page.goto(f"{server.base}{name}.html")
        page.wait_for_function(READY)
        page.wait_for_timeout(400)
        check_start(page, f"lite-{name}")
        page.context.close()
    server.cut = r"\.html"
    page = fresh(browser)
    page.goto(f"{server.base}{names[0]}.html", wait_until="commit")
    check_failure(page, "lite-cut", "the connection was interrupted", AGAIN, folder)
    page.context.close()
    server.cut = None


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--web", type=Path)
    parser.add_argument("--lite", type=Path)
    parser.add_argument("--part", choices=("changes", "starts", "slow", "files"), help="only this part of the site's check")
    parser.add_argument("--browser", choices=("chromium", "firefox"), default="chromium", help="for --part files")
    parser.add_argument("--pictures", type=Path)
    args = parser.parse_args()
    if not (args.web or args.lite):
        parser.error("--web or --lite is needed")
    with sync_playwright() as playwright:
        browser = getattr(playwright, args.browser).launch()
        if args.web:
            if args.part in (None, "changes"):
                site(browser, SlowServer(args.web), args.pictures)
                late(browser, args.web)
                retry_input(browser, args.web, args.pictures)
            if args.part in (None, "starts"):
                starts(browser, SlowServer(args.web), args.pictures)
            if args.part in (None, "slow"):
                slow_pages(browser, args.web)
            if args.part in (None, "files"):
                every_file(browser, args.web, args.pictures)
        if args.lite:
            lite(browser, SlowServer(args.lite), args.pictures, ("48gx", "71b"))
        browser.close()


if __name__ == "__main__":
    main()
