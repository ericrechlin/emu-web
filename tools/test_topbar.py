#!/usr/bin/env python3
"""The top bar, side panel, dialogs, theme and messages. GPL-2.0-or-later.

    python3 tools/test_topbar.py http://127.0.0.1:PORT/ [--evidence DIR]

Chromium and Firefox at desktop and phone size, driven as a user drives the
page: clicks and keys.
"""
import argparse
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

parser = argparse.ArgumentParser()
parser.add_argument("base")
parser.add_argument("--evidence")
args = parser.parse_args()
BASE = args.base.rstrip("/") + "/"
failures = []


def check(ok, text):
    print(("PASS " if ok else "FAIL ") + text, flush=True)
    if not ok:
        failures.append(text)


def ready(page):
    page.wait_for_function("window.__emuwebReady === true", timeout=180000)
    time.sleep(2.5)


def shown(page):
    """The names of the bar's visible controls, left to right and top to bottom."""
    return page.evaluate("""() => [...document.querySelectorAll('header button, header select')]
        .filter(e => e.checkVisibility() && e.id !== 'calc')
        .map(e => e.getAttribute('aria-label'))""")


def no_scroll(page):
    return page.evaluate("""() => [document.documentElement.scrollWidth <= innerWidth,
        document.documentElement.scrollHeight <= innerHeight]""")


def face_in_view(page):
    return page.evaluate("""() => { const r = document.getElementById('screen').getBoundingClientRect();
        const a = document.getElementById('calc-pane').getBoundingClientRect();
        return r.left >= a.left - 1 && r.right <= a.right + 1 && r.top >= a.top - 1 &&
          r.bottom <= a.bottom + 1 && (r.width > .9 * a.width || r.height > .9 * a.height); }""")


RIGHT = ["Printer", "Theme: Auto", "Keyboard labels", "Reset", "Internal debugger", "Settings", "Help"]
LEFT = ["Collapse header", "Appearance", "Rotate", "Zoom"]


def close(tab):
    return f'.side-panel[data-panel="{tab}"] .panel-close'


def shown_panels(page):
    """The visible panels as [name, left, top, width], left to right."""
    return page.evaluate("""[...document.querySelectorAll('.side-panel:not([hidden])')].map(p => {
      const r = p.getBoundingClientRect();
      return [p.dataset.panel, Math.round(r.left), Math.round(r.top), Math.round(r.width)];
    }).sort((a, b) => a[2] - b[2] || a[1] - b[1])""")


def feedback(page, where, phone):
    """The top bar's order, the zoom shown, and no scrollbars at Fit."""
    home = page.locator("#b-home")
    check(not home.is_visible(), f"{where}: no name at the server's root")
    order = page.evaluate("""['b-collapse','b-home','calc','b-appearance','b-rotate','zoom']
      .map(id => document.getElementById(id)).filter(e => e.offsetParent)
      .map(e => [e.id, e.closest('#tabs') ? 1 : 0, Math.round(e.getBoundingClientRect().left)])""")
    check([o[0] for o in order if o[1]] == ["zoom"], f"{where}: Zoom is in the right-hand group {order}")
    check(page.evaluate("document.querySelector('#tabs').firstElementChild.contains(document.getElementById('zoom'))"),
          f"{where}: Zoom leads that group")
    for tab, gone in (("stackfiles", "#stack-block > h3"), ("keyboard", "#tab-keyboard > h3"),
                      ("debugger", None)):
        page.click(f'#tabs [data-tab="{tab}"]')
        if gone:
            check(not page.locator(gone).is_visible(), f"{where}: {tab} has one title")
        else:
            check(page.locator("#tab-debugger > h3").first.inner_text() == "DEBUGGER",
                  f"{where}: the debugger's first section is headed DEBUGGER")
        page.click(close(tab))
    if phone:
        return
    # One pixel at a time: the area never scrolls and the size only shrinks.
    for axis, start in (("width", 700), ("height", 800)):
        size, seen = {"width": 900, "height": 800}, []
        for value in range(start if axis == "height" else 1000, (start if axis == "height" else 1000) - 60, -1):
            size[axis] = value
            page.set_viewport_size(size)
            page.evaluate("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
            seen.append(page.evaluate("""(() => { const a = document.getElementById('calc-pane'),
              d = document.documentElement; return [getComputedStyle(a).overflow,
              d.scrollWidth - innerWidth, d.scrollHeight - innerHeight]; })()"""))
        bad = [s for s in seen if s[0] != "hidden" or s[1] > 0 or s[2] > 0]
        check(not bad, f"{where}: no scrollbars while the {axis} shrinks a pixel at a time {bad[:3]}")
    page.set_viewport_size({"width": 1280, "height": 800})
    time.sleep(.5)
    # Sized below the menu's smallest entry, the menu shows the size.
    least = min(float(v) for v in page.eval_on_selector_all("#zoom option", "o => o.map(e => e.value)")
                if v.replace(".", "").isdigit())
    handle = page.locator("#face-resize").bounding_box()
    frame = page.locator("#screen").bounding_box()
    page.mouse.move(handle["x"] + 8, handle["y"] + 8)
    page.mouse.down()
    page.mouse.move(frame["x"] + frame["width"] * .3, frame["y"] + frame["height"] * .3, steps=8)
    page.mouse.up()
    shown = page.evaluate("[document.getElementById('zoom').value, "
                          "document.getElementById('zoom').selectedOptions[0].textContent]")
    check(float(shown[0]) < least and shown[1].endswith("\u00d7"), f"{where}: the menu shows {shown}, below {least}")
    page.select_option("#zoom", "fit")


def custom_zoom(page, where):
    """A size between presets belongs between them, including on reload."""
    def ordered(want):
        values = page.locator("#zoom option").evaluate_all("opts => opts.map(o => o.value)")
        levels = list(map(float, values[2:]))
        selected = page.input_value("#zoom")
        check(values[:2] == ["smart", "fit"] and levels == sorted(set(levels))
              and selected in values and abs(float(selected) - want) < 1e-6,
              f"{where}: {want}× in size order {values}")

    page.select_option("#zoom", "1")
    page.locator("#face-resize").press("ArrowLeft")
    ordered(.9)
    page.reload()
    ready(page)
    ordered(.9)
    page.evaluate("setZoom('1.2', true)")
    ordered(1.2)
    page.select_option("#zoom", "fit")
    check(not page.locator("#zoom option[data-custom]").count(), f"{where}: Fit removes the extra size")


def key_labels(page, where):
    """Show keyboard mappings while the panel is open, and a table that shows
    only what differs."""
    check(page.locator(".key-label").count() == 0, f"{where}: no key names with the panel closed")
    page.click('#tabs [data-tab="keyboard"]')
    page.wait_for_selector(".key-label")
    boxes = page.evaluate("""(() => { const c = document.getElementById('screen').getBoundingClientRect();
      return [...document.querySelectorAll('.key-label')].map(e => { const r = e.getBoundingClientRect();
        return [e.textContent, r.left >= c.left - 1 && r.top >= c.top - 1 && r.left < c.right && r.top < c.bottom]; }); })()""")
    check(len(boxes) > 20 and all(inside for _, inside in boxes) and any(text.startswith("7") for text, _ in boxes),
          f"{where}: the keys carry their PC keys ({len(boxes)})")
    page.wait_for_selector("#kbd-table tr td")
    headings = page.locator("#kbd-table tr").first.locator("th").all_text_contents()
    check(headings[:2] == ["PC key", "Calculator"], f"{where}: Keyboard labels headings {headings}")
    check(page.inner_text("#keymap-labels-label").strip() == "Show keyboard mappings on the keys",
          f"{where}: keyboard mapping label")
    box = page.locator("#keymap-labels")
    check(box.is_checked() and box.is_enabled(), f"{where}: Show keyboard mappings starts checked")
    text = page.inner_text("#tab-keyboard")
    check("From " not in text and "in the order" not in text, f"{where}: no file name in the keyboard panel")
    same = page.evaluate("""[...document.querySelectorAll('#kbd-table tr')].slice(1).filter(tr => {
      const [plain, shifted] = tr.querySelectorAll('td'); if (!shifted) return false;
      const labels = td => [...td.querySelectorAll('.kbd-key,.kbd-name')].map(e => e.title || e.textContent).join();
      return labels(shifted) !== '' && labels(shifted) === labels(plain); }).length""")
    check(same == 0, f"{where}: no shifted entry repeats the unshifted one ({same})")
    box.uncheck()
    check(page.locator(".key-label").count() == 0, f"{where}: unchecking takes the labels off")
    page.reload()
    ready(page)
    time.sleep(1)
    check(page.locator("#keymap-labels").is_visible(), f"{where}: the open panel comes back")
    check(page.locator(".key-label").count() == 0 and not page.locator("#keymap-labels").is_checked(),
          f"{where}: off is remembered")
    page.locator("#keymap-labels").check()
    page.wait_for_selector(".key-label")
    page.click(close("keyboard"))
    check(page.locator(".key-label").count() == 0, f"{where}: closing the panel takes them off")


def dismiss_menus(page, where):
    """Escape that closes a menu must leave 56.00 on the HP 17BII."""
    page.focus("#screen")
    for key in ("F2", "Delete", "5", "6", "="):
        page.keyboard.press(key, delay=120)
    page.wait_for_function("Mod._emuIsAsleep()")
    page.wait_for_selector("#memory-recovery-toast", state="hidden")

    def lcd():
        return page.evaluate("""async () => {
          await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
          const {x, y, width, height} = lcdMatrix;
          const out = document.createElement('canvas');
          out.width = width;
          out.height = height;
          out.getContext('2d').drawImage(canvas, x, y, width, height, 0, 0, width, height);
          return out.toDataURL();
        }""")

    for control in ("calc", "zoom", "b-appearance", "b-reset", "b-help"):
        page.focus("#screen")
        before = lcd()
        if control in ("calc", "zoom"):
            page.locator("#" + control).press("Alt+ArrowDown")
        else:
            page.click("#" + control)
            page.wait_for_selector("#help-menu" if control == "b-help" else "dialog:modal")
        page.keyboard.down("Escape")
        reached = page.evaluate("heldKeys.size")
        page.keyboard.up("Escape")
        page.wait_for_function("!document.querySelector('dialog:modal') && $('help-menu').hidden")
        page.wait_for_timeout(350)
        check(not reached and lcd() == before, f"{where}: Escape closes {control} without changing the LCD")
        if control == "b-help":
            check(page.evaluate("document.activeElement.id === 'b-help'"), f"{where}: focus returns to Help")
            if args.evidence:
                page.screenshot(path=Path(args.evidence) / f"{where}-17bii-escape.png")
    page.focus("#screen")
    before = lcd()
    page.keyboard.press("Escape", delay=140)
    page.wait_for_timeout(350)
    check(lcd() != before, f"{where}: a separate Escape on the calculator still clears the number")


def help_menu(page, where):
    """Manuals for the model; KML log and About as dialogs."""
    page.click("#b-help")
    links = page.eval_on_selector_all("#help-manuals a", "links => links.map(a => [a.href, a.target, a.rel])")
    check(links and all(href.startswith("https://literature.hpcalc.org/items/") and target == "_blank"
                        and rel == "noopener" for href, target, rel in links), f"{where}: Help lists manuals {links[:2]}")
    sizes = page.eval_on_selector_all("#help-menu a, #help-menu button",
                                      "items => items.map(e => getComputedStyle(e).fontSize)")
    check(set(sizes) == {"14px"}, f"{where}: the menu has the page's font size {sizes}")
    inside = page.evaluate("""(() => { const r = document.getElementById('help-menu').getBoundingClientRect();
      return r.left >= 0 && r.right <= innerWidth && r.top >= 0 && r.bottom <= innerHeight; })()""")
    check(inside, f"{where}: the menu is on screen")
    page.keyboard.press("Escape")
    check(page.evaluate("document.activeElement.id === 'b-help'"), f"{where}: Escape returns to Help")
    for name, mark in (("kmllog", "#logtext"), ("about", "#about-model")):
        page.click("#b-help")
        page.click(f'#help-menu [data-dialog="{name}"]')
        check(page.locator(mark).is_visible() and page.evaluate(f"document.getElementById('{name}dlg').matches(':modal')")
              and not page.locator("#help-menu").is_visible() and not shown_panels(page),
              f"{where}: Help opens {name} as a dialog")
        page.click(f"#{name}dlg .title button")
        check(not page.locator(mark).is_visible(), f"{where}: {name} closes")


def second_feedback(browser, name):
    """The folder's name, no marked button, Fit (Smart) and wider key hit areas."""
    context = browser.new_context(viewport={"width": 1280, "height": 800})
    context.set_default_timeout(120000)
    context.add_init_script("""Object.defineProperty(navigator, 'vibrate',
      { configurable: true, value: () => { window.__presses = (window.__presses || 0) + 1; return true; } });""")
    page = context.new_page()
    # The page served from a folder.
    # fulfill, not continue_: Firefox takes a changed address as a redirect.
    context.route("**/some%20folder/**", lambda route: route.fulfill(response=route.fetch(
        url=route.request.url.replace("/some%20folder/", "/"))))
    page.goto(BASE + "some%20folder/?sessions=off#48gx")
    ready(page)
    home = page.locator("#b-home")
    check(home.inner_text() == "some folder" and home.get_attribute("href") == "../",
          f"{name}: the folder's name links up a level")
    page.focus("#b-collapse")
    page.keyboard.press("Tab")
    check(home.get_attribute("title") == "All emulators" and home.evaluate("e => e === document.activeElement"),
          f"{name}: All emulators follows Collapse header")
    page.keyboard.press("Tab")
    check(page.evaluate("document.activeElement.id === 'calc'"), f"{name}: the model follows All emulators")
    page.close()
    page = context.new_page()
    page.goto(BASE + "?sessions=off#48gx")
    ready(page)

    page.click('#tabs [data-tab="stackfiles"]')
    page.click('#tabs [data-tab="keyboard"]')
    page.click(close("keyboard"))
    page.click(close("stackfiles"))
    marked = page.eval_on_selector_all("#tabs button.active, #tabs button[aria-expanded=true]", "b => b.map(e => e.title)")
    check(not marked, f"{name}: no button stays marked with the panels closed {marked}")

    # A gap between two keys side by side, wide enough to have three thirds.
    gap = page.evaluate("""(() => {
      // The list gives each key's centre.
      const keys = __emuwebButtonRects().map(([id, [x, y, w, h]]) => [x - (w >> 1), y - (h >> 1), w, h]);
      const c = document.getElementById('screen'), r = c.getBoundingClientRect(), s = r.width / c.width;
      for (const a of keys) for (const b of keys) {
        const width = b[0] - a[0] - a[2], y = a[1] + a[3] / 2;
        if (b[1] === a[1] && width >= 12 && width < a[2] &&
            !keys.some(k => k !== a && k[0] >= a[0] + a[2] && k[0] < b[0] && y >= k[1] && y < k[1] + k[3]))
          return { near: [r.left + (a[0] + a[2] + width / 6) * s, r.top + y * s],
                   middle: [r.left + (a[0] + a[2] + width / 2) * s, r.top + y * s] };
      }
      return null; })()""")
    check(gap, f"{name}: two keys with a gap between them")

    def presses(point):
        before = page.evaluate("window.__presses || 0")
        page.mouse.click(*point, delay=150)
        time.sleep(0.3)
        return page.evaluate("window.__presses || 0") - before

    def expand(on):
        page.click("#b-settings")
        page.set_checked("#expand-keys", on)
        page.locator("#expand-keys").press("Escape")
        page.wait_for_function("document.getElementById('tab-settings').offsetWidth === 0")
        page.evaluate("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")

    check(page.is_checked("#expand-keys"), f"{name}: Expand key hit areas is on at first")
    near, middle = presses(gap["near"]), presses(gap["middle"])
    check(near >= 1 and middle == 0, f"{name}: just outside a key presses it, the middle of a gap does not {near} {middle}")
    check("held" not in page.text_content("#status").lower(), f"{name}: and the key is released")
    expand(False)
    check(presses(gap["near"]) == 0, f"{name}: just outside a key does nothing when off")
    page.reload()
    ready(page)
    check(not page.is_checked("#expand-keys"), f"{name}: the choice is remembered")
    expand(True)

    # Segments have no pixels: Fit (Smart) is Fit.
    for model in ("10b", "20s", "21s"):
        page.close()
        page = context.new_page()
        page.goto(BASE + "?sessions=off#" + model)
        ready(page)
        differ = []
        for width, height in ((1280, 800), (900, 731), (1000, 977), (390, 844)):
            page.set_viewport_size({"width": width, "height": height})
            sizes = []
            for choice in ("fit", "smart"):
                page.select_option("#zoom", choice)
                time.sleep(0.4)
                sizes.append(page.locator("#screen").bounding_box()["width"])
            if abs(sizes[0] - sizes[1]) > 0.5:
                differ.append((width, height, sizes))
        check(not differ, f"{name} {model}: Fit (Smart) equals Fit {differ}")
    context.close()


def appearance(browser, name, size):
    """Faceplate and variant, Compact, Snap, the 71B's groups and modules,
    Pause and Resume, the keyboard map and the question about a ROM's name."""
    context = browser.new_context(viewport=size)
    context.set_default_timeout(120000)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)[:200]))
    where = f"{name} {size['width']}x{size['height']}"

    def open_model(model):
        page.goto(BASE + "?sessions=off#" + model)
        page.reload()
        ready(page)

    def choices(group):
        return page.eval_on_selector_all(f"#{group} label", """labels => labels.map(l =>
          [l.textContent.trim(), l.firstChild.checked, l.firstChild.disabled])""")

    def face_is(kml):
        page.wait_for_function("kml => currentModel?.kml === kml && !emulatorSwitchPending", arg=kml)

    open_model("32sii")
    page.click("#b-appearance")
    check([c[0] for c in choices("faceplate-radios")] == ["Adaptive", "Photo"], f"{where}: faceplates")
    check([c[0] for c in choices("variant-radios")] == ["Default", "New style"], f"{where}: variants")
    check(not page.locator("#skin").is_visible(), f"{where}: the list is not shown beside the radios")
    page.check("#compact-mode")
    face_is("real32sii-adaptive-compact.kml")
    page.check('#variant-radios input[value="New Style"]')
    face_is("real32sii-new-adaptive-compact.kml")
    page.check('#faceplate-radios input[value="Photo"]')
    face_is("real32sii-new-xxxl.kml")
    page.wait_for_function("document.getElementById('zoom').title.includes('CSS pixels')")
    check(page.evaluate("$('zoom').title.includes(canvas.width + ' × ' + canvas.height + ' CSS pixels')"),
          f"{where}: 1× on a Photo face uses CSS pixels")
    check(not page.locator("#compact-label").is_visible() and not page.locator("#snap-label").is_visible(),
          f"{where}: a photo has no Compact and no Snap")
    page.check('#faceplate-radios input[value="Adaptive"]')
    face_is("real32sii-new-adaptive-compact.kml")
    check(page.is_checked("#compact-mode"), f"{where}: Compact is kept across faceplates")
    check(page.locator("#snap-label").is_visible() and page.is_checked("#snap-zoom"), f"{where}: Snap is on at first")
    page.uncheck("#snap-zoom")
    snapped = page.evaluate("""(() => { const level = adaptiveLevels[2].value;
      return faceDragZoom(zoomToFaceScale(level + 0.02), {}) === level; })()""")
    check(not snapped, f"{where}: a drag does not snap when off")
    page.check("#snap-zoom")
    snapped = page.evaluate("""(() => { const level = adaptiveLevels[2].value;
      return faceDragZoom(zoomToFaceScale(level + 0.02), {}) === level; })()""")
    check(snapped, f"{where}: a drag snaps when on")
    for button in ("#b-skin-load", "#b-rom-load"):
        with page.expect_file_chooser():
            page.click(button)
        check(True, f"{where}: {button} asks for a file")
    check(not page.locator("#b-skin-remove").is_visible(), f"{where}: nothing to remove")
    page.keyboard.press("Escape")

    open_model("10b")
    page.click("#b-appearance")
    check(not page.locator("#snap-label").is_visible(), f"{where}: no Snap on a segment display")
    page.keyboard.press("Escape")

    # A ROM under another name: the page asks, and keeping the name keeps it.
    asked = []
    page.on("dialog", lambda dialog: (asked.append(dialog.message), dialog.dismiss()))
    page.set_input_files("#f-rom", files=[{"name": "mine.rom", "mimeType": "application/octet-stream",
                                           "buffer": bytes(4096)}])
    page.wait_for_selector("#confirmdlg[open]")
    check("HP10B" in page.text_content("#confirmdlg").upper() and not asked, f"{where}: the page asks about the ROM's name")
    page.locator("#confirm-cancel").filter(has_text="Keep mine.rom").click()
    page.wait_for_function("userRoms.has('mine.rom')")

    def shown(*ids):
        return [i for i in ids if page.locator(f"#{i}").is_visible()]

    files_items = ("hpil-group", "hpil-drives", "b-rom-load", "ls-copy")
    open_model("71b")
    page.click("#b-appearance")
    check(not shown(*files_items), f"{where}: HP-IL, Load ROM and Copy screen text are not in 71B Appearance "
          f"{shown(*files_items)}")
    page.keyboard.press("Escape")
    page.click('#tabs [data-tab="stackfiles"]')
    check(shown(*files_items) == ["hpil-group", "hpil-drives", "b-rom-load"],
          f"{where}: HP-IL and Load ROM are in Files {shown(*files_items)}")
    page.click(close("stackfiles"))
    page.click("#b-appearance")
    # "Default" is the photo's one variant, not to be had on the Adaptive face.
    check([(c[0], c[2]) for c in choices("variant-radios")] == [("Default", True), ("1:1 screen", False),
          ("4:5 screen", False), ("7:9 screen", False)], f"{where}: screens")
    page.check('#faceplate-radios input[value="Large Screen"]')
    face_is("real71b-terminal.kml")
    check(page.locator("#large-screen-group #ls-size").is_visible(), f"{where}: the Large Screen group appears")
    check(page.evaluate("document.getElementById('ls-copy').closest('#tab-stackfiles') !== null && "
                        "!document.getElementById('ls-copy').hidden"), f"{where}: Copy screen text is in Files")
    check(page.evaluate("document.getElementById('status-line').closest('dialog')?.id") == "appearancedlg",
          f"{where}: messages show inside the open dialog")
    page.keyboard.press("Escape")
    check(page.evaluate("!document.querySelector('.key-label')"), f"{where}: no key labels on the Large Screen")
    page.click('#tabs [data-tab="keyboard"]')
    page.select_option("#kbd-map", "1")
    page.wait_for_function("document.getElementById('ls-dos').checked && "
                           "document.getElementById('kbd-source').textContent.includes('Emu71/DOS') && "
                           "[...document.querySelectorAll('#kbd-table tr:first-child th')].map(h => h.textContent)"
                           ".join('|') === 'PC key|Calculator'")
    check(True, f"{where}: the keyboard map is chosen in Keyboard labels")
    table = page.text_content("#kbd-table")
    check("Ctrl+Z" not in table and "leaves" not in table, f"{where}: no quit command in the Emu71/DOS key table")
    page.select_option("#kbd-map", "0")
    page.click(close("keyboard"))
    page.click('#tabs [data-tab="modules"]')
    summary = page.inner_text("#module-summary")
    check("Port 0" in summary and "HP-IL" in summary and page.locator("#b-ports").is_visible(),
          f"{where}: Modules reports the ports")
    page.click("#b-ports")
    check(page.locator("#portdlg").is_visible(), f"{where}: and opens their settings")
    page.keyboard.press("Escape")
    page.click(close("modules"))

    open_model("48gx")
    page.click('#tabs [data-tab="debugger"]')
    check(page.inner_text("#dbg-run") == "Pause", f"{where}: the debugger pauses")
    page.click("#dbg-run")
    page.wait_for_function("document.getElementById('dbg-run').textContent === 'Resume'")
    button = page.locator('#tabs [data-tab="debugger"]')
    check("paused" in (button.get_attribute("class") or "") and button.get_attribute("title").endswith("(paused)"),
          f"{where}: the button says it is paused")
    page.click(close("debugger"))
    page.click("#screen", position={"x": 3, "y": 3})
    check("paused" in page.text_content("#status"), f"{where}: a press says where Resume is")
    page.click('#tabs [data-tab="debugger"]')
    page.click("#dbg-run")
    page.wait_for_function("!document.querySelector('#tabs button.paused')")
    check(page.inner_text("#dbg-run") == "Pause", f"{where}: and resumes")
    check(not errors, f"{where}: no page errors {errors[:3]}")
    context.close()


# The list as it stands (rows and key pictures), then the list built anew.
KEYBOARD_VIEW = """async () => {
  const view = () => [...document.querySelectorAll('#kbd-table tr')].map(r => r.textContent).join('|') + '#' +
    [...document.querySelectorAll('#kbd-table canvas')].map(c => {
      const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let h = 0;
      for (let i = 0; i < d.length; i += 16) h = (h * 31 + (d[i] >> 4)) | 0;
      return h; }).join();
  const shown = view(), box = !document.getElementById('keymap-labels').disabled,
    labels = document.querySelectorAll('.key-label').length;
  await renderKeyboardTab();
  return {same: shown === view(), rows: document.querySelectorAll('#kbd-table tr').length, box, labels};
}"""


def keyboard_and_ports(browser, name, size):
    """The Keyboard labels panel follows the calculator through switches, opens
    wide enough, and names the keys large; the 71B's ports and files."""
    context = browser.new_context(viewport=size)
    context.set_default_timeout(120000)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)[:200]))
    where = f"{name} {size['width']}x{size['height']}"
    page.goto(BASE + "?sessions=off#32sii")
    ready(page)
    page.click('#tabs [data-tab="keyboard"]')
    page.wait_for_selector("#kbd-table tr td")
    wrong = []
    for model in ("emu42/10B", "emu48/39G", "emu42/22S", "emu28/28C", "emu48/48GX", "emu42/21S",
                  "emu71/71B", "emu48/50g", "emu42/32SII", "emu48/39G"):
        page.evaluate("v => { const c = document.getElementById('calc'); c.value = v; c.onchange(); }", model)
        page.wait_for_function("m => currentModel?.modelId === m && !emulatorSwitchPending", arg=model.split("/")[1])
        time.sleep(3)
        state = page.evaluate(KEYBOARD_VIEW)
        if not (state["same"] and state["box"] and state["rows"] > 5 and state["labels"] > 20):
            wrong.append((model, state))
    check(not wrong, f"{where}: the list and the key names follow the calculator {wrong}")
    fit = page.evaluate("""(() => { const b = document.querySelector('#tab-keyboard').closest('.panel-body, #side-pane');
      return [document.getElementById('kbd-table').offsetWidth, b.clientWidth, b.scrollWidth]; })()""")
    check(fit[2] <= fit[1] and fit[0] < fit[1], f"{where}: the whole table shows without scrolling {fit}")

    page.goto(BASE + "?sessions=off#71b")
    page.reload()
    ready(page)
    time.sleep(2)
    sizes = page.eval_on_selector_all(".key-label > span", "l => l.map(e => e.getBoundingClientRect().height)")
    key = page.evaluate("""(() => { const c = document.getElementById('screen'), h = faceButtonRects();
      const all = [...h.values()].map(r => r[3]).sort((a, b) => a - b);
      return all[all.length >> 1] * c.clientHeight / c.height; })()""")
    check(sizes and sorted(sizes)[len(sizes) // 2] > .4 * key, f"{where}: key names are about half a key high")
    page.evaluate("(() => { const s = document.getElementById('skin'); s.value = 'real71b-terminal.kml'; s.onchange(); })()")
    page.wait_for_function("currentModel?.kml === 'real71b-terminal.kml' && !emulatorSwitchPending")
    time.sleep(3)
    state = page.evaluate(KEYBOARD_VIEW)
    check(state["box"] and state["labels"] > 20, f"{where}: key names on the Large Screen {state}")
    page.click(close("keyboard"))

    page.click('#tabs [data-tab="stackfiles"]')
    top = page.evaluate("""(() => { const t = document.getElementById('tab-stackfiles').getBoundingClientRect();
      return document.getElementById('b-load').getBoundingClientRect().top - t.top; })()""")
    check(top < 160, f"{where}: Load program is at the top of Files ({top:.0f})")
    page.click(close("stackfiles"))

    page.click('#tabs [data-tab="modules"]')
    page.click("#b-ports")
    page.select_option('select[data-port="0"]', "ram")
    box = page.evaluate("""(() => { const d = document.getElementById('portdlg');
      return [d.clientWidth, d.scrollWidth, innerWidth]; })()""")
    check(box[1] <= box[0] and box[0] >= min(800, box[2] - 40), f"{where}: the port dialog is wide {box}")
    with page.expect_file_chooser() as chooser:
        page.select_option('select[data-port="3"]', "upload")
    chooser.value.set_files(files=[{"name": "MINE.BIN", "mimeType": "application/octet-stream",
                                    "buffer": bytes(32768)}])
    page.wait_for_selector('select[data-port-type="3"]')
    check(page.input_value('select[data-port="0"]') == "ram" and
          page.input_value('select[data-port="3"]') == "file:MINE.BIN", f"{where}: a chosen file fills its port")
    page.select_option('select[data-port-type="3"]', "HRD")
    check(page.locator('select[data-port-addr="3"]').is_visible(), f"{where}: and can be hard-wired (HRD)")
    check(not errors, f"{where}: no page errors {errors[:3]}")
    context.close()


# Names keep their capitals; every other button, label and heading is in sentence case.
TITLE_CASE = r"""() => {
  const names = /HP 82161A Cassette|HP 9114B Disc|HP-71B Files|Fit \(Smart\)|Large Screen|JetBrains Mono|Emu71 Terminal Code|Emu\d\d\+?|Windows|Android|HP-IL|HP[- ]?\S+|F\d+|Ctrl\+Shift\+Left Arrow|(Up|Down|Left|Right) (Arrow|Shift)|Page (Up|Down)|Caps Lock|(Num|Scroll) Lock|MiB|Ctrl|Doslink|^Width of .*|Christoph Gießelink|Eric Rechlin|Sébastien Carlier|Cyrille de Brébisson/g;
  const found = new Set();
  for (const el of document.querySelectorAll('button, label, legend, h2, h3, summary, [aria-label], [title], option')) {
    if (el.closest('#skin, #calc, #ls-font, #port-table, #helpmenu, #b-home')) continue;
    // the register panel's text is the calculator's data, not a label
    const own = el.id === 'stack-regs' ? '' : [...el.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent).join(' ');
    for (const text of [own, el.getAttribute('aria-label'), el.getAttribute('title')]) {
      const first = (text || '').replace(/\s+/g, ' ').trim().split(/(?<=[.:;])\s/);
      for (const sentence of first)
        if (!sentence.startsWith("Eric's Real") && /\S\s+\(?[A-Z][a-z]+/.test(sentence.replace(names, 'x'))) found.add(sentence.slice(0, 90));
    }
  }
  return [...found];
}"""


def labels_and_lists(browser, name, size):
    """Sentence case, and the debugger's lists as tall as their panel allows."""
    context = browser.new_context(viewport=size)
    context.set_default_timeout(120000)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)[:200]))
    where = f"{name} {size['width']}x{size['height']}"
    found = set()
    for model in ("48gx", "71b", "42s", "32sii", "50g"):
        page.goto(BASE + "?sessions=off#" + model)
        page.reload()
        ready(page)
        for button in page.locator("#tabs button[data-tab]:visible").all():
            button.click()
        found.update(page.evaluate(TITLE_CASE))
    check(not found, f"{where}: buttons and labels are in sentence case {sorted(found)[:12]}")

    page.goto(BASE + "?sessions=off#48gx")
    page.evaluate("localStorage.clear()")
    page.reload()
    ready(page)
    page.click('#tabs [data-tab="debugger"]')
    page.click("#dbg-run")
    time.sleep(2)
    measure = """() => ['disassembly', 'mem-dump', 'registers'].map(id => { const b = document.getElementById(id),
      s = getComputedStyle(b), line = parseFloat(s.lineHeight) || parseFloat(s.fontSize) * 1.2;
      return {id, height: b.clientHeight, content: b.scrollHeight, line,
              lines: b.textContent.trim().split('\\n').length}; })"""
    boxes = {b["id"]: b for b in page.evaluate(measure)}
    for key in ("disassembly", "mem-dump"):
        b = boxes[key]
        check(b["content"] <= b["height"] + b["line"] and b["lines"] * b["line"] > b["height"] - 2.5 * b["line"],
              f"{where}: {key} fills its box and no more {b}")
    check(boxes["registers"]["content"] <= boxes["registers"]["height"] + 2, f"{where}: every register shows")
    if size["width"] > 720:
        page.set_viewport_size({"width": size["width"], "height": 1500})
        time.sleep(2)
        tall = {b["id"]: b for b in page.evaluate(measure)}
        rest = page.evaluate("""(() => { const p = document.querySelector('[data-panel=debugger] .panel-body');
          return p.getBoundingClientRect().bottom - p.lastElementChild.getBoundingClientRect().bottom; })()""")
        check(tall["disassembly"]["lines"] > boxes["disassembly"]["lines"] + 5 and rest < 30,
              f"{where}: a taller window shows more, with no blank space below ({rest:.0f})")
    page.click("#dbg-run")
    check(not errors, f"{where}: no page errors {errors[:3]}")
    context.close()


def panels(page, where, phone):
    """Several panels at once, their widths and what is remembered."""
    button = lambda tab: page.click(f'#tabs [data-tab="{tab}"]')
    names = lambda: [p[0] for p in shown_panels(page)]
    button("stackfiles")
    button("keyboard")
    check(names() == ["stackfiles", "keyboard"], f"{where}: a second panel joins at the right {names()}")
    if phone:
        a, b = shown_panels(page)
        check(a[3] == b[3] == 390 and b[2] > a[2], f"{where}: panels stack at full width {a} {b}")
        button("stackfiles")
        button("keyboard")
        return
    time.sleep(.5)
    check(all(no_scroll(page)) and face_in_view(page), f"{where}: two panels leave the calculator in view")
    button("printer")
    check(names() == ["keyboard", "printer"], f"{where}: the oldest panel makes room {names()}")
    button("printer")

    width = lambda: shown_panels(page)[0][3]
    grip = page.locator('.side-panel[data-panel="keyboard"] .panel-grip')
    start = width()
    grip.focus()
    page.keyboard.press("ArrowLeft")
    check(width() == start + 16, f"{where}: Left widens a panel by a step ({start} to {width()})")
    page.keyboard.press("ArrowRight")
    page.keyboard.press("ArrowRight")
    check(width() == max(256, start - 16), f"{where}: Right narrows it ({width()})")
    box = grip.bounding_box()
    page.mouse.move(box["x"] + 3, box["y"] + 200)
    page.mouse.down()
    page.mouse.move(box["x"] - 97, box["y"] + 200, steps=5)
    page.mouse.up()
    dragged = width()
    check(abs(dragged - max(256, start - 16) - 100) <= 4, f"{where}: dragging the grip sets the width ({dragged})")
    button("stackfiles")
    page.reload()
    ready(page)
    after = shown_panels(page)
    check([p[0] for p in after] == ["keyboard", "stackfiles"] and after[0][3] == dragged,
          f"{where}: open panels, order and width are remembered {after}")
    page.locator('.side-panel[data-panel="keyboard"] .panel-grip').dblclick()
    check(width() == start, f"{where}: double-click restores the width ({width()})")
    page.set_viewport_size({"width": 760, "height": 800})
    time.sleep(.5)
    check(names() == ["stackfiles"], f"{where}: a narrower window keeps what fits {names()}")
    page.set_viewport_size({"width": 1280, "height": 800})
    button("stackfiles")
    check(not names(), f"{where}: all panels closed {names()}")


def settings_with_tools(browser, name):
    """Opening Settings, including on reload, leaves the slider and the face in reach."""
    with browser.new_context(color_scheme="dark", has_touch=True) as context:
        page = context.new_page()
        for tool, w, h in (("printer", 390, 844), ("stackfiles", 640, 360)):
            page.set_viewport_size({"width": w, "height": h})
            page.goto(BASE + "?sessions=off#48gx")
            ready(page)
            page.tap(f'#tabs [data-tab="{tool}"]')
            page.tap("#b-settings")
            for step in ("open", "reload"):
                if step == "reload":
                    page.reload()
                    ready(page)
                page.evaluate("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
                where = f"{name} {w}x{h} Settings with {tool} on {step}"
                reached = page.evaluate("""() => ['speed-range', 'screen'].map(id => {
                  const e = document.getElementById(id), r = e.getBoundingClientRect();
                  return r.width > 0 && r.height > 0 && r.top >= 0 && r.bottom <= innerHeight &&
                    document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2) === e;
                })""")
                check(all(reached) and page.is_visible("#tab-" + tool), f"{where}: speed and face {reached}")
                check(face_in_view(page), f"{where}: the whole keypad fits inside the calculator pane")
                if args.evidence:
                    page.screenshot(path=Path(args.evidence) / f"{name}-{tool}-{step}.png")
            page.tap("#b-settings")
            page.tap(f'#tabs [data-tab="{tool}"]')
            check(not shown_panels(page), f"{name}: both panels close")


def slow_replacement(browser, name):
    """Hold the outgoing backup after confirmation. No late keys or edits can be accepted."""
    with browser.new_context(viewport={"width": 1600, "height": 1000}) as context:
        page = context.new_page()
        page.goto(BASE + "#48gx")
        ready(page)
        page.click('[data-tab="debugger"]')
        page.click("#b-settings")
        with page.expect_download() as download:
            page.click("#b-save")
        state = download.value.path().read_bytes()
        for action in ("Open state", "Resume state", "Factory reset", "Switch model"):
            page.focus("#screen")
            page.keyboard.down("7")
            check(page.evaluate("heldKeys.size === 1"), f"{name} {action}: calculator accepts input before backup")
            page.keyboard.up("7")
            switch = action == "Switch model"
            page.evaluate("""switching => {
              const backup = switching ? 'saveBeforeSwitch' : 'preserveCards';
              const save = window[backup];
              window[backup] = async () => {
                window[backup] = save;
                const ok = await save();
                await new Promise(resolve => { window.finishBackup = resolve; });
                return ok;
              };
              window.oldIdentity = identityGen;
            }""", switch)
            if switch:
                page.focus("#calc")
                page.select_option("#calc", "emu48/48SX")
            elif action == "Factory reset":
                page.click("#b-reset")
                page.click("#b-new")
            else:
                page.click("#b-settings")
                if action == "Open state":
                    with page.expect_file_chooser() as picker:
                        page.click("#b-open")
                    picker.value.set_files(dict(name="test.e48", mimeType="application/octet-stream", buffer=state))
                else:
                    page.click("#b-resume")
            if not switch:
                page.click("#confirm-ok")
            page.wait_for_function("!!window.finishBackup && !$('confirmdlg').open")
            page.keyboard.down("8")
            check(page.evaluate("!heldKeys.size"), f"{name} {action}: a late key cannot reach the old calculator")
            page.keyboard.up("8")
            page.evaluate("$('mem-write-text').focus()")
            before = page.input_value("#mem-write-text")
            page.keyboard.insert_text("AB")
            check(page.input_value("#mem-write-text") == before, f"{name} {action}: late edit blocked")
            page.evaluate("finishBackup(); delete window.finishBackup")
            page.wait_for_function("identityGen !== oldIdentity && !stackStartup && C.docAvail()")
            page.wait_for_function("!$('screen').closest('[inert]')")
            if switch:
                check(page.evaluate("currentModel.modelId === '48SX'"), f"{name}: the new model is running")
                check(page.evaluate("document.activeElement.id === 'screen'"),
                      f"{name}: focus returns from the model list to the calculator")
            else:
                check(page.evaluate("document.activeElement.id === 'screen'"),
                      f"{name} {action}: the focus returns to the calculator")
            page.keyboard.down("9")
            check(page.evaluate("heldKeys.size === 1"), f"{name} {action}: replacement accepts input")
            page.keyboard.up("9")


def desktop_and_phone(browser, name, size):
    phone = size[0] < 720
    context = browser.new_context(viewport={"width": size[0], "height": size[1]})
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)[:200]))
    page.goto(BASE + "#48gx")
    ready(page)
    where = f"{name} {size[0]}x{size[1]}"

    names = shown(page)
    rotate = ["Rotate"] if "Rotate" in names else []
    want = LEFT[:2] + rotate + ["Zoom", "Stack and cards"] + RIGHT
    if page.evaluate("!!window.documentPictureInPicture?.requestWindow"):
        want.insert(want.index("Settings"), "On top")
        check(page.get_by_role("button", name="On top", exact=True).get_attribute("title") == "On top",
              f"{where}: On top has a tooltip")
    check(names == want, f"{where}: controls and their order {names}")
    page.focus("#b-collapse")
    visited = []
    for _ in want:
        page.keyboard.press("Tab")
        visited.append(page.evaluate("document.activeElement.getAttribute('aria-label')"))
    check(visited == ["Calculator model"] + want[1:], f"{where}: Tab follows the controls {visited}")
    check(page.inner_text("#model-short") == "HP 48GX", f"{where}: the closed model menu reads the short number, spelled as in its full name")
    check("48GX RPL" in page.locator("#calc option:checked").inner_text(), f"{where}: its list reads full names")
    check(page.locator("header h1").count() == 0, f"{where}: no site name")
    check(all(no_scroll(page)), f"{where}: the page does not scroll")
    check(face_in_view(page), f"{where}: the calculator fills its area without crossing it")
    check(page.input_value("#zoom") == "fit", f"{where}: a new visitor gets Fit")
    if args.evidence:
        page.screenshot(path=f"{args.evidence}/topbar-{name}-{size[0]}.png")

    # The model menu loads another model, and the names follow it.
    page.select_option("#calc", "emu42/42S")
    page.wait_for_function("document.getElementById('model-short').textContent === 'HP-42S'", timeout=180000)
    time.sleep(2.5)
    check(page.get_attribute('#tabs [data-tab="stackfiles"]', "aria-label") == "Stack and registers",
          f"{where}: the stack button takes the model's panel name")

    # A panel button opens its panel; a second press and Close close it.
    for tab, title in (("stackfiles", "Stack and registers"), ("printer", "Printer"),
                       ("keyboard", "Keyboard labels"), ("debugger", "Internal debugger"), ("settings", "Settings")):
        button = page.locator(f'#tabs [data-tab="{tab}"]')
        button.click()
        ok = (page.locator("#side-pane").is_visible() and page.inner_text(f"#panel-title-{tab}") == title
              and button.get_attribute("aria-expanded") == "true" and page.locator(f"#tab-{tab}").is_visible())
        check(ok, f"{where}: {title} opens")
        if tab == "debugger":
            check(page.locator("#tab-memory").is_visible() and page.locator("#mem-read").is_visible(),
                  f"{where}: the debugger panel has Memory")
        if not phone or tab == "settings":
            time.sleep(.5)
            check(all(no_scroll(page)) and face_in_view(page), f"{where}: {title} leaves room for the calculator")
        button.click()
        check(not page.locator("#side-pane").is_visible(), f"{where}: {title} closes from its button")
    page.click('#tabs [data-tab="keyboard"]')
    page.click(close("keyboard"))
    check(not page.locator("#side-pane").is_visible(), f"{where}: Close closes the panel")
    check(page.evaluate("document.activeElement.id") == "screen", f"{where}: the calculator has the focus again")
    page.click('#tabs [data-tab="keyboard"]')
    page.locator(close("keyboard")).focus()
    page.keyboard.press("Escape")
    check(not page.locator("#side-pane").is_visible(), f"{where}: Escape closes the focused panel")

    # Help's menu.
    help_menu(page, where)
    feedback(page, where, phone)
    key_labels(page, where)
    panels(page, where, phone)

    # Dialogs.
    page.click("#b-appearance")
    check(page.locator("#faceplate-radios input").count() >= 1 and page.locator("#faceplate-group").is_visible(),
          f"{where}: Appearance has the faceplate choices")
    page.keyboard.press("Escape")
    page.locator("#b-settings").press("Enter")
    check(page.evaluate("document.activeElement.id === 'speed-range'"), f"{where}: Enter reaches Speed")
    for control in ("#speed-range", "#expand-keys", "#b-save", "#b-open", "#b-resume"):
        check(page.locator("[data-panel=settings] " + control).is_visible(), f"{where}: Settings has {control}")
    check(not page.locator("dialog:modal").count(), f"{where}: Settings leaves the calculator usable")
    page.focus("#screen")
    page.keyboard.down("7")
    check(page.evaluate("heldKeys.size === 1"), f"{where}: a calculator key works with Settings open")
    page.keyboard.up("7")
    page.keyboard.press("Escape")
    check(page.is_visible("#tab-settings"), f"{where}: Escape on the calculator leaves Settings alone")
    page.locator("#speed-range").press("ArrowRight")
    check(page.evaluate("document.activeElement.id === 'speed-range'"), f"{where}: slider keeps keyboard focus")
    page.keyboard.press("ArrowLeft")
    beep = page.locator("#b-sound")
    check(beep.is_visible(), f"{where}: Play calculator beeps on a model with a beeper")
    check(page.inner_text("#beep-label").strip() == "Play calculator beeps" and
          page.inner_text("#speed-value") == "1× real time", f"{where}: sound and speed labels")
    with page.expect_download() as download:
        page.click("#b-save")
    check(download.value.suggested_filename.startswith("state."), f"{where}: Save state as downloads")
    check(not page.locator("#tab-settings").is_visible(), f"{where}: Settings closes on an action")

    # Reset offers both kinds; each asks first, and Cancel keeps the calculator.
    for control, kind in (("#b-new", "Factory reset"), ("#b-soft-reset", "Reset")):
        page.click("#b-reset")
        check(page.inner_text(control) == kind, f"{where}: the dialog offers {kind}")
        page.click(control)
        check(page.locator("#confirmdlg").is_visible() and not page.locator("#resetdlg").is_visible(),
              f"{where}: {kind} asks first")
        page.keyboard.press("Escape")
        check(not page.locator("#confirmdlg").is_visible(), f"{where}: {kind} can be cancelled")

    # The message has a row below the tools. Its text remains after dismissal.
    page.click("#b-reset")
    page.click("#b-new")
    page.keyboard.press("Escape")
    line = "#status-line"
    # Escape closes the dialog before its close handler sets the message.
    message = "Factory reset cancelled — memory kept"
    page.locator(line + ".shown").filter(has_text=message).wait_for(timeout=3000)
    check(page.text_content("#status") == message and page.locator(line).is_visible(),
          f"{where}: a message pops up")
    time.sleep(.4)
    def clear_of_controls(selector):
        return page.evaluate("""selector => {
          const box = document.querySelector(selector).getBoundingClientRect();
          return box.height > 0 && box.top >= document.querySelector('header').getBoundingClientRect().bottom - .5
            && box.bottom <= document.querySelector('main').getBoundingClientRect().top + .5
            && box.left >= 0 && box.right <= innerWidth;
        }""", selector)
    check(clear_of_controls(line), f"{where}: between toolbar and calculator")
    page.wait_for_selector(line, state="hidden", timeout=8000)
    check(page.text_content("#status") == message, f"{where}: and leaves")
    page.click("#b-settings")
    page.evaluate("status('A long notice while changing the speed. '.repeat(15), true)")
    page.wait_for_selector(line + ".shown")
    check(clear_of_controls(line) and page.is_visible("#tab-settings"), f"{where}: long warning leaves tools clear")
    page.locator(line).get_by_text("Dismiss", exact=True).click()
    check(not page.is_visible(line), f"{where}: warning dismissed")
    page.evaluate("showStartupToast('Calculator reset. Press No to start a fresh calculator.')")
    check(clear_of_controls("#memory-recovery-toast"), f"{where}: startup notice leaves keys and tools clear")
    page.evaluate("showStartupToast()")
    page.evaluate("faceFailed('Could not switch calculators', () => {}, true)")
    check(clear_of_controls("#face-failed"), f"{where}: switch failure leaves running calculator clear")
    page.locator("#face-failed").get_by_text("Dismiss", exact=True).click()
    check(not page.is_visible("#face-failed"), f"{where}: switch failure dismissed")
    page.click(close("settings"))

    # Theme: Auto, Light, Dark, remembered.
    def background():
        return page.evaluate("getComputedStyle(document.body).backgroundColor")
    for want_theme in ("Light", "Dark"):
        page.click("#b-theme")
        check(page.get_attribute("#b-theme", "title") == f"Theme: {want_theme}", f"{where}: theme {want_theme}")
    check(background() == "rgb(21, 21, 21)", f"{where}: dark page {background()}")
    page.reload()
    ready(page)
    check(background() == "rgb(21, 21, 21)", f"{where}: the theme is remembered")
    page.click("#b-theme")
    check(page.get_attribute("#b-theme", "title") == "Theme: Auto", f"{where}: back to Auto")

    # Collapse: the bar goes, the calculator grows, the button covers no key.
    before = page.locator("#screen").bounding_box()
    page.click("#b-collapse")
    time.sleep(.6)
    after = page.locator("#screen").bounding_box()
    restore = page.locator("#b-expand").bounding_box()
    check(not page.locator("header").is_visible() and after["height"] >= before["height"] - 1,
          f"{where}: the bar collapses")
    apart = (restore["x"] + restore["width"] <= after["x"] or restore["x"] >= after["x"] + after["width"]
             or restore["y"] + restore["height"] <= after["y"] or restore["y"] >= after["y"] + after["height"])
    check(apart or phone, f"{where}: the restore button is off the calculator")
    page.set_viewport_size({"width": 240, "height": 62})
    page.wait_for_function("document.querySelector('#screen').getBoundingClientRect().height <= 62", timeout=5000)
    page.set_viewport_size({"width": size[0], "height": size[1]})
    page.reload()
    ready(page)
    check(not page.locator("header").is_visible(), f"{where}: collapsed is remembered")
    page.click("#b-expand")
    check(page.locator("header").is_visible() and not page.locator("#b-expand").is_visible(),
          f"{where}: the bar comes back")

    # A click on the bar leaves the keyboard with the calculator.
    page.click("#screen", position={"x": 3, "y": 3})
    page.click('#tabs [data-tab="stackfiles"]')
    check(page.evaluate("document.activeElement.id") == "screen", f"{where}: a bar button keeps calculator focus")
    check(not errors, f"{where}: no page errors {errors[:3]}")
    context.close()


def speed_and_reset(browser, name):
    context = browser.new_context(viewport={"width": 1280, "height": 800})
    context.set_default_timeout(120000)
    page = context.new_page()
    def rate(page, value):
        page.click("#b-settings")
        page.locator("#speed-range").fill(str(["1", "2", "4", "0"].index(value)))
        page.locator("#speed-range").press("Escape")
        # A key held down keeps the processor running while it is measured.
        page.click("#screen", position={"x": 3, "y": 3})
        page.keyboard.down("5")
        time.sleep(4)
        start, t0 = page.evaluate("Mod._emuCycles()"), time.monotonic()
        time.sleep(2)
        cycles = (page.evaluate("Mod._emuCycles()") - start) / (time.monotonic() - t0)
        page.keyboard.up("5")
        page.keyboard.press("Escape", delay=200)
        time.sleep(1)
        return cycles

    for model in ("48gx", "42s", "28c", "71b"):
        # Wall-clock figures: a busy computer can spoil them, and the core
        # sometimes starts unthrottled, so try again on a fresh page.
        for attempt in range(4):
            page.close()
            page = context.new_page()
            page.goto(BASE + "?sessions=off#" + model)
            ready(page)
            if model == "48gx":     # leave the "recover memory?" question
                page.click("#screen", position={"x": 3, "y": 3})
                for key in ("F6", "Escape"):
                    page.keyboard.press(key, delay=300)
                    time.sleep(2)
            figures = {value: round(rate(page, value)) for value in ("1", "2", "4")}
            ratios = [figures["2"] / max(figures["1"], 1), figures["4"] / max(figures["1"], 1)]
            throttled = figures["1"] < 20_000_000
            fits = throttled and 1.5 < ratios[0] < 2.5 and 3 < ratios[1] < 5
            if fits:
                break
        check(fits, f"{name} {model}: 2x and 4x run {ratios[0]:.2f} and {ratios[1]:.2f} times authentic {figures}"
              + ("" if throttled else ": unthrottled at 1× real time in all four tries"))
        rate(page, "1")
        check(page.evaluate("Mod._emuGetSpeed()") == 1, f"{name} {model}: back to 1× real time")
    # Reset keeps the memory; the stack survives it.
    page.close()
    page = context.new_page()
    page.goto(BASE + "?sessions=off#48gx")
    ready(page)
    page.click("#b-reset")
    page.click("#b-soft-reset")
    page.click("#confirm-ok")
    time.sleep(2)
    check("calculator reset" in page.text_content("#status"), f"{name}: Reset runs")
    check(page.evaluate("Mod._emuGetSpeed()") == 1 and page.evaluate("C.docAvail()"), f"{name}: and the calculator stays")
    context.close()


def resize_and_rotate(browser, name):
    context = browser.new_context(viewport={"width": 1280, "height": 800})
    page = context.new_page()
    page.goto(BASE + "?sessions=off#48gx")
    ready(page)

    def face():
        box = page.locator("#screen").bounding_box()
        return box["width"], box["height"], page.evaluate("document.getElementById('screen').width >"
                                                          " document.getElementById('screen').height")

    def drag(dx, dy, ctrl=False):
        handle = page.locator("#face-resize").bounding_box()
        x, y = handle["x"] + handle["width"] / 2, handle["y"] + handle["height"] / 2
        if ctrl:
            page.keyboard.down("Control")
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x + dx, y + dy, steps=8)
        page.mouse.up()
        if ctrl:
            page.keyboard.up("Control")
        time.sleep(.6)

    width, height, landscape = face()
    shape = width / height
    drag(-60, -60)
    w, h, _ = face()
    check(w < width and abs(w / h - shape) < .02, f"{name}: a plain drag keeps the shape ({w / h:.3f})")
    drag(50, 0, ctrl=True)
    w2, h2, turned = face()
    check(w2 > w + 30 and abs(h2 - h) < 3 and not turned, f"{name}: Ctrl changes the width alone ({w2:.0f}x{h2:.0f})")
    page.reload()
    ready(page)
    w3, h3, _ = face()
    check(abs(w3 - w2) < 3 and abs(h3 - h2) < 3, f"{name}: the shape is remembered")
    drag(h3 - w3 + 120, 0, ctrl=True)
    w4, h4, turned = face()
    check(turned and w4 > h4, f"{name}: past square the calculator turns ({w4:.0f}x{h4:.0f})")
    page.dblclick("#face-resize")
    time.sleep(.6)
    w5, h5, turned = face()
    check(turned and abs(w5 / h5 - page.evaluate("document.getElementById('screen').width /"
                                                 " document.getElementById('screen').height")) < .02,
          f"{name}: double-click gives the face its own shape back")
    page.click("#b-rotate")
    time.sleep(1)
    page.click("#b-appearance")
    page.check("#lock-orientation")
    page.keyboard.press("Escape")
    w6, h6, turned = face()
    check(not turned, f"{name}: Rotate turns it back")
    drag(h6 - w6 + 120, 0, ctrl=True)
    w7, h7, turned = face()
    check(not turned and w7 > h7, f"{name}: locked, it keeps its orientation ({w7:.0f}x{h7:.0f})")
    page.close()
    page = context.new_page()
    page.goto(BASE + "?sessions=off#10b")
    ready(page)
    page.click("#b-appearance")
    check(page.locator("#lock-label").is_visible() == page.locator("#b-rotate").is_visible(),
          f"{name}: Lock orientation shows only where the face turns")
    context.close()


def floating(browser, name):
    # A normal same-origin window stands in for browser chrome in headless runs.
    with browser.new_context() as context:
        page = context.new_page()
        page.add_init_script("""Object.defineProperty(window, 'documentPictureInPicture', {value: {
          requestWindow: async () => window.open()
        }})""")
        page.goto(BASE + "#42s")
        ready(page)
        page.evaluate("() => { window.engine = Mod; window.face = canvas; }")
        with page.expect_popup() as popup:
            page.click("#on-top")
        child = popup.value
        child.set_viewport_size({"width": 390, "height": 690})
        child.wait_for_function("document.getElementById('screen')?.offsetWidth > 100")
        check(not child.is_visible("#on-top") and not page.is_visible("#screen") and face_in_view(child),
              f"{name}: one calculator in the small window")
        child.focus("#screen")
        child.keyboard.down("7")
        check(page.evaluate("heldKeys.size === 1"), f"{name}: floating keyboard")
        child.keyboard.up("7")
        child.click("#b-settings")
        child.wait_for_selector("#tab-settings")
        child.click("#b-appearance")
        page.get_by_role("button", name="Return calculator to this tab").click()
        page.wait_for_selector("dialog:modal")
        check(page.evaluate("Mod === engine && $('screen') === face && !heldKeys.size"),
              f"{name}: the same calculator and open dialog return")
        page.keyboard.press("Escape")
        check(not page.is_visible("#tab-settings"), f"{name}: the tab has the panels it had, none")
        page.click("#b-settings")
        check(page.is_visible("#on-top"), f"{name}: can float again")


def per_model(browser, name):
    context = browser.new_context(viewport={"width": 1280, "height": 800})
    context.set_default_timeout(120000)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)[:200]))
    for model, stack, printer, modules, beeper in (
            ("71b", "Files", False, True, True), ("10b", "Value and registers", False, False, False),
            ("17bii", "Stack and registers", True, False, True), ("39gs", "Stack", True, False, True)):
        # A fresh page each time: a reload during a model switch can hang Chromium.
        page.close()
        page = context.new_page()
        page.on("pageerror", lambda e: errors.append(str(e)[:200]))
        page.goto(BASE + "#" + model)
        ready(page)
        if model == "17bii":
            dismiss_menus(page, name)
            custom_zoom(page, name)
        names = shown(page)
        check(stack in names, f"{name} {model}: panel button {stack} {names}")
        check(("Printer" in names) == printer, f"{name} {model}: Printer shown is {printer}")
        check(("Modules" in names) == modules, f"{name} {model}: Modules shown is {modules}")
        common = [label for label in RIGHT if label != "Printer" or printer]
        if "On top" in names:
            common.insert(common.index("Settings"), "On top")
        check(names[names.index(stack):] == [stack] + common, f"{name} {model}: common tools after {stack}")
        if modules:
            check(names.index("Modules") < names.index(stack), f"{name} {model}: Modules left of Files")
            page.click('#tabs [data-tab="modules"]')
            check(page.locator("#tab-modules").is_visible(), f"{name} {model}: Modules opens")
            page.click('#tabs [data-tab="stackfiles"]')
            check(all(page.locator(i).is_visible() for i in ("#b-load", "#b-lif-out", "#b-copy")),
                  f"{name} {model}: Files has load, export and copy")
        page.click("#b-settings")
        check(page.locator("#b-sound").is_visible() == beeper, f"{name} {model}: Play calculator beeps shown is {beeper}")
        if beeper:
            page.locator("#b-sound").uncheck()
            page.reload()
            ready(page)
            check(page.is_visible("#tab-settings"), f"{name} {model}: Settings stays open after reload")
            check(not page.locator("#b-sound").is_checked(), f"{name} {model}: Play calculator beeps is remembered")
            page.locator("#b-sound").check()
        page.locator("#speed-range").press("Escape")
    check(not errors, f"{name}: no page errors {errors[:3]}")
    context.close()


if args.evidence:
    Path(args.evidence).mkdir(parents=True, exist_ok=True)
with sync_playwright() as p:
    for engine in (p.chromium, p.firefox):
        browser = engine.launch()
        for size in ((1280, 800), (390, 844)):
            try:
                desktop_and_phone(browser, engine.name, size)
            except Exception as error:
                check(False, f"{engine.name} {size}: {re.sub(chr(10), ' ', str(error))[:300]}")
        try:
            settings_with_tools(browser, engine.name)
            slow_replacement(browser, engine.name)
            floating(browser, engine.name)
            per_model(browser, engine.name)
            second_feedback(browser, engine.name)
            for size in ({"width": 1280, "height": 800}, {"width": 390, "height": 844}):
                appearance(browser, engine.name, size)
                keyboard_and_ports(browser, engine.name, size)
                labels_and_lists(browser, engine.name, size)
            speed_and_reset(browser, engine.name)
            resize_and_rotate(browser, engine.name)
        except Exception as error:
            check(False, f"{engine.name} models: {str(error)[:300]}")
        browser.close()
print(f"{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
