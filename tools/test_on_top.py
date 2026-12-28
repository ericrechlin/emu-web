#!/usr/bin/env python3
"""The On top window: the calculator alone, no scrollbars at Fit, and panels over the calculator.
GPL-2.0-or-later.

    python3 tools/test_on_top.py URL [--browser firefox]
    python3 tools/test_on_top.py --lite FOLDER [--browser firefox]

Putting a panel away and bringing it back is neither closing nor opening it: an
action that runs shows its result, and what was typed or chosen is still there.
Text typed in the small window keeps that panel open in the tab.

A normal window of the same site stands in for the browser's own small window.
Chromium runs with the classic scrollbars that take room, as on Windows. A panel
open in the tab must not come along, and must be back when the window closes. A
panel opened in the small window lies over the calculator, scrolls in itself and
closes with its button and with Escape. At a zoom too big for the window the
calculator's own area scrolls, also when its bar is dragged with the mouse. While
the calculator itself fits there is no bar, at display scalings of 100, 125 and
150 percent, and a bar for one direction brings none for the other.
"""
import argparse
import traceback
from pathlib import Path

from playwright.sync_api import sync_playwright

from browser_helpers import wait_condition

READY = "() => globalThis.__emuwebReady && C.docAvail() && faceLoading.hidden && Mod._emuIsAsleep()"
STAND_IN = """Object.defineProperty(window, 'documentPictureInPicture',
  { value: { requestWindow: async () => window.open() } });
Object.defineProperty(navigator, 'clipboard', { value: {
  readText: async () => { throw new Error('refused'); }, writeText: async () => {} } });"""
# attachDrive() waits for goOn(error).
HOLD = """() => { const real = window.attachDrive;
  window.attachDrive = async (...how) => { window.attachDrive = real;
    const error = await new Promise(resolve => { window.goOn = resolve; });
    if (error) throw new Error(error);
    return real(...how); }; }"""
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


def drives(page, child_of, name):
    """An HP-71B disk being attached while its panel goes out of sight, first refused, then done."""
    page.evaluate("""() => { Mod.FS.mkdirTree(HPIL_DIR); for (const n of ['A.DAT', 'B.DAT'])
      Mod.FS.writeFile(`${HPIL_DIR}/${n}`, new Uint8Array(65536)); renderDrives(); }""")
    for error in ("the disk is not readable", ""):
        page.select_option("#drive-image-0", label="B.DAT")
        page.select_option("#drive-image-1", label="B.DAT")   # chosen, but not attached
        page.check("#drive-ro-1")
        page.evaluate(HOLD)
        page.click("#drive-attach-0")
        wait_condition(page, "() => !!window.goOn")
        child = child_of()
        check(not page.evaluate(SHOWN), f"{name}: the panel is out of sight while the disk is attached")
        page.evaluate("error => { goOn(error); delete window.goOn; }", error)
        wait_condition(page, "() => !driveBusy")
        back(page, child)
        said, now = page.evaluate("[$('drive-message').textContent, $('drive-status-0').textContent]")
        check(error in said if error else not said, f"{name}: the panel has the message {said!r}")
        check(("B.DAT" in now) == (not error), f"{name}: the panel has the result {now!r}")
        if error:
            continue
        # The end of an action builds the list anew. After that nothing may.
        page.select_option("#drive-image-1", label="A.DAT")
        page.check("#drive-ro-1")
        chosen = "() => [$('drive-image-1').selectedOptions[0].text, $('drive-ro-1').checked]"
        child = child_of()
        child.click("#stack-link, #tabs [data-tab=stackfiles]")
        page.wait_for_timeout(300)
        inside = page.evaluate(chosen)
        back(page, child)
        check(inside == page.evaluate(chosen) == ["A.DAT", True], f"{name}: a disk chosen but not attached stays, {inside} {page.evaluate(chosen)}")


def paste_text(page, child, name):
    """Text typed into the HP-71B's Paste, which opens when the browser refuses the clipboard."""
    child.click("#b-paste")
    child.wait_for_selector("#paste-text")
    child.type("#paste-text", "12.5")
    back(page, child)
    text = page.locator("#paste-text")
    check(text.is_visible() and text.input_value() == "12.5", f"{name}: Paste is open in the tab with the text typed")
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)


def website_kept(context, base, name):
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)[:200]))
    size, button = (390, 610), '#tabs [data-tab="{}"]'.format
    page.goto(base.rstrip("/") + "/#71b")
    wait_condition(page, READY, timeout=120000)
    if page.evaluate(SHOWN) != ["stackfiles"]:
        page.click(button("stackfiles"))
    drives(page, lambda: float_window(page, size), f"{name} 71b")
    page.click(button("stackfiles"))

    fields = ("reg-d0", "mem-addr", "mem-write-text", "bp-add-text")
    values = "ids => ids.map(id => $(id).value)"
    typed = ["1234A", "2F400", "ABC", "0BEEF"]

    def write(where):
        for field, value in zip(fields, typed):
            where.fill(f"#{field}", value)

    page.click(button("debugger"))
    page.wait_for_timeout(500)
    write(page)
    page.evaluate("dbgTop = 0x1000")
    child = float_window(page, size)
    child.click(button("debugger"))
    page.wait_for_timeout(400)
    check(page.evaluate(values, fields) == typed, f"{name}: typed text shows in the small window {page.evaluate(values, fields)}")
    child.click(button("keyboard"))
    page.wait_for_timeout(300)
    back(page, child)
    check(page.evaluate(SHOWN) == ["debugger"] and page.evaluate(values, fields) == typed and page.evaluate("dbgTop") == 0x1000,
          f"{name}: typed text and the place in the listing are there again {page.evaluate(values, fields)}")
    page.click("#register-apply")
    page.wait_for_timeout(300)
    check(page.evaluate("JSON.parse(Mod.UTF8ToString(Mod._emuDbgDescribe())) && new Uint32Array(Mod.HEAPU8.buffer, Mod._emuDbgRegs(), 178)[1]") == 0x1234A,
          f"{name}: Apply writes what was typed")
    page.click(button("debugger"))   # a real close
    page.evaluate("cc('emuDbgSetReg', 'number', ['number', 'number'], [1, 0x54321])")
    page.click(button("debugger"))
    page.wait_for_timeout(400)
    check(page.evaluate("$('reg-d0').value") == "54321", f"{name}: after a real close the fields show the calculator's values")
    page.click(button("debugger"))

    # Typed in the small window, with none open in the tab.
    child = float_window(page, size)
    child.click(button("debugger"))
    page.wait_for_timeout(400)
    write(child)
    child.click(button("keyboard"))   # takes its place, and is not kept
    page.wait_for_timeout(300)
    back(page, child)
    check(page.evaluate(SHOWN) == ["debugger"] and page.evaluate(values, fields) == typed,
          f"{name}: the panel with text typed in the small window stays open {page.evaluate(SHOWN)} {page.evaluate(values, fields)}")
    # Open state, cancelled at the question: still the same calculator.
    state = page.evaluate("""() => { calculatorUsed = true; dbgTop = 0x1000;
      if (C.fileSaveAs('/tmp/on-top.e71') !== 1) throw new Error('not saved');
      return Array.from(Mod.FS.readFile('/tmp/on-top.e71')); }""")
    child = float_window(page, size)
    before = page.evaluate("[loadGen, calculatorGen]")
    child.set_input_files("#f-state", {"name": "on-top.e71", "mimeType": "application/octet-stream", "buffer": bytes(state)})
    child.wait_for_selector("#confirmdlg[open]")
    child.click("#confirm-cancel")
    page.wait_for_timeout(500)
    after = page.evaluate("[loadGen, calculatorGen]")
    back(page, child)
    check(after[0] > before[0] and after[1] == before[1], f"{name}: Open state was cancelled {before} {after}")
    check(page.evaluate(SHOWN) == ["debugger"] and page.evaluate(values, fields) == typed and page.evaluate("dbgTop") == 0x1000,
          f"{name}: after a cancelled Open state the typed text is there {page.evaluate(values, fields)} {page.evaluate('dbgTop')}")
    # A new calculator while the panel is out of sight: its registers, not the old ones.
    child = float_window(page, size)
    page.evaluate("async () => { await newCalculator(currentModel); }")
    wait_condition(page, READY, timeout=60000)
    back(page, child)
    page.wait_for_timeout(500)
    check(page.evaluate("$('reg-d0').value") != "1234A" and page.evaluate("dbgTop") is None, f"{name}: a new calculator renews the panel")
    page.click(button("debugger"))
    check(not page.evaluate(SHOWN), f"{name}: all closed again")
    child = float_window(page, size)
    child.click(button("stackfiles"))
    paste_text(page, child, f"{name} 71b")

    # Paper printed while the panel is out of sight.
    page.goto(base.rstrip("/") + "/#42s")
    page.reload()
    wait_condition(page, READY, timeout=120000)
    if page.evaluate(SHOWN) != ["printer"]:
        page.click(button("printer"))
    page.uncheck("#real-printer")
    page.wait_for_timeout(500)
    paper = "() => $('paper-holder').querySelector('canvas').height"
    before = page.evaluate(paper)
    child = float_window(page, size)
    page.evaluate("() => { printer.writeBytes(new TextEncoder().encode('ONE\\nTWO\\nTHREE\\n')); printerInkDirty = true; }")
    back(page, child)
    page.wait_for_timeout(300)
    check(page.evaluate(paper) > before, f"{name}: the paper has what was printed meanwhile ({before}, {page.evaluate(paper)})")
    page.click(button("printer"))
    check(not errors, f"{name}: no page errors {errors[:3]}")


def lite_kept(context, folder, name):
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)[:200]))
    page.goto((folder / "71b.html").resolve().as_uri())
    wait_condition(page, READY, timeout=120000)
    page.click("#stack-link")
    drives(page, lambda: float_window(page, (390, 610)), f"{name} 71b")
    chosen = "() => $('port-table').querySelector('[data-port=\"5\"]').value"
    port = '#port-table [data-port="5"]'
    page.select_option(port, "ram")
    child = float_window(page, (390, 610))
    child.click("#stack-link")
    inside = page.evaluate(chosen)
    back(page, child)
    check(inside == page.evaluate(chosen) == "ram", f"{name}: a module chosen but not applied stays ({inside}, {page.evaluate(chosen)})")
    # A module file that arrives while the panel is out of sight.
    child = float_window(page, (390, 610))
    page.evaluate("async () => { await addModuleFile(new File([new Uint8Array(4096)], 'ONTOP.BIN')); }")
    back(page, child)
    check(page.locator(port + ' option[value="file:ONTOP.BIN"]').count() == 1, f"{name}: a module file stored meanwhile is in the list")
    page.click("#stack-link")
    child = float_window(page, (390, 610))
    child.click("#stack-link")
    child.select_option(port, "ram")
    back(page, child)
    check(page.evaluate(SHOWN) == ["stack"] and page.evaluate(chosen) == "ram", f"{name}: a module chosen in the small window keeps the panel open")
    page.click("#stack-link")
    child = float_window(page, (390, 610))
    child.click("#stack-link")
    paste_text(page, child, f"{name} 71b")
    lite_cards(page, folder, f"{name} 48gx")
    check(not errors, f"{name}: no page errors {errors[:3]}")


def lite_cards(page, folder, name):
    """Apply waits until the calculator rests: moving the panel does not stop it, closing it does."""
    page.goto((folder / "48gx.html").resolve().as_uri())
    wait_condition(page, READY, timeout=120000)
    page.evaluate("""() => { const real = Mod._emuCardIdleMs; window.hold = false;
      Mod._emuCardIdleMs = () => window.hold ? 0 : real(); }""")
    writable, said = "cardsInfo().port2.write", "$('cards-status').textContent"

    def apply(where, hold):
        page.evaluate("hold => { window.hold = hold; }", hold)
        where.click("#cards-apply")
        page.wait_for_timeout(300)
        if where.locator("#confirmdlg[open]").count():
            where.click("#confirm-ok")
        page.wait_for_timeout(200)

    def finish():
        page.evaluate("() => { window.hold = false; }")
        wait_condition(page, "() => !$('cards-apply').disabled")

    if page.locator("#stack").is_hidden():
        page.click("#stack-link")
    page.evaluate("""() => { const size = cardSizes(cardsInfo().model, 2)[0];
      cardPending[2] = { name: 'on-top.bin', size, bytes: new Uint8Array(size * 2048) };
      cardControl(2, 'write').checked = true; renderCards(false); }""")
    apply(page, False)
    finish()
    check(page.evaluate(writable) == 1, f"{name}: a card that can be written is in port 2 {page.evaluate(said)!r}")

    page.uncheck("#card2-write")
    apply(page, True)
    check(page.evaluate("$('cards-apply').disabled"), f"{name}: Apply waits")
    child = float_window(page, (390, 610))
    finish()
    back(page, child)
    check(page.evaluate(writable) == 0 and "write-protected" in page.evaluate(said),
          f"{name}: Apply finishes while the panel is out of sight {page.evaluate(writable)} {page.evaluate(said)!r}")

    page.uncheck("#card2-write")
    page.check("#card2-write")
    apply(page, True)
    page.click("#stack-link")
    finish()
    check(page.evaluate(writable) == 0, f"{name}: a real close still cancels Apply")

    child = float_window(page, (390, 610))
    child.click("#stack-link")
    child.check("#card2-write")
    apply(child, True)
    back(page, child)
    check(not page.evaluate(SHOWN), f"{name}: the tab has no panel, as before")
    finish()
    page.click("#stack-link")
    check(page.evaluate(writable) == 1 and "write-enabled" in page.evaluate(said),
          f"{name}: Apply from the small window finishes in the tab {page.evaluate(writable)} {page.evaluate(said)!r}")


# The calculator's area: its room, the face, the bars it shows, and how far the face reaches past each edge at both ends.
AREA = """() => { const p = LITE ? surface.document.querySelector('main') : $('calc-pane'), s = surface.getComputedStyle(p);
  const a = p.getBoundingClientRect(), f = canvas.getBoundingClientRect();
  const across = s.overflowX !== 'hidden' && p.scrollWidth > p.clientWidth, down = s.overflowY !== 'hidden' && p.scrollHeight > p.clientHeight;
  const bar = [p.offsetWidth - p.clientWidth, p.offsetHeight - p.clientHeight], place = [Math.round(p.scrollLeft), Math.round(p.scrollTop)];
  p.scrollLeft = p.scrollTop = 0; const o = canvas.getBoundingClientRect();
  if (across) p.scrollLeft = 1e5; if (down) p.scrollTop = 1e5; const e = canvas.getBoundingClientRect();
  p.scrollLeft = p.scrollTop = 0;
  const past = [a.left - o.left, a.top - o.top, e.right - a.left - p.clientWidth, e.bottom - a.top - p.clientHeight].map(Math.round);
  return { room: [a.width, a.height], face: [f.width, f.height], across, down, bar, place, past }; }"""
SCALINGS = (1, 1.25, 1.5)


def sized(page, child, room):
    """Size the window until the calculator's area is the face plus room."""
    for _ in range(4):
        now, view = page.evaluate(AREA), child.viewport_size
        more = [round(now["face"][i] + room[i] - now["room"][i]) for i in (0, 1)]
        if not any(more):
            break
        child.set_viewport_size({"width": view["width"] + more[0], "height": view["height"] + more[1]})
        page.wait_for_timeout(300)
    return page.evaluate(AREA)


def website_margins(browser, base, name):
    """At a fixed zoom only the calculator itself asks for a bar, not its shadow: in the tab and in On top."""
    for scaling in SCALINGS:
        context = browser.new_context(viewport={"width": 1280, "height": 900}, device_scale_factor=scaling)
        context.set_default_timeout(30000)
        context.add_init_script(STAND_IN)
        for model in ("71b", "42s"):
            page = context.new_page()
            page.goto(base.rstrip("/") + f"/#{model}")
            wait_condition(page, READY, timeout=120000)
            page.evaluate("closeAllPanels(false)")
            margins(page, page, f"{name} tab {model} {round(scaling * 100)} %", 420)
            if model == "71b":   # the layout of a wide window
                margins(page, page, f"{name} wide tab {model} {round(scaling * 100)} %", 1100)
            page.set_viewport_size({"width": 1280, "height": 900})
            page.wait_for_timeout(300)
            child = float_window(page, (560, 560))
            margins(page, child, f"{name} On top {model} {round(scaling * 100)} %", 420)
            back(page, child)
            got = page.evaluate(AREA)
            check([got["across"], got["down"]] == [got["face"][i] > got["room"][i] + .5 for i in (0, 1)],
                  f"{name} {model} {round(scaling * 100)} %: back in the tab, bars only where needed {got}")
            page.close()
        context.close()


def margins(page, view, name, widest):
    """The largest zoom up to this width, in windows a little larger and smaller than the calculator."""
    for zoom in page.evaluate("[...$('zoom').options].map(o => o.value).filter(v => Number(v) > 0)"):
        before = page.evaluate("zoomPref")
        view.select_option("#zoom", zoom)
        page.wait_for_timeout(100)
        if page.evaluate(AREA)["face"][0] > widest:
            view.select_option("#zoom", before)
            break
    page.wait_for_timeout(200)
    # Room beyond the face, across and down, and the bars wanted.
    for room, wanted, text in (
            ((2, 2), (False, False), "2 pixels of room"), ((0, 0), (False, False), "no room to spare"),
            ((2, 40), (False, False), "2 pixels across"), ((40, 2), (False, False), "2 pixels down"),
            ((40, -40), (False, True), "too low"), ((-40, 40), (True, False), "too narrow"),
            ((17, -40), (False, True), "too low, 2 pixels beside the bar"), ((-40, 17), (True, False), "too narrow, 2 pixels beside the bar"),
            ((5, -40), (None, True), "too low, 5 pixels beside the bar"), ((-40, -40), (True, True), "too small"),
            ((2, 2), (False, False), "2 pixels of room again")):
        got = sized(page, view, room)
        if wanted[0] is None:   # Firefox may lay its bar over the page
            wanted = (got["bar"][0] > 5, True)
        off = [round(got["room"][i] - got["face"][i] - room[i], 2) for i in (0, 1)]
        check(max(map(abs, off)) <= 1, f"{name}, {text}: the window has the wanted size {off}")
        check((got["across"], got["down"]) == wanted, f"{name}, {text}: bars {got['across'], got['down']}, wanted {wanted}, {got}")
        check(max(got["past"]) <= 1, f"{name}, {text}: every edge of the calculator can be seen {got['past']}")
        if room in ((2, 2), (40, -40)):
            others = page.evaluate(BARS, "#calc-pane")
            check(not others, f"{name}, {text}: nothing else scrolls {others}")


def lite_margins(browser, folder, name):
    """Lite has no fixed zoom: its calculator fits at every size."""
    for scaling in SCALINGS:
        context = browser.new_context(viewport={"width": 1280, "height": 900}, device_scale_factor=scaling)
        context.set_default_timeout(30000)
        context.add_init_script(STAND_IN)
        for model in ("71b", "42s"):
            page = context.new_page()
            page.goto((folder / f"{model}.html").resolve().as_uri())
            wait_condition(page, READY, timeout=120000)
            child = float_window(page, (560, 560))
            for size in ((360, 610), (390, 610), (560, 330), (560, 300), (361, 333)):
                child.set_viewport_size({"width": size[0], "height": size[1]})
                page.wait_for_timeout(300)
                got, bars = page.evaluate(AREA), page.evaluate(BARS, None)
                check(not bars and not got["across"] and not got["down"] and max(got["past"]) <= 0,
                      f"{name} {model} {round(scaling * 100)} % {size}: no bar and the whole calculator {bars} {got['past']}")
            page.close()
        context.close()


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
        for part in ((lite, lite_kept) if arguments.lite else (website, website_kept)):
            context = browser.new_context(viewport={"width": 1280, "height": 900})
            context.set_default_timeout(30000)
            context.add_init_script(STAND_IN)
            try:
                if arguments.lite:
                    part(context, arguments.lite, f"{arguments.browser} Lite")
                elif part is website:
                    part(context, arguments.url, arguments.browser, classic)
                else:
                    part(context, arguments.url, arguments.browser)
            except Exception as error:
                line = [f.lineno for f in traceback.extract_tb(error.__traceback__) if f.filename == __file__][-1]
                check(False, f"{part.__name__}: {type(error).__name__} {str(error).splitlines()[0][:250]} (line {line})")
            context.close()
        try:
            if arguments.lite:
                lite_margins(browser, arguments.lite, f"{arguments.browser} Lite")
            else:
                website_margins(browser, arguments.url, arguments.browser)
        except Exception as error:
            line = [f.lineno for f in traceback.extract_tb(error.__traceback__) if f.filename == __file__][-1]
            check(False, f"margins: {type(error).__name__} {str(error).splitlines()[0][:250]} (line {line})")
        browser.close()
    print(f"{passed} passed, {failures} failed, {arguments.browser}{', Lite' if arguments.lite else ''}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
