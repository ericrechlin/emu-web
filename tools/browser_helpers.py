"""Playwright helpers shared by the browser suites. GPL-2.0-or-later.

They drive the page as a user does; the firmware's own stack and LCD are
the oracles."""
import os
import time

# None lets Playwright use its own Chromium.
CHROME = os.environ.get("EMU_WEB_CHROMIUM") or None

HYPHENATED_MODELS = {"10B", "14B", "17B", "20S", "21S", "22S", "27S", "28C", "28S", "32S", "42S", "71B"}
# A sample of the picker's entries (value and the name About and the picker
# show): one model per family, with both naming styles (HP-28C, HP 49g+).
MODEL_NAMES = {
    "emu28/28C": "HP-28C RPL Programmable Graphing Calculator",
    "emu42/42S": "HP-42S RPN Programmable Scientific Calculator",
    "emu48/49g+": "HP 49g+ RPL Programmable Graphing Calculator",
    "emu71/71B": "HP-71B BASIC Programmable Computer",
}


def wait_condition(page, expression, arg=None, timeout=30000, polling=100):
    """Lite disallows the eval used by Playwright's wait_for_function."""
    if not page.url.startswith("file:"):
        page.wait_for_function(expression, arg=arg, timeout=timeout, polling=polling)
        return
    until = time.monotonic() + timeout / 1000
    while not page.evaluate(expression, arg):
        if time.monotonic() >= until:
            raise TimeoutError(expression)
        page.wait_for_timeout(polling)


def open_page(ctx, url):
    page = ctx.new_page()
    page.errors = []
    page.on("pageerror", lambda e: page.errors.append(str(e)[:200]))
    page.goto(url, wait_until="domcontentloaded")
    wait_condition(page, "globalThis.__emuwebReady === true", timeout=120000)
    return page


def running(page, timeout=60):
    wait_condition(page, "/ running$|resumed|new faceplate|memory cleared/.test(document.getElementById('status').textContent)",
                           timeout=timeout * 1000)


def open_without_saving(page):
    """After a state file was given or Resume pressed, with an empty status line: answer the question if it comes."""
    wait_condition(page, """() => $("confirmdlg").open || /^opened |^state |needs the ROM/.test($("status").textContent)""",
                           timeout=60000)
    if page.evaluate("$('confirmdlg').open"):
        page.locator("#confirm-ok").click()


def upload_state(page, name, state):
    page.evaluate("status('')")
    page.locator("#f-state").set_input_files({"name": name, "mimeType": "application/octet-stream", "buffer": state})
    open_without_saving(page)


def finish_memory_recovery(page, rpn=False):
    """Answer the native recovery question in tests that need a fresh stack."""
    model = page.evaluate("currentModel.model")
    if page.evaluate("rplStackInitialized(currentModel.model)"):
        return
    screen = page.locator("#screen")
    # The question stands when the calculator waits. While it still starts,
    # the firmware does not take a key.
    wait_condition(page, "Mod._emuIsAsleep()", timeout=60000)
    screen.focus()
    page.keyboard.press("F6", delay=150)  # No
    try:
        wait_condition(page, "rplStackInitialized(currentModel.model) && Mod._emuIsAsleep()", timeout=60000)
    except Exception:
        print("no stack after No:", page.evaluate("""() => JSON.stringify([rplStackInitialized(currentModel.model),
            Mod._emuIsAsleep(), Mod._getState?.(), document.activeElement?.id, document.visibilityState, $("status").textContent])"""), flush=True)
        raise
    page.keyboard.press("Escape" if model in ("S", "G") else "F6", delay=150)
    wait_condition(page, "Mod._emuIsAsleep()")
    if rpn and model not in ("S", "G"):
        for key in (22, 12, 111, 16, 16):  # MODE → CHOOS → RPN → OK
            x, y = page.evaluate("""id => {
              const [x, y] = faceButtonRects().get(id);
              const rect = canvas.getBoundingClientRect();
              return [rect.x + x*rect.width/canvas.width, rect.y + y*rect.height/canvas.height];
            }""", key)
            page.mouse.click(x, y, delay=150)
            wait_condition(page, "Mod._emuIsAsleep()")
        assert not page.evaluate('parseInt(cc("emuMemRead", "string", ["number", "number"], [0x80f19, 1]), 16) & 4')


def stack(page, keys, seconds=15):
    """Dirty the session with real firmware arithmetic; returns the stack value.

    Waits for the display to settle (a model that has just started may still
    be booting, and drops keys) and, when keys are given, for the stack to
    change, so a busy machine only makes it slower."""
    page.wait_for_function("C.docAvail()", timeout=seconds * 1000)
    deadline = time.time() + seconds
    last = None
    while time.time() < deadline:
        now = lcd_hash(page)
        if now == last:
            break
        last = now
        time.sleep(0.3)
    before = stack_x(page)
    page.locator("#screen").click(position={"x": 5, "y": 5})
    for key in keys:
        page.keyboard.press(key, delay=120)
    got = stack_x(page)
    while keys and got == before and time.time() < deadline:
        time.sleep(0.1)
        got = stack_x(page)
    return got or ""


def stack_x(page):
    page.evaluate("lastCopied = null; cc('emuStackCopy', null, [], [])")
    for _ in range(60):
        got = page.evaluate("lastCopied")
        if got is not None:
            return got.strip()
        time.sleep(0.05)
    return None


def lcd_hash(page):
    return page.evaluate("""() => { const c = document.getElementById('screen');
        const x = Module._getScreenPositionX(), y = Module._getScreenPositionY();
        const w = Module._getScreenWidth(), h = Module._getScreenHeight();
        const d = c.getContext('2d').getImageData(x, y, w, h).data; let s = 0;
        for (let i = 0; i < d.length; i += 4) s = (s * 33 + d[i] + 3 * d[i + 1] + 7 * d[i + 2]) >>> 0;
        return s; }""")


def button_point(page, kml, bid):
    """Client coordinates of a KML button's center on the scaled canvas."""
    pt = page.evaluate("([k, b]) => skinButtonMap(k).then(m => m.byId[b])", [kml, bid])
    box = page.locator("#screen").bounding_box()
    w, h = page.evaluate("[document.getElementById('screen').width, document.getElementById('screen').height]")
    return box["x"] + pt["x"] * box["width"] / w, box["y"] + pt["y"] * box["height"] / h


def click_key(page, kml, bid, button="left"):
    x, y = button_point(page, kml, bid)
    page.mouse.move(x, y)
    page.mouse.down(button=button)
    time.sleep(0.12)
    page.mouse.up(button=button)
    time.sleep(0.25)


def keys(page, seq, gap=0.2):
    page.locator("#screen").focus()
    for k in seq:
        page.keyboard.press(k, delay=70)
        time.sleep(gap)
