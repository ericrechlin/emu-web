#!/usr/bin/env python3
"""The lists open wherever they are clicked, and the browser title names the model. GPL-2.0-or-later.

    python3 tools/test_model_list.py http://127.0.0.1:PORT/

Real mouse clicks in Chromium and Firefox. The model list shows a short name
and a triangle of the page's own; a click on either must reach the list.
"""
import sys

from playwright.sync_api import sync_playwright

from browser_helpers import CHROME, open_page

BASE = sys.argv[1].rstrip("/") + "/"
failures = []

# The visible lists that something else covers, at their left end, middle or right end (the triangle).
COVERED = """() => [...document.querySelectorAll('select')].filter(e => e.checkVisibility()).flatMap(e => {
  e.scrollIntoView({block: 'nearest'});
  const r = e.getBoundingClientRect(), y = r.top + r.height / 2;
  return [r.left + 8, r.left + r.width / 2, r.right - 8].filter(x => document.elementFromPoint(x, y) !== e)
    .map(x => `${e.id || e.getAttribute('aria-label')} at ${Math.round(x - r.left)} of ${Math.round(r.width)}`);
})"""


def check(ok, text):
    print(("PASS " if ok else "FAIL ") + text, flush=True)
    if not ok:
        failures.append(text)


def model_list(page, name):
    box = page.locator(".model-box").bounding_box()
    y = box["y"] + box["height"] / 2
    # Headless Firefox opens no list at all: there the click only has to reach it.
    for part, x in (("name", box["x"] + 12), ("triangle", box["x"] + box["width"] - 12)):
        page.evaluate("""window.pressed = null; document.addEventListener('mousedown',
          e => { window.pressed = e.target.id || e.target.className; }, {capture: true, once: true})""")
        page.mouse.click(x, y)
        page.wait_for_timeout(300)
        pressed = page.evaluate("window.pressed")
        opened = page.evaluate("document.getElementById('calc').matches(':open')")
        check(pressed == "calc" and opened == (name == "chromium"),
              f"{name}: a click on the {part} reaches the model list ({pressed}, open {opened})")
        page.keyboard.press("Escape")
        page.wait_for_timeout(200)


def other_lists(page, name):
    found = page.evaluate(COVERED)
    page.click("#b-appearance")
    page.wait_for_timeout(300)
    found += [f"Appearance: {entry}" for entry in page.evaluate(
        COVERED.replace("'select'", "'dialog[open] select'"))]
    page.keyboard.press("Escape")
    # Settings now participates in the same check as the other panels.
    assert page.locator("#tabs button[data-tab=settings]:visible").count() == 1
    for tab in page.locator("#tabs button[data-tab]:visible").all():
        tab.click()
        page.wait_for_timeout(200)
        found += [f"{tab.get_attribute('data-tab')}: {entry}" for entry in page.evaluate(COVERED)]
        tab.click()
    check(not found, f"{name}: nothing covers any other list {found[:6]}")


def title(page, name):
    check(page.title() == "HP-21S — emu-web", f"{name}: the title names the model ({page.title()})")
    for value, model, want in (("emu42/17BII", "17BII", "HP 17BII — emu-web"),
                               ("emu48/48GX", "48GX", "HP 48GX — emu-web")):
        page.wait_for_selector(f'#calc option[value="{value}"]', state="attached")
        page.select_option("#calc", value)
        page.wait_for_function("id => window.__emuwebReady && C.docAvail() && currentModel?.modelId === id", arg=model)
        page.wait_for_timeout(300)
        check(page.title() == want, f"{name}: and follows a change of model ({page.title()})")


with sync_playwright() as p:
    for engine, options in ((p.chromium, {"executable_path": CHROME}), (p.firefox, {})):
        browser = engine.launch(**options)
        context = browser.new_context(viewport={"width": 1280, "height": 800})
        context.set_default_timeout(60000)
        page = open_page(context, BASE + "?sessions=off#21s")
        page.wait_for_timeout(1000)
        model_list(page, engine.name)
        other_lists(page, engine.name)
        title(page, engine.name)
        check(not page.errors, f"{engine.name}: no page errors {page.errors[:3]}")
        browser.close()
print(f"{'FAIL' if failures else 'PASS'} lists and title: {len(failures)} failures")
sys.exit(bool(failures))
