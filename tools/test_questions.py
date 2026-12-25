#!/usr/bin/env python3
"""Two questions one after the other each get their own answer. GPL-2.0-or-later.

    python3 tools/test_questions.py http://127.0.0.1:PORT/

A dialog's close event comes after the dialog has closed, on a busy computer
clearly later. Here it comes 400 ms late, and ROM files are dropped on the
calculator so that a second question arrives in that time, or while the first
one is still open. The browser's own ROM files are not touched.
The files have the size of the HP-42S ROM: another size is refused. They are not
filled with zeros: that would be a ROM with one nibble in each byte, twice as long.
"""
import sys

from playwright.sync_api import TimeoutError, sync_playwright

from browser_helpers import CHROME, open_page

BASE = sys.argv[1].rstrip("/") + "/"
failures = []

LATE_CLOSE = """() => window.addEventListener('close', event => {
  if (!event.isTrusted || event.target.id !== 'confirmdlg') return;
  event.stopImmediatePropagation();
  setTimeout(() => event.target.dispatchEvent(new Event('close')), 400);
}, true)"""
DROP = """names => names.forEach(name => {
  const data = new DataTransfer();
  data.items.add(new File([new Uint8Array(65536).fill(255)], name));
  document.getElementById('face-frame').dispatchEvent(new DragEvent('drop', {dataTransfer: data, bubbles: true, cancelable: true}));
})"""
STORED = "() => [...userRoms].sort()"


def check(ok, text):
    print(("PASS " if ok else "FAIL ") + text, flush=True)
    if not ok:
        failures.append(text)


def answer(page, name, button):
    """Waits for the question about this file and answers it."""
    page.wait_for_function("""name => document.getElementById('confirmdlg').open &&
        document.getElementById('confirm-text').textContent.includes(name)""", arg=name, timeout=5000)
    page.click(button)


def run(browser, engine, late):
    where = f"{engine}, {'a second question before the close event' if late else 'two questions at once'}"
    context = browser.new_context(viewport={"width": 1200, "height": 900})
    page = open_page(context, BASE + "?sessions=off#42s")
    page.evaluate(LATE_CLOSE)
    # Cancel keeps the file's own name, OK takes the name the model asks for.
    try:
        if late:
            page.evaluate(DROP, ["first.rom"])
            answer(page, "first.rom", "#confirm-cancel")
            page.evaluate(DROP, ["second.rom"])
        else:
            page.evaluate(DROP, ["first.rom", "second.rom"])
            answer(page, "first.rom", "#confirm-cancel")
        page.wait_for_timeout(1000)
        check(page.evaluate(STORED) == ["first.rom"], f"{where}: the second file waits for its answer ({page.evaluate(STORED)})")
        answer(page, "second.rom", "#confirm-ok")
        page.wait_for_timeout(1000)
        check(page.evaluate(STORED) == ["HP42S.ROM", "first.rom"], f"{where}: each file has its own answer ({page.evaluate(STORED)})")
        check(not page.locator("#confirmdlg").is_visible(), f"{where}: no question is left open")
    except TimeoutError as error:
        check(False, f"{where}: {str(error).splitlines()[0]}, open: {page.locator('#confirmdlg').is_visible()}")
    context.close()


with sync_playwright() as p:
    for engine in ("chromium", "firefox"):
        browser = p.chromium.launch(executable_path=CHROME) if engine == "chromium" else p.firefox.launch()
        for late in (True, False):
            run(browser, engine, late)
        browser.close()
print(f"{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
