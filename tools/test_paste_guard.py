#!/usr/bin/env python3
"""Paste is offered only where the core can paste. GPL-2.0-or-later.

On the business calculators of STACK_P_EN's gaps a paste hung the page or
damaged the calculator. The button is hidden there, and the bridge refuses
even if the button is forced back. On the 39G and 40G families Paste types
the text on the calculator's keys: into a new program that then runs, and
into HOME.

    python3 tools/test_paste_guard.py http://127.0.0.1:PORT/
"""
import sys
import time

from playwright.sync_api import sync_playwright

BASE = sys.argv[1].rstrip("/") + "/"
NO_PASTE = ["14b", "17b", "17bii", "19bii", "27s", "38g"]
KEY_PASTE = ["39g", "39g%2B", "39gs", "40g", "40gs"]
PROGRAMS = ["39g", "40g"]  # these also get a program typed in and run
PROGRAM = "0►S:\r\nFOR I=1 TO 4;\r\n S+I►S:\r\nEND:\r\n"  # leaves 10 in S
# key numbers of the faces' scripts
SOFT2_NEW, SOFT6_OK_RUN, HOME, SHIFT, ONE_PROGRM, ENTER = 12, 16, 31, 91, 92, 105
ALPHA, DEL, KEY_A, KEY_Z, DOT, NEGATE, DOWN, RIGHT, PAGE_DOWN = 81, 45, 41, 94, 103, 104, 111, 110, 13
CHARS = (SHIFT, KEY_A)  # SHIFT VARS
ON = 101
failures = []


def check(ok, text):
    print(("PASS " if ok else "FAIL ") + text, flush=True)
    if not ok:
        failures.append(text)


def stand_in_clipboard(page, text):
    """The clipboard is replaced: browsers differ in who may read it."""
    page.evaluate("""text => {
        Object.defineProperty(navigator, 'clipboard',
          {value: {readText: async () => text}, configurable: true});
    }""", text)


def press(page, *keys):
    """Clicks calculator keys, where the face draws them."""
    screen = page.locator("#screen")
    for key in keys:
        rects = dict(page.evaluate("window.__emuwebButtonRects()"))
        width, height = screen.evaluate("canvas => [canvas.width, canvas.height]")
        box = screen.bounding_box()
        screen.click(position={"x": rects[key][0] * box["width"] / width,
                               "y": rects[key][1] * box["height"] / height}, delay=150)
        time.sleep(.6)


def status(page):
    return page.locator("#status").text_content()


def paste(page, text, wait=True):
    stand_in_clipboard(page, text)
    page.click("#b-paste")
    time.sleep(.5)
    if wait:
        page.wait_for_function("!/^Stop/.test(document.getElementById('b-paste').textContent)",
                               timeout=120000)
        time.sleep(1)


def newest(page):
    """HOME's newest line: the text of the object Save object writes."""
    with page.expect_download(timeout=10000) as download:
        page.click("#b-obj-save")
    with open(download.value.path(), "rb") as handle:
        return handle.read()[13:].strip()


def messages_shown(page):
    """Which of the two messages at the top of the page are showing."""
    return page.evaluate("""() => [['#memory-recovery-toast', 'visible'], ['#status-line', 'shown']]
        .filter(([id, name]) => document.querySelector(id).classList.contains(name)).map(([id]) => id)""")


def one_message_at_a_time(page, name):
    """A startup notice still showing when Paste ends gives way to Paste's message, and the reverse."""
    page.evaluate("showStartupToast('Memory cleared. Press C to continue.')")
    check(messages_shown(page) == ["#memory-recovery-toast"], f"{name}: the notice shows alone")
    paste(page, "1")
    shown = messages_shown(page)
    check(shown == ["#status-line"], f"{name}: after Paste only its message shows ({shown})")
    page.evaluate("showStartupToast('Memory cleared. Press C to continue.')")
    shown = messages_shown(page)
    check(shown == ["#memory-recovery-toast"], f"{name}: a new notice replaces that message ({shown})")
    press(page, ON)  # CANCEL, the typed line


def pictures(page):
    """The calculator's pictures over a second and a half: its cursor blinks."""
    # Fit uses the space below the Paste message. Compare the two
    # renderings at the same size, once the message has gone away.
    page.locator("#status-line").wait_for(state="hidden", timeout=10000)
    seen = set()
    for _ in range(8):
        seen.add(page.locator("#screen").screenshot())
        time.sleep(.2)
    return seen


def speed_after_a_change(page, name):
    """A model opened by its address while Paste types, at full speed, runs at the chosen speed."""
    def go(model):
        page.evaluate("model => { location.hash = model.toLowerCase(); }", model)
        page.wait_for_function("""model => currentModel?.modelId === model && C.docAvail() &&
            /running|resumed/.test(document.getElementById('status').textContent)""", arg=model, timeout=60000)
        time.sleep(1)
    go("39gs")
    go("40gs")  # so that 39gs has a session to come back to
    paste(page, "1234567890" * 40, wait=False)
    typing = page.evaluate("Mod._emuGetSpeed()")
    go("39gs")
    page.wait_for_function("document.getElementById('b-paste').textContent !== 'Stop'", timeout=20000)
    after = page.evaluate("[Mod._emuGetSpeed(), Number(document.getElementById('speed').value)]")
    check(typing == 0 and after == [1, 1],
          f"{name}: a model opened while Paste types runs at the chosen speed ({typing}, then {after})")


def key_paste(page, name, model):
    check(page.locator("#b-paste").is_visible(), f"{name}: Paste is offered")
    press(page, SOFT6_OK_RUN)  # OK on Memory Clear
    one_message_at_a_time(page, name)
    if model in PROGRAMS:
        press(page, SHIFT, ONE_PROGRM, SOFT2_NEW)
        paste(page, "T")
        press(page, SOFT6_OK_RUN)
        paste(page, PROGRAM)
        press(page, HOME, SHIFT, ONE_PROGRM, SOFT6_OK_RUN)
        time.sleep(2)
        press(page, HOME)
        paste(page, "S")
        press(page, ENTER)
        check(newest(page) == b"10", f"{name}: the pasted program runs and leaves 10 ({newest(page)!r})")
        paste(page, "(\u22122+5!\u22653)*7\u00b5")
        said = status(page)
        check("left out: \u00b5" in said, f"{name}: the character without a key is named ({said!r})")
        press(page, ENTER)
        check(newest(page) == b"7", f"{name}: the symbols evaluate as typed ({newest(page)!r})")
        # the same line typed by the paste and by hand looks the same
        press(page, SHIFT, DEL)  # CLEAR, the history too
        paste(page, 'aZ;:"\u00e9\u2192')
        pasted = pictures(page)
        press(page, ON)  # CANCEL, the line
        press(page, ALPHA, SHIFT, KEY_A, ALPHA, KEY_Z, ALPHA, NEGATE, ALPHA, DOT)
        press(page, *CHARS, DOWN, DOWN, SOFT6_OK_RUN)
        press(page, *CHARS, PAGE_DOWN, DOWN, DOWN, *[RIGHT] * 9, SOFT6_OK_RUN)
        press(page, *CHARS, DOWN, SOFT6_OK_RUN)
        check(pasted & pictures(page),
              f"{name}: letters, punctuation and accents are those typed by hand")
        press(page, ON)
    else:
        paste(page, "7*6")
        press(page, ENTER)
        check(newest(page) == b"42", f"{name}: a pasted line is typed and evaluates ({newest(page)!r})")
    if model == "39g":
        paste(page, "1234567890" * 4, wait=False)
        time.sleep(2)
        page.click("#b-paste")  # now labelled Stop
        time.sleep(2)
        check(status(page).startswith("paste stopped after "), f"{name}: Stop stops it ({status(page)!r})")
    if model == "40gs":
        speed_after_a_change(page, name)


with sync_playwright() as p:
    for engine in [getattr(p, name) for name in sys.argv[2:] or ("chromium", "firefox")]:
        browser = engine.launch()
        for model in NO_PASTE + KEY_PASTE + ["32sii"]:
            context = browser.new_context(viewport={"width": 1200, "height": 900},
                                          accept_downloads=True)
            page = context.new_page()
            name = f"{engine.name} {model}"
            try:
                page.goto(BASE + "#" + model)
                page.wait_for_function("window.__emuwebReady === true", timeout=60000)
                time.sleep(3)
                page.click('#tabs [data-tab="stackfiles"]')
                page.wait_for_timeout(2000)     # the panel changes the size of the face, and the picture settles
                if model in KEY_PASTE:
                    key_paste(page, name, model)
                    context.close()
                    continue
                offered = page.locator("#b-paste").is_visible()
                check(offered == (model not in NO_PASTE), f"{name}: Paste offered is {offered}")
                if model in NO_PASTE:
                    # The calculator's own picture: the page's message can lie over it.
                    before = page.evaluate("document.getElementById('screen').toDataURL()")
                    stand_in_clipboard(page, "123.5")
                    page.evaluate("document.getElementById('b-paste').hidden = false")
                    page.click("#b-paste", timeout=5000, no_wait_after=True)
                    time.sleep(3)
                    after = page.evaluate("document.getElementById('screen').toDataURL()")
                    check(status(page).startswith("Nothing was pasted."), f"{name}: a forced paste is refused ({status(page)!r})")
                    check(before == after, f"{name}: a forced paste leaves the calculator as it was")
            except Exception as error:  # a hung page times out here
                check(False, f"{name}: {str(error).splitlines()[0][:120]}")
            context.close()
        browser.close()

print(f"{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
