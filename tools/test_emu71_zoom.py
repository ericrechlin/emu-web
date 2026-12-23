#!/usr/bin/env python3
"""The zoom of the HP-71B Large Screen face, and of the face that replaces it.
GPL-2.0-or-later.

    python3 tools/test_emu71_zoom.py --base URL [--build threads|coop] [--evidence DIR]

URL serves emu-web: a release folder with its own serve.py (the release tier
of tools/run_checks.py), or tools/serve.py on a source tree. Every case has a
fresh browser profile and starts the HP-71B on its Adaptive 7:9 face with
Fit, the default.

  matrix   on the Large Screen (real71b-terminal.kml) the zoom menu and the
           resize handle are enabled; Fit (Smart), Fit and two levels are chosen in
           turn: Fit (Smart) and Fit fit the window (Fit at least as large),
           and the smallest and largest levels each draw the face at that multiple of its native
           zoom (canvas = design size x level x native, in device pixels),
           the larger one larger
  resize   Fit (Smart) and Fit follow a smaller window; a level keeps its size
  drag     dragging the resize handle sets a zoom of the face, which the
           menu shows and a reload keeps
  back     the Large Screen with Fit (Smart), the window made smaller, then
           the Adaptive 7:9 face: it must fit the window at its own Fit, the size it
           gives that face after a reload, not the size of its bitmap; then once more to the
           Photo face on a 2x screen
  own-zoom the Large Screen at a level, then the 7:9 face: the menu shows the
           7:9 face's own Fit, and back on the Large Screen its level

Prints a JSON summary on stdout and PASS/FAIL lines on stderr. Exit 0 only if
every check passed.
"""
import argparse
import glob
import json
import sys
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

import topbar_controls

LARGE_SCREEN = "real71b-terminal.kml"
ADAPTIVE = "real71b-adaptive.kml"
PHOTO = "real71b-xl.kml"
SETTLE = "/running$|resumed|faceplate|could not|failed/.test(document.getElementById('status').textContent)"
STATE = """() => {
  const c = document.getElementById('screen'), r = c.getBoundingClientRect(), z = document.getElementById('zoom');
  let t = {active: false};
  try { t = JSON.parse(Module.UTF8ToString(Module._emuTerminalState())); } catch (e) { /* none */ }
  return {skin: document.getElementById('skin').value, status: document.getElementById('status').textContent,
    css: [Math.round(r.width), Math.round(r.height)], right: r.right, bottom: r.bottom + window.scrollY,
    canvas: [c.width, c.height], win: [innerWidth, innerHeight], dpr: devicePixelRatio,
    zoom: z.value, zoomText: z.options[z.selectedIndex]?.textContent, zoomDisabled: z.disabled,
    options: [...z.options].map(o => [o.value, o.textContent]),
    handle: !document.getElementById('face-resize').hidden, terminal: c.classList.contains('terminal'), t};
}"""


def chromium():
    found = sorted(glob.glob(str(Path.home() / ".cache/ms-playwright/chromium-*/chrome-linux*/chrome")))
    return found[-1] if found else None


class Run:
    def __init__(self, evidence):
        self.rows, self.evidence = [], evidence

    def check(self, case, name, ok, info=""):
        self.rows.append({"case": case, "name": name, "ok": bool(ok), "info": str(info)[:600]})
        print(f"{'PASS' if ok else 'FAIL'} {case} {name} — {info}"[:900], file=sys.stderr, flush=True)
        return ok

    def shot(self, page, name):
        if self.evidence:
            page.screenshot(path=str(self.evidence / f"{name}.png"))


def fits(s):
    return s["right"] <= s["win"][0] + 1 and s["bottom"] <= s["win"][1] + 1 + 0  # no part beyond the window


class Page:
    def __init__(self, p, browser_path, profile, base, build, width, height, dpr=1):
        self.ctx = p.chromium.launch_persistent_context(profile, executable_path=browser_path, headless=True,
                                                        viewport={"width": width, "height": height},
                                                        device_scale_factor=dpr)
        self.page = self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()
        self.errors = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)[:300]))
        self.url = base.rstrip("/") + "/?emu=emu71" + (f"&build={build}" if build else "")
        self.page.goto(self.url)
        self.ready()

    def ready(self):
        self.page.wait_for_function("globalThis.__emuwebReady === true", timeout=120000)
        self.page.wait_for_function(SETTLE, timeout=120000)
        self.page.wait_for_function(f"!!document.querySelector('#skin option[value=\"{LARGE_SCREEN}\"]')",
                                    timeout=30000)
        time.sleep(1.5)

    def state(self):
        return self.page.evaluate(STATE)

    def skin(self, kml):
        self.page.evaluate("document.getElementById('status').textContent = ''")
        topbar_controls.select(self.page, "#skin", kml)
        self.page.wait_for_function("/faceplate|could not|failed/.test(document.getElementById('status').textContent)",
                                    timeout=60000)
        time.sleep(2)
        return self.state()

    def zoom(self, value):
        self.page.select_option("#zoom", value)
        time.sleep(0.8)
        return self.state()

    def size(self, width, height):
        self.page.set_viewport_size({"width": width, "height": height})
        time.sleep(1.5)
        return self.state()

    def reload(self):
        time.sleep(2.5)      # the session is saved
        self.page.reload()
        self.ready()
        return self.state()

    def close(self):
        self.ctx.close()


def level_size(s, value):
    t = s["t"]
    k = value * t["nativeMul"] / t["nativeDiv"]
    return [round(t["designW"] * k), round(t["designH"] * k)]


def case_matrix(run, p, browser_path, base, build):
    with tempfile.TemporaryDirectory(prefix="emuweb-zoom-") as profile:
        pg = Page(p, browser_path, profile, base, build, 1300, 1000)
        try:
            s = pg.skin(LARGE_SCREEN)
            run.check("matrix", "large-screen", s["terminal"] and s["t"].get("active"), s["status"])
            run.check("matrix", "menu-and-handle-enabled", not s["zoomDisabled"] and s["handle"],
                      {k: s[k] for k in ("zoomDisabled", "handle")})
            levels = [v for v, _ in s["options"] if v not in ("smart", "fit")]
            run.check("matrix", "menu-has-levels", len(levels) >= 2 and s["options"][0][0] == "smart"
                      and s["options"][1][0] == "fit", s["options"])
            rows = []
            smart = pg.zoom("smart")
            pg.page.evaluate("scrollTo(0, 0)")
            run.shot(pg.page, "matrix-fit-smart")
            t = smart["t"]
            half = 2 * t["zoomMul"] * t["nativeDiv"] / (t["zoomDiv"] * t["nativeMul"])
            run.check("matrix", "fit-smart-fits-at-a-step", fits(smart) and abs(half - round(half)) < 1e-6,
                      f"css {smart['css']} in {smart['win']}, zoom {t['zoomMul']}/{t['zoomDiv']} = {half / 2} x native")
            rows.append(["smart", smart["css"], smart["canvas"]])
            fit = pg.zoom("fit")
            run.shot(pg.page, "matrix-fit")
            run.check("matrix", "fit-fits-and-not-smaller", fits(fit) and fit["css"][0] >= smart["css"][0]
                      and fit["zoom"] == "fit", f"fit {fit['css']}, smart {smart['css']}, window {fit['win']}")
            rows.append(["fit", fit["css"], fit["canvas"]])
            previous = 0
            # A sample of the levels: the smallest and the largest.
            for value in (levels[0], levels[-1]):
                s = pg.zoom(value)
                want = level_size(s, float(value))
                pg.page.evaluate("scrollTo(0, 0)")
                run.shot(pg.page, f"matrix-level-{value}")
                rows.append([value, s["css"], s["canvas"]])
                ok = (abs(s["canvas"][0] - want[0]) <= 1 and abs(s["canvas"][1] - want[1]) <= 1
                      and s["zoom"] == value and s["canvas"][0] > previous
                      and abs(s["css"][0] - s["canvas"][0] / s["dpr"]) <= 1)
                run.check("matrix", f"level-{value}", ok,
                          f"{s['zoomText']}: canvas {s['canvas']} (want {want}), css {s['css']}")
                previous = s["canvas"][0]
            run.check("matrix", "no-page-error", not pg.errors, pg.errors)
            return rows
        except Exception as e:
            run.shot(pg.page, "matrix-error")
            run.check("matrix", "completed", False, f"{type(e).__name__}: {str(e).splitlines()[0]}")
        finally:
            pg.close()


def case_resize_drag(run, p, browser_path, base, build):
    with tempfile.TemporaryDirectory(prefix="emuweb-zoom-") as profile:
        pg = Page(p, browser_path, profile, base, build, 1300, 1000)
        try:
            pg.skin(LARGE_SCREEN)
            big = pg.zoom("smart")
            small = pg.size(900, 650)
            run.shot(pg.page, "resize-fit-smart-900x650")
            run.check("resize", "fit-smart-follows-window", fits(small) and small["css"][0] < big["css"][0],
                      f"{big['css']} in {big['win']} -> {small['css']} in {small['win']}")
            pg.size(1300, 1000)
            pg.zoom("fit")
            small = pg.size(900, 650)
            run.check("resize", "fit-follows-window", fits(small) and small["zoom"] == "fit",
                      f"{small['css']} in {small['win']}")
            pg.size(1300, 1000)
            level = [v for v, _ in big["options"] if v not in ("smart", "fit")][1]
            before = pg.zoom(level)
            after = pg.size(900, 650)
            run.check("resize", "level-keeps-its-size", after["canvas"] == before["canvas"] and after["zoom"] == level,
                      f"{level}: {before['canvas']} -> {after['canvas']}")

            pg.size(1300, 1000)
            start = pg.zoom("smart")
            box = pg.page.locator("#face-resize").bounding_box()
            x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
            pg.page.mouse.move(x, y)
            pg.page.mouse.down()
            for i in range(1, 7):
                pg.page.mouse.move(x - 40 * i, y - 1, steps=2)
            pg.page.mouse.up()
            time.sleep(1)
            dragged = pg.state()
            run.shot(pg.page, "drag-smaller")
            run.check("drag", "drag-sets-a-zoom", dragged["zoom"] not in ("smart", "fit")
                      and dragged["canvas"][0] < start["canvas"][0] and abs(dragged["css"][0] - dragged["canvas"][0] / dragged["dpr"]) <= 1,
                      f"{start['zoomText']} {start['canvas']} -> {dragged['zoomText']} {dragged['canvas']}")
            again = pg.reload()
            run.check("drag", "reload-keeps-it", again["terminal"] and again["zoom"] == dragged["zoom"]
                      and again["canvas"] == dragged["canvas"],
                      f"{dragged['zoom']} {dragged['canvas']} -> {again['zoom']} {again['canvas']}")
            run.check("resize-drag", "no-page-error", not pg.errors, pg.errors)
        except Exception as e:
            run.shot(pg.page, "resize-drag-error")
            run.check("resize-drag", "completed", False, f"{type(e).__name__}: {str(e).splitlines()[0]}")
        finally:
            pg.close()


def case_back(run, p, browser_path, base, build, tag, dpr, to=ADAPTIVE, start=(1400, 900), end=(1000, 700)):
    with tempfile.TemporaryDirectory(prefix="emuweb-zoom-") as profile:
        pg = Page(p, browser_path, profile, base, build, *start, dpr=dpr)
        try:
            pg.skin(LARGE_SCREEN)
            pg.zoom("smart")
            if end != start:
                pg.size(*end)
            s = pg.skin(to)
            run.shot(pg.page, f"back-{tag}")
            ref = pg.reload()        # the same face and window, from a fresh page
            run.check(f"back-{tag}", "fits-window", not s["terminal"] and s["zoom"] == "fit" and fits(s)
                      and abs(s["css"][0] - ref["css"][0]) <= 2 and abs(s["css"][1] - ref["css"][1]) <= 2,
                      f"{s['skin']}: css {s['css']} in {s['win']} at dpr {s['dpr']}; after a reload {ref['css']}")
            run.check(f"back-{tag}", "no-page-error", not pg.errors, pg.errors)
        except Exception as e:
            run.shot(pg.page, f"back-{tag}-error")
            run.check(f"back-{tag}", "completed", False, f"{type(e).__name__}: {str(e).splitlines()[0]}")
        finally:
            pg.close()


def case_own_zoom(run, p, browser_path, base, build):
    with tempfile.TemporaryDirectory(prefix="emuweb-zoom-") as profile:
        pg = Page(p, browser_path, profile, base, build, 1300, 1000)
        try:
            first = pg.state()
            s = pg.skin(LARGE_SCREEN)
            level = [v for v, _ in s["options"] if v not in ("smart", "fit")][0]
            set_ = pg.zoom(level)
            back = pg.skin(ADAPTIVE)
            run.check("own-zoom", "7x9-keeps-its-fit", back["zoom"] == "fit" and fits(back)
                      and back["css"] == first["css"], f"{back['zoomText']} {back['css']}; at start {first['css']}")
            again = pg.skin(LARGE_SCREEN)
            run.check("own-zoom", "large-screen-keeps-its-level", again["zoom"] == level
                      and again["canvas"] == set_["canvas"], f"{again['zoomText']} {again['canvas']}; set {set_['canvas']}")
            run.check("own-zoom", "no-page-error", not pg.errors, pg.errors)
        except Exception as e:
            run.shot(pg.page, "own-zoom-error")
            run.check("own-zoom", "completed", False, f"{type(e).__name__}: {str(e).splitlines()[0]}")
        finally:
            pg.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", required=True)
    ap.add_argument("--build", choices=("threads", "coop"))
    ap.add_argument("--evidence", type=Path)
    a = ap.parse_args()
    browser_path = chromium()
    if not browser_path:
        print(json.dumps({"error": "BLOCKED: no Playwright Chromium"}))
        return 2
    if a.evidence:
        a.evidence.mkdir(parents=True, exist_ok=True)
    run = Run(a.evidence)
    with sync_playwright() as p:
        matrix = case_matrix(run, p, browser_path, a.base, a.build)
        case_resize_drag(run, p, browser_path, a.base, a.build)
        case_back(run, p, browser_path, a.base, a.build, "7x9-smaller-window", 1)
        case_back(run, p, browser_path, a.base, a.build, "photo-2x-screen", 2, to=PHOTO)
        case_own_zoom(run, p, browser_path, a.base, a.build)
    failed = [r for r in run.rows if not r["ok"]]
    print(json.dumps({"passed": len(run.rows) - len(failed), "failed": len(failed), "matrix": matrix,
                      "rows": run.rows}, indent=1))
    print(f"{len(run.rows) - len(failed)} passed, {len(failed)} failed", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
