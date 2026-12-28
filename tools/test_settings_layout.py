#!/usr/bin/env python3
"""Settings, the other dialogs and the panels: checkboxes stand in one line, buttons never touch.

  test_settings_layout.py --lite PACKAGE [--browser firefox]
  test_settings_layout.py http://127.0.0.1:PORT/ [--browser firefox]

One calculator of each core, in both themes, in windows of 320, 497 and 900 pixels, with
several saved copies to download in Settings. --pictures DIR keeps a picture of each.
GPL-2.0-or-later.
"""
import argparse
import re
from pathlib import Path

from playwright.sync_api import sync_playwright

from lite_pages import lite_pages

MODELS = ("28c", "42s", "48gx", "71b", "38g")
WIDTHS = (320, 497, 900)

# What a visible part of the page looks like: the checkboxes that stand under one
# another, and the buttons and lists that are closer than 4 pixels.
MEASURE = r"""root => {
  const seen = e => e.checkVisibility({ visibilityProperty: true, opacityProperty: true }) && e.getClientRects().length;
  const name = e => e.id || e.textContent.trim().slice(0, 40), box = e => e.getBoundingClientRect(), faults = [], round = v => Math.round(v * 100) / 100;
  const groups = new Map();
  for (const input of root.querySelectorAll("label > input[type=checkbox]")) {
    const label = input.parentElement, parent = label.closest("fieldset, section, .tab, dialog");
    if (!seen(input) || label.closest(".radios")) continue;
    // Several in one line are no column.
    if ([...root.querySelectorAll("button, select, input")].some(e => e !== input && seen(e) &&
        box(e).top < box(label).bottom && box(e).bottom > box(label).top && box(e).left < box(input).left)) continue;
    const range = document.createRange();
    range.selectNodeContents([...label.childNodes].filter(n => n.nodeType === 3 && n.textContent.trim()).at(-1) ?? label);
    const b = box(input), text = range.getClientRects()[0];
    if (!groups.has(parent)) groups.set(parent, []);
    groups.get(parent).push({ name: input.id, left: round(b.left - box(parent).left), gap: round(text.left - b.right),
      height: round(box(label).height), top: round(box(label).top), bottom: round(box(label).bottom) });
  }
  const columns = [...groups].map(([parent, rows]) => ({ of: name(parent), rows }));
  for (const { of, rows } of columns)
    for (const key of ["left", "gap"])
      if (Math.max(...rows.map(r => r[key])) - Math.min(...rows.map(r => r[key])) > 1)
        faults.push(`${of}: ${key} of the checkboxes ${rows.map(r => `${r.name} ${r[key]}`).join(", ")}`);
  const controls = [...root.querySelectorAll("button, select")].filter(e => seen(e) &&
    !e.closest("#printer-photo-holder, .panel-grip, #face-frame, header"));
  const gaps = [];
  controls.forEach((a, i) => controls.slice(i + 1).forEach(b => {
    const p = box(a), q = box(b), x = Math.max(p.left, q.left) - Math.min(p.right, q.right), y = Math.max(p.top, q.top) - Math.min(p.bottom, q.bottom);
    if (x < 0 && y < 4 || y < 0 && x < 4) faults.push(`"${name(a)}" and "${name(b)}" are ${round(Math.max(x, y))} px apart`);
    if (a.parentElement === b.parentElement && (x < 0 || y < 0)) gaps.push(round(Math.max(x, y)));
  }));
  if (root.scrollWidth > root.clientWidth + 1) faults.push(`wider than its place: ${root.scrollWidth} in ${root.clientWidth}`);
  return { faults, columns, nearest: gaps.length ? Math.min(...gaps) : null };
}"""

# Three copies, as an earlier version or a second tab leaves them behind.
COPIES = """async lite => {
  const id = currentModel.modelId, bytes = Mod.FS.readFile((await saveSession(), sessionPath(id)));
  if (lite) {
    for (const [i, time] of [1766875878000, 1766962278000].entries()) {
      const path = sessionPath(id).replace(/\\.([^.]+)$/, `.set-aside-local-${time}.$1`);
      Mod.FS.writeFile(path, bytes); Mod.FS.utime(path, time, time);
    }
  }
  if (!Mod.FS.analyzePath(ORIGINALS).exists) Mod.FS.mkdirTree(ORIGINALS);
  Mod.FS.writeFile(`${ORIGINALS}/state-earlier-1766875878000.${STATE_EXT}`, bytes);
  if (!await syncPersist()) return false;
  if (lite) return true;
  const db = await new Promise(done => Mod.IDBFS.getDB(PERSIST, (error, db) => done(db)));
  const tx = db.transaction("FILE_DATA", "readwrite");
  for (const time of [1766875878000, 1766962278000])
    tx.objectStore("FILE_DATA").put({ state: bytes }, `${CLOSED_STATE}${time}:${time % 1e9}-1:${id}:${STATE_EXT}`);
  await new Promise((done, fail) => { tx.oncomplete = done; tx.onabort = fail; });
  return true;
}"""
# The last label must be a sentence as well: names keep their capitals (see test_topbar.py).
NAMES = re.compile(r"^Width of .*|emu-web Lite|HP-71B Files|Fit \(Smart\)|Large Screen|Emu\d\d\+?|Windows|HP-IL|HP[- ]?\S+|Ctrl|Page (Up|Down)|(Left|Right) Arrow|"
                   r"MiB|Doslink|Port|Adaptive|Photo|RAM|ROM|PNG|KML|LIF|MAIN|Eric's Real|TTF/OTF")
LABELS = """root => [...root.querySelectorAll("button, label, legend, h2, h3, [aria-label], [title]")]
  .filter(e => !e.closest("#skin, #ls-font, #port-table, #kbd-table, #printer-photo-holder"))
  .flatMap(e => [[...e.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent).join(" "), e.getAttribute("aria-label"), e.getAttribute("title")])
  .filter(Boolean).map(t => t.replace(/\\s+/g, " ").trim())"""


def title_case(labels):
    return sorted({s[:80] for text in labels for s in re.split(r"(?<=[.:;?])\s", text)
                   if re.search(r"\S\s+\(?[A-Z][a-z]+", NAMES.sub("x", s))})


def places(page, lite):
    """Name, how to open it, what to look at, how to close it."""
    if lite:
        yield "settings", "$('settings').showModal()", "#settings", "$('settings').close()"
        yield "about", "$('about').showModal()", "#about", "$('about').close()"
        if page.evaluate("!$('stack-link').hidden"):
            yield "panel", "if ($('stack').hidden) $('stack-link').click()", "#stack", "$('stack-close').click()"
        return
    yield "appearance", "$('b-appearance').click()", "#appearancedlg", "$('appearancedlg').close()"
    yield "reset", "$('b-reset').click()", "#resetdlg", "$('resetdlg').close()"
    yield "about", "openHelpDialog('about')", "#aboutdlg", "$('aboutdlg').close()"
    for tab in ("settings", "stackfiles", "printer", "keyboard", "debugger"):
        if page.evaluate("t => { const b = document.querySelector(`#tabs [data-tab=${t}]`); return !!b && !b.hidden; }", tab):
            button = f"document.querySelector('#tabs [data-tab={tab}]')"
            yield tab, f"if (!__emuwebPane.open().includes('{tab}')) {button}.click()", f"[data-panel={tab}]", f"if (__emuwebPane.open().includes('{tab}')) {button}.click()"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("url", nargs="?")
    parser.add_argument("--lite", type=Path)
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    parser.add_argument("--pictures", type=Path)
    parser.add_argument("--models", nargs="+", default=MODELS)
    args = parser.parse_args()
    assert bool(args.url) != bool(args.lite), "either the website's address or --lite"
    if args.lite:
        with lite_pages(args.lite) as folder:
            return run(args, lambda model: (folder / f"{model}.html").resolve().as_uri())
    return run(args, lambda model: f"{args.url}#{model}")


def run(args, address):
    bad = done = 0
    if args.pictures:
        args.pictures.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw, getattr(pw, args.browser).launch() as browser:
        for model in args.models:
            context = browser.new_context(viewport=dict(width=900, height=800))
            context.set_default_timeout(60000)
            page, errors = context.new_page(), []
            page.on("pageerror", lambda error: errors.append(str(error)[:200]))
            ready = "() => globalThis.__emuwebReady && C.docAvail()"
            page.goto(address(model), wait_until="domcontentloaded")
            page.wait_for_function(ready)
            page.wait_for_timeout(1500)
            assert page.evaluate(COPIES, bool(args.lite)), "the copies could not be stored"
            page.reload(wait_until="domcontentloaded")
            page.wait_for_function(ready)
            page.wait_for_timeout(1500)
            page.evaluate("() => { if ($('confirmdlg').open) $('confirmdlg').close(); status(''); }")
            copies = page.evaluate("""() => [...document.querySelectorAll("#settings button, #tab-settings button")].filter(b => /^Download/.test(b.textContent)).length""")
            if copies != 3:
                bad += 1
                print(f"FAIL {model}: {copies} of 3 copies are offered in Settings", flush=True)
            labels = set()
            for width in WIDTHS:
                page.set_viewport_size(dict(width=width, height=800))
                for theme in ("light", "dark"):
                    page.evaluate("t => { document.documentElement.dataset.theme = t; }", theme)
                    for name, show, selector, hide in places(page, bool(args.lite)):
                        page.evaluate(f"() => {{ {show} }}")
                        page.locator(selector).wait_for()
                        page.wait_for_timeout(120)
                        found = page.locator(selector).evaluate(MEASURE)
                        labels |= set(page.locator(selector).evaluate(LABELS))
                        if args.pictures:
                            page.locator(selector).screenshot(path=args.pictures / f"{name}-{model}-{width}-{theme}.png")
                        page.evaluate(f"() => {{ {hide} }}")
                        done += 1
                        for fault in found["faults"]:
                            bad += 1
                            print(f"FAIL {model} {name} {width} {theme}: {fault}", flush=True)
                        if name == "settings" and theme == "light":
                            print(f"{model} {width}: {found['columns']} nearest {found['nearest']}", flush=True)
            wrong = title_case(labels)
            if wrong:
                bad += 1
                print(f"FAIL {model}: not in sentence case {wrong}", flush=True)
            if errors:
                bad += 1
                print(f"FAIL {model}: page errors {errors[:3]}", flush=True)
            context.close()
    print(f"{'FAIL' if bad else 'PASS'} {args.browser}: {done} views, {bad} faults", flush=True)
    return int(bool(bad))


if __name__ == "__main__":
    raise SystemExit(main())
