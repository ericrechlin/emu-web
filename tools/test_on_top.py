#!/usr/bin/env python3
"""The On top window: the calculator alone, no scrollbars at Fit, and panels over the calculator.
GPL-2.0-or-later.

    python3 tools/test_on_top.py URL [--browser firefox]
    python3 tools/test_on_top.py --lite FOLDER [--browser firefox]

A normal window of the same site stands in for the browser's own small window.
Chromium runs with the classic scrollbars that take room, as on Windows. A panel
open in the tab must not come along, and must be back when the window closes. A
panel opened in the small window lies over the calculator, scrolls in itself and
closes with its button and with Escape. At a zoom too big for the window the
calculator's own area scrolls, also when its bar is dragged with the mouse.
"""
import argparse
from pathlib import Path

from playwright.sync_api import sync_playwright

from browser_helpers import wait_condition

READY = "() => globalThis.__emuwebReady && C.docAvail() && faceLoading.hidden && Mod._emuIsAsleep()"
STAND_IN = """Object.defineProperty(window, 'documentPictureInPicture',
  { value: { requestWindow: async () => window.open() } })"""
# Every bar that is seen, and whether the document can be scrolled, over some frames. "inside" may have one.
BARS = """inside => new Promise(done => {
  const w = surface, d = w.document, seen = new Set(), end = performance.now() + 700;
  const look = () => {
    if (w.innerWidth > d.documentElement.clientWidth) seen.add("a bar of the document");
    // Lite's main clips the shadow of the face: only the page's own script could scroll it.
    const main = d.querySelector("main"), clips = w.getComputedStyle(main).overflow === "hidden";
    for (const e of [d.documentElement, d.body, ...(clips ? [] : [main])]) {
      const at = [e.scrollLeft, e.scrollTop];
      e.scrollTop = e.scrollLeft = 9999;
      if (e.scrollTop || e.scrollLeft) seen.add(`${e.tagName} scrolls`);
      [e.scrollLeft, e.scrollTop] = at;
    }
    for (const e of d.body.querySelectorAll("*")) {
      const s = w.getComputedStyle(e);
      if (!/auto|scroll/.test(s.overflowX + s.overflowY) || !e.offsetWidth || (inside && e.closest(inside))) continue;
      const across = e.offsetWidth - e.clientWidth - parseFloat(s.borderLeftWidth) - parseFloat(s.borderRightWidth);
      const down = e.offsetHeight - e.clientHeight - parseFloat(s.borderTopWidth) - parseFloat(s.borderBottomWidth);
      if (across > 1 || down > 1) seen.add(`a bar of ${e.id || e.className || e.tagName}`);
    }
    if (performance.now() < end) w.requestAnimationFrame(look); else done([...seen]);
  };
  look();
})"""
SHOWN = """() => [...surface.document.querySelectorAll('.side-panel, #sidebars > aside')]
  .filter(e => e.getClientRects().length).map(e => e.dataset.panel || e.id)"""
FACE = "() => { const r = canvas.getBoundingClientRect(); return [r.left, r.top, r.width, r.height].map(Math.round); }"
failures = passed = 0


def check(ok, text):
    global failures, passed
    passed, failures = passed + bool(ok), failures + (not ok)
    print(("PASS " if ok else "FAIL ") + text, flush=True)


def float_window(page, size):
    with page.expect_popup() as popup:
        page.click("#on-top")
    child = popup.value
    child.set_viewport_size({"width": size[0], "height": size[1]})
    child.wait_for_function("document.getElementById('screen')?.offsetWidth > 50")
    page.wait_for_timeout(500)
    return child


def back(page, child):
    child.close()
    wait_condition(page, "() => surface === window")
    page.wait_for_timeout(400)


def alone(page, child, name):
    """Only the calculator: no panel, nothing scrolls, and the face has the size that fits."""
    bars, shown = page.evaluate(BARS, None), page.evaluate(SHOWN)
    x, y, width, height = page.evaluate(FACE)
    area = page.evaluate("""() => { const h = surface.document.querySelector('header').getBoundingClientRect();
      return [surface.innerWidth, surface.innerHeight - (h.height ? h.bottom : 0)]; }""")
    fills = max(width / area[0], height / area[1])
    check(not shown, f"{name}: no panel {shown}")
    check(not bars, f"{name}: nothing scrolls {bars}")
    check(.9 < fills <= 1.001, f"{name}: the calculator fills the window ({fills:.3f})")


def over(page, child, name, open_it, panel, close):
    """The panel over the calculator, closed by its button and by Escape."""
    before = page.evaluate(FACE)
    for way in ("button", "Escape", "Escape in the panel"):
        open_it()
        page.wait_for_timeout(500)
        check(page.evaluate(SHOWN) == [panel], f"{name}: only {panel} is open")
        check(page.evaluate(FACE) == before, f"{name}: the calculator keeps its size and place")
        bars = page.evaluate(BARS, ".side-panel, #sidebars")
        check(not bars, f"{name}: nothing but the panel scrolls {bars}")
        place = page.evaluate("""name => { const e = surface.document.querySelector(`.side-panel[data-panel="${name}"], aside#${name}`);
          const r = e.getBoundingClientRect(), b = e.querySelector('.panel-body') || e, h = surface.document.querySelector('header').getBoundingClientRect();
          const x = r.left + r.width / 2, y = r.top + r.height / 2; b.scrollTop = 1e5;
          const end = b.scrollHeight - b.clientHeight - b.scrollTop; b.scrollTop = 0;
          return { in: r.left >= -1 && r.right <= surface.innerWidth + 1 && r.bottom <= surface.innerHeight + 1 && r.top >= h.bottom - 1,
            top: e.contains(surface.document.elementFromPoint(x, y)), end }; }""", panel)
        check(place["in"] and place["top"] and place["end"] <= 1, f"{name}: {panel} lies over the calculator and scrolls to its end {place}")
        if way == "button":
            child.click(close)
        else:
            if way == "Escape in the panel":
                child.focus(close)
            child.keyboard.press("Escape")
        page.wait_for_timeout(300)
        check(not page.evaluate(SHOWN), f"{name}: {way} closes {panel}")
        # Firefox can leave the focus of the stand-in window on its body. Keys go to the calculator from there as well.
        check(page.evaluate("['screen', undefined].includes((e => e === surface.document.body ? undefined : e?.id)(surface.document.activeElement))"),
              f"{name}: after {way} no control has the focus")
        child.keyboard.down("7")
        check(page.evaluate("heldKeys.size") == 1, f"{name}: after {way} keys go to the calculator")
        child.keyboard.up("7")
        page.wait_for_timeout(200)


def zoomed(page, child, name, classic):
    """A fixed zoom too big for the window: the calculator's area scrolls to every edge."""
    child.select_option("#zoom", page.evaluate("[...$('zoom').options].at(-1).value"))
    page.wait_for_timeout(500)
    at = "() => [$('calc-pane').scrollLeft, $('calc-pane').scrollTop]"
    most = page.evaluate("() => { const p = $('calc-pane'); return [p.scrollWidth - p.clientWidth, p.scrollHeight - p.clientHeight]; }")
    check(min(most) > 20, f"{name}: the calculator is bigger than the window {most}")
    edges = page.evaluate("""() => { const p = $('calc-pane'), a = p.getBoundingClientRect(), out = [];
      p.scrollLeft = p.scrollTop = 0; let r = canvas.getBoundingClientRect(); out.push(r.left >= a.left - 1, r.top >= a.top - 1);
      p.scrollLeft = p.scrollTop = 1e5; r = canvas.getBoundingClientRect();
      out.push(r.right <= a.left + p.clientWidth + 1, r.bottom <= a.top + p.clientHeight + 1); p.scrollLeft = p.scrollTop = 0; return out; }""")
    check(all(edges), f"{name}: left, top, right and bottom edge can be reached {edges}")
    other = page.evaluate(BARS, "#calc-pane")
    check(not other, f"{name}: only the calculator's area scrolls {other}")
    box = child.locator("#calc-pane").bounding_box()
    child.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    child.mouse.wheel(0, 60)
    page.wait_for_timeout(600)
    check(page.evaluate(at)[1] > 0, f"{name}: the wheel scrolls {page.evaluate(at)}")
    if classic:
        for axis in (1, 0):
            page.evaluate("$('calc-pane').scrollLeft = $('calc-pane').scrollTop = 0")
            bar = page.evaluate("() => { const p = $('calc-pane'); return [p.offsetWidth - p.clientWidth, p.offsetHeight - p.clientHeight]; }")
            check(bar[1 - axis] > 5, f"{name}: a bar to drag {bar}")
            x = box["x"] + (box["width"] - bar[0] / 2 if axis else 40)
            y = box["y"] + (40 if axis else box["height"] - bar[1] / 2)
            child.mouse.move(x, y)
            child.mouse.down()
            child.mouse.move(x + (0 if axis else 60), y + (60 if axis else 0), steps=6)
            child.mouse.up()
            page.wait_for_timeout(200)
            check(page.evaluate(at)[axis] > 20, f"{name}: the mouse drags the {'upright' if axis else 'level'} bar {page.evaluate(at)}")
    child.select_option("#zoom", "fit")
    page.wait_for_timeout(400)


def website(context, base, name, classic):
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)[:200]))
    page.goto(base.rstrip("/") + "/#48gx")
    wait_condition(page, READY, timeout=120000)
    page.select_option("#zoom", "fit")
    button = '#tabs [data-tab="{}"]'.format
    size = (390, 610)
    for panels in ([], ["stackfiles"], ["settings"], ["printer"], ["keyboard", "debugger"]):
        for panel in panels:
            page.click(button(panel))
        page.wait_for_timeout(300)
        shown, kept = page.evaluate(SHOWN), page.evaluate("readPref('panels', 'none')")
        check(shown == panels or len(panels) > 1 and shown, f"{name}: the tab has {shown}")
        child = float_window(page, size)
        alone(page, child, f"{name}, {panels or 'no panel'} in the tab")
        if len(panels) == 1:   # something else open when it closes
            child.click(button("keyboard"))
            page.wait_for_timeout(300)
        back(page, child)
        check(page.evaluate(SHOWN) == shown and page.evaluate("readPref('panels', 'none')") == kept,
              f"{name}: the tab has {shown} again ({page.evaluate(SHOWN)})")
        for panel in shown:
            page.click(button(panel))
    child = float_window(page, size)
    for panel in ("stackfiles", "keyboard", "printer", "debugger", "settings"):
        over(page, child, f"{name} {panel}", lambda: child.click(button(panel)), panel, f'.side-panel[data-panel="{panel}"] .panel-close')
    child.click(button("keyboard"))
    child.click(button("settings"))
    check(page.evaluate(SHOWN) == ["settings"], f"{name}: a second panel takes the place of the first {page.evaluate(SHOWN)}")
    child.click("#b-appearance")
    child.wait_for_selector("#appearancedlg[open]")
    child.keyboard.press("Escape")
    page.wait_for_timeout(300)
    check(page.evaluate(SHOWN) == ["settings"] and not page.evaluate("$('appearancedlg').open"), f"{name}: Escape closes a dialog first")
    child.keyboard.press("Escape")
    # Made larger, the window has room for a panel beside the calculator; made small again, it is over it.
    child.click(button("keyboard"))
    child.set_viewport_size({"width": 1000, "height": 700})
    page.wait_for_timeout(500)
    apart = page.evaluate("$('side-pane').getBoundingClientRect().left >= $('calc-pane').getBoundingClientRect().right - 1")
    check(apart and not page.evaluate(BARS, ".side-panel"), f"{name}: in a wide window the panel stands beside the calculator")
    child.set_viewport_size({"width": size[0], "height": size[1]})
    page.wait_for_timeout(500)
    child.keyboard.press("Escape")
    page.wait_for_timeout(300)
    alone(page, child, f"{name}, small again")
    child.click("#b-collapse")
    page.wait_for_timeout(400)
    alone(page, child, f"{name}, toolbar hidden")
    child.click("#b-expand")
    page.evaluate("status('A notice long enough to take some lines in a small window. '.repeat(3), true)")
    page.wait_for_timeout(300)
    bars = page.evaluate(BARS, "#notices")
    check(not bars, f"{name}: nothing scrolls below a notice {bars}")
    zoomed(page, child, name, classic)
    for width, height in ((360, 480), (300, 400), (560, 300), (260, 700)):
        child.set_viewport_size({"width": width, "height": height})
        page.wait_for_timeout(300)
        bars = page.evaluate(BARS, "#notices, header")
        check(not bars, f"{name} {width}x{height}: nothing scrolls {bars}")
    back(page, child)
    check(not errors, f"{name}: no page errors {errors[:3]}")


def lite(context, folder, name):
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)[:200]))
    page.goto((folder / "42s.html").resolve().as_uri())
    wait_condition(page, READY, timeout=120000)
    child = float_window(page, (390, 610))
    alone(page, child, f"{name}, no panel in the tab")
    over(page, child, name, lambda: child.click("#stack-link"), "stack", "#stack-close")
    child.click("#stack-link")
    child.click("#about-link")
    child.keyboard.press("Escape")
    page.wait_for_timeout(300)
    check(page.evaluate(SHOWN) == ["stack"] and not page.evaluate("$('about').open"), f"{name}: Escape closes a dialog first")
    back(page, child)
    check(not page.evaluate(SHOWN), f"{name}: the tab has no panel, as before")
    page.click("#stack-link")
    kept = "() => localStorage.getItem(LITE.namespace + ':stack')"
    child = float_window(page, (390, 610))
    alone(page, child, f"{name}, panel in the tab")
    check(page.evaluate(kept) == "1", f"{name}: the tab's choice stays")
    child.click("#collapse-header")
    page.wait_for_timeout(400)
    alone(page, child, f"{name}, toolbar hidden")
    child.click("#expand-header")
    back(page, child)
    check(page.evaluate(SHOWN) == ["stack"] and page.evaluate(kept) == "1", f"{name}: the tab has its panel again")
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)
    check(page.evaluate(SHOWN) == ["stack"], f"{name}: in the tab Escape is the calculator's")
    check(not errors, f"{name}: no page errors {errors[:3]}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("url", nargs="?")
    parser.add_argument("--lite", type=Path)
    parser.add_argument("--browser", choices=("chromium", "firefox"), default="chromium")
    arguments = parser.parse_args()
    if bool(arguments.url) == bool(arguments.lite):
        parser.error("a URL or --lite FOLDER")
    classic = arguments.browser == "chromium"
    with sync_playwright() as playwright:
        browser = getattr(playwright, arguments.browser).launch(**({"ignore_default_args": ["--hide-scrollbars"]} if classic else {}))
        context = browser.new_context(viewport={"width": 1280, "height": 900})
        context.set_default_timeout(30000)
        context.add_init_script(STAND_IN)
        try:
            if arguments.lite:
                lite(context, arguments.lite, f"{arguments.browser} Lite")
            else:
                website(context, arguments.url, arguments.browser, classic)
        except Exception as error:
            check(False, f"{arguments.browser}: {type(error).__name__} {str(error).splitlines()[0][:250]}")
        browser.close()
    print(f"{passed} passed, {failures} failed, {arguments.browser}{', Lite' if arguments.lite else ''}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
