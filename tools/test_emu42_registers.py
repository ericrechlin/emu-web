#!/usr/bin/env python3
"""The Stack and registers text of the emu42 page (emuRegistersText, from the core's registers.c) shows
what was typed into the real ROMs of the HP-32S, 32SII and 42S, and all of a long HP-42S register
list, laid out as the Windows window; the HP-28S has no register display."""

import argparse
import time

from playwright.sync_api import sync_playwright

from browser_helpers import CHROME, open_page, running

VALUES = ["4.567891", "3.456789", "2.345678", "1.234567"]


def type_values(page, enter="Enter"):
    page.locator("#screen").focus()
    for v in VALUES:
        for ch in v:
            page.keyboard.press("." if ch == "." else ch, delay=120)
            page.wait_for_timeout(120)
        page.keyboard.press(enter, delay=150)
        page.wait_for_timeout(500)


# the panel as text: the stack fields, the notes, then the list, one "label:  value" line each
SHOWN = """() => {
  const box = document.getElementById('stack-regs');
  if (!box.checkVisibility()) return '';
  const rows = (s) => [...box.querySelectorAll(s)].map((r) => r.children[0].textContent + '  ' + r.children[1].textContent);
  const note = document.getElementById('sr-note');
  return [...rows('#sr-stack > div'), ...(note.hidden ? [] : [note.textContent]), ...rows('#sr-list > li')].join('\\n') + '\\n';
}"""


def text(page, want, seconds=20):
    deadline = time.time() + seconds
    got = ""
    while time.time() < deadline:
        got = page.evaluate(SHOWN)
        if want in got:
            return got
        page.wait_for_timeout(300)
    return got


CASES = [
    # skin, what the panel must show after 4.567891 ENTER 3.456789 ENTER 2.345678 ENTER 1.234567 ENTER
    ("real32s-adaptive.kml", "HP-32S", "T:  3.456789\nZ:  2.345678\nY:  1.234567\nX:  1.234567"),
    ("real32sii-adaptive.kml", "HP 32SII", "T:  3.456789\nZ:  2.345678\nY:  1.234567\nX:  1.234567"),
    ("real42s-adaptive.kml", "HP-42S", "T:  3.456789\nZ:  2.345678\nY:  1.234567\nX:  1.234567"),
]


# The other models: one value typed (a cold start of the business models asks for a language first)
ONE_VALUE = [
    ("real10b-adaptive.kml", "HP-10B"), ("real14b-adaptive.kml", "HP-14B"), ("real17b-adaptive.kml", "HP-17B"),
    ("real17bii-adaptive.kml", "HP 17BII"), ("real19bii-adaptive.kml", "HP 19BII"),
    ("real20s-adaptive.kml", "HP-20S"), ("real21s-adaptive.kml", "HP-21S"),
    ("real22s-adaptive.kml", "HP-22S"), ("real27s-adaptive.kml", "HP-27S"),
]


# the models whose INPUT key sets a number aside
WITH_INPUT = {"HP-10B", "HP-14B", "HP-20S", "HP-21S", "HP-22S"}

# From now on: every set of labels above the list, what INPUT and PEND showed, and how high the fields were.
RECORD = """() => {
  window.fixed = {labels: [], INPUT: [], PEND: [], heights: []};
  const add = (list, value) => { if (!list.includes(value)) list.push(value); };
  setInterval(() => {
    const rows = [...document.querySelectorAll('#sr-stack > div')].map(r => [r.children[0].textContent.slice(0, -1), r.children[1]]);
    if (!rows.length) return;
    add(fixed.labels, rows.map(r => r[0]).join(' '));
    for (const [label, value] of rows) {
      add(fixed.heights, Math.round(value.getBoundingClientRect().height));
      if (label in fixed) add(fixed[label], value.textContent);
    }
  }, 40);
}"""


def fixed_rows(page, name):
    """INPUT and PEND stay in the panel through a calculation, empty while there is nothing to show."""
    for key in ("2", "NumpadAdd", "3", "Equal"):
        page.keyboard.press(key, delay=150)
        page.wait_for_timeout(700)
    seen = page.evaluate("fixed")
    ok = (len(seen["labels"]) == 1 and "PEND" in seen["labels"][0] and len(seen["heights"]) == 1
          and "" in seen["PEND"] and any("+" in value for value in seen["PEND"])
          and ("INPUT" in seen["labels"][0]) == (name in WITH_INPUT)
          and (name not in WITH_INPUT or "" in seen["INPUT"] and "1.234567" in seen["INPUT"]))
    print(f"{'PASS' if ok else 'FAIL'} {name} keeps its rows through a calculation{'' if ok else f': {seen}'}", flush=True)
    return ok


def long_list(browser, base):
    """SIZE 0300 on the 42S: more text than a small buffer holds, and the last register is there."""
    with browser.new_context() as context:
        page = open_page(context, f"{base}/?emu=emu42&sessions=off")
        assert page.evaluate("(skin) => selectKml(skin, { fresh: true })", "real42s-adaptive.kml")
        running(page)
        page.wait_for_timeout(1500)
        page.locator("#screen").focus()
        # XEQ ALPHA S I Z E ENTER (F1 to F6 are the menu keys, F6 is also XEQ), then 0300
        for key in ["Escape", "F6", "Enter", "F5", "F2", "F2", "F4", "F6", "F4", "F1", "F5", "Enter",
                    "0", "3", "0", "0"]:
            page.keyboard.press(key, delay=150)
            page.wait_for_timeout(500)
        page.evaluate("__emuwebPane.show('stackfiles')")
        got = text(page, "R299:").replace("\r", "")
        ok = got.count("\nR") == 300 and got.endswith("R298:  0\nR299:  0\n") and not page.errors
        print(f"{'PASS' if ok else 'FAIL'} HP-42S SIZE 300\n{'' if ok else got[-200:]}", flush=True)
        return ok


def no_28s_panel_and_copy(browser, base):
    """The HP-28S has no register display; another model has, and Copy to clipboard takes what it shows."""
    with browser.new_context(permissions=["clipboard-read", "clipboard-write"]) as context:
        page = open_page(context, f"{base}/?emu=emu42&sessions=off")
        assert page.evaluate("(skin) => selectKml(skin, { fresh: true })", "real28s-adaptive.kml")
        running(page)
        page.evaluate("__emuwebPane.show('stackfiles')")
        page.wait_for_timeout(2000)
        hidden = not page.locator("#stack-regs").is_visible()
        assert page.evaluate("(skin) => selectKml(skin, { fresh: true })", "real32sii-adaptive.kml")
        running(page)
        page.evaluate("__emuwebPane.show('stackfiles')")
        shown = text(page, "X:  0")
        page.locator("#sr-copy").click()
        page.wait_for_timeout(500)
        copied = page.evaluate("navigator.clipboard.readText()").replace("\r", "")
        ok = hidden and "X:  0" in shown and copied == shown.replace(":  ", ": ") and not page.errors
        print(f"{'PASS' if ok else 'FAIL'} HP-28S without panel, then copy\n{'' if ok else (hidden, shown, copied)}", flush=True)
        return ok


# how far the list scrolls inside itself, and whether Copy to clipboard is in view
FIT = """() => {
  const list = document.getElementById('sr-list'), copy = document.getElementById('sr-copy').getBoundingClientRect();
  return { rows: list.children.length, hidden: list.scrollHeight - list.clientHeight, copy: copy.bottom <= innerHeight };
}"""


def list_height(playwright, base):
    """The list is as long as its registers where the panel has room, and scrolls only where it has not."""
    ok = True
    for engine, options in ((playwright.chromium, {"executable_path": CHROME}), (playwright.firefox, {})):
        browser = engine.launch(**options)
        context = browser.new_context(viewport={"width": 1400, "height": 1200})
        page = open_page(context, f"{base}/?emu=emu42&sessions=off")
        assert page.evaluate("(skin) => selectKml(skin, { fresh: true })", "real32sii-adaptive.kml")
        running(page)
        page.evaluate("__emuwebPane.show('stackfiles')")
        text(page, "X:  0")
        for height, whole in ((1600, True), (1200, True), (900, False), (600, False), (1200, True)):
            page.set_viewport_size({"width": 1400, "height": height})
            page.wait_for_timeout(500)
            got = page.evaluate(FIT)
            good = got["rows"] > 30 and (got["hidden"] <= 0) == whole and got["copy"] and not page.errors
            print(f"{'PASS' if good else 'FAIL'} register list at height {height}, {engine.name}"
                  f"{'' if good else f': {got}'}", flush=True)
            ok = ok and good
        browser.close()
    return ok


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:8421")
    args = parser.parse_args()
    failures = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=CHROME)
        for skin, name, want in CASES:
            with browser.new_context() as context:
                page = open_page(context, f"{args.base.rstrip('/')}/?emu=emu42&sessions=off")
                assert page.evaluate("(skin) => selectKml(skin, { fresh: true })", skin), skin
                running(page)
                page.wait_for_timeout(1500)
                page.locator("#screen").focus()
                page.keyboard.press("Escape", delay=150)   # MEMORY LOST / CLEAR
                page.wait_for_timeout(1500)
                page.evaluate("__emuwebPane.show('stackfiles')")
                type_values(page)
                got = text(page, want)
                ok = got.startswith("T:") and want in got and name not in got and not page.errors
                print(f"{'PASS' if ok else 'FAIL'} {name}", flush=True)
                if not ok:
                    failures.append((name, got))
        for skin, name in ONE_VALUE:
            with browser.new_context() as context:
                page = open_page(context, f"{args.base.rstrip('/')}/?emu=emu42&sessions=off")
                assert page.evaluate("(skin) => selectKml(skin, { fresh: true })", skin), skin
                running(page)
                page.wait_for_timeout(1500)
                page.locator("#screen").focus()
                page.keyboard.press("F1", delay=150)      # the language prompt of the business models
                page.wait_for_timeout(1500)
                page.evaluate("__emuwebPane.show('stackfiles')")
                text(page, "X:")
                page.evaluate(RECORD)
                page.locator("#screen").focus()
                for ch in "1.234567":
                    page.keyboard.press(ch, delay=120)
                    page.wait_for_timeout(150)
                page.keyboard.press("Enter", delay=150)   # the number entered leaves the entry buffer
                page.wait_for_timeout(500)
                got = text(page, "1.234567")
                ok = got.startswith("X:") and "1.234567" in got and name not in got and not page.errors
                print(f"{'PASS' if ok else 'FAIL'} {name} (one value)\n{got if not ok else ''}", flush=True)
                if not ok:
                    failures.append((name, got))
                if not fixed_rows(page, name):
                    failures.append((name, "rows"))
        if not no_28s_panel_and_copy(browser, args.base.rstrip('/')):
            failures.append(("HP-28S / copy", ""))
        if not long_list(browser, args.base.rstrip('/')):
            failures.append(("HP-42S SIZE 300", ""))
        if not list_height(playwright, args.base.rstrip('/')):
            failures.append(("register list height", ""))
        browser.close()
    assert not failures, f"registers panel: {failures}"


if __name__ == "__main__":
    main()
