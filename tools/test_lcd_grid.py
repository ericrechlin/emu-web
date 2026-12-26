#!/usr/bin/env python3
"""Check LCD borders on each display type, at two densities. GPL-2.0-or-later."""
import argparse
from pathlib import Path

from playwright.sync_api import sync_playwright

from browser_helpers import open_page


# Toggle twice within a frame. The source bitmap (also used for screen
# copies) and the original overlay must be byte-identical afterwards.
COMPARE = """() => {
    const base = () => [canvas.toDataURL(), lcdCanvas.hidden ? '' : lcdCanvas.toDataURL()];
    const toggle = () => $('lcd-grid').click();
    const before = base();
    toggle();
    const g = gridLayout;
    if (!g || lcdCanvas.hidden || !showGrid) throw Error('no LCD grid');
    if (base()[0] !== before[0]) throw Error('grid changed the source bitmap');
    const {width, height} = lcdCanvas;
    const size = Math.round(g.cols * g.dx * width / g.width);
    const line = Math.round(size / g.cols);
    if (line < 2 || height < g.rows * 2) throw Error('the test needs a larger LCD');
    const column = lcdContext.getImageData(line, 0, 1, height).data;
    for (let i = 0; i < column.length; i += 4) {
      const rgb = column[i] * 65536 + column[i + 1] * 256 + column[i + 2];
      if (rgb !== parseInt(g.color.slice(1),16) || column[i+3] !== 255) throw Error('broken grid line');
    }
    if (g.cells > 1 && lcdContext.getImageData(size + 1, 0, 1, 1).data[3])
      throw Error('grid crossed the space between digits');
    toggle();
    if (base().some((value,i) => value !== before[i])) throw Error('grid off changed the picture');
    toggle();
    return [g.cells, g.cols, g.rows, g.color, width, height];
}"""


def check_one_to_one(page):
    """At one device pixel per dot there is no room for a line. Keep the sharp overlay."""
    assert page.evaluate("""() => {
        setZoom('1', false);
        drawSnappedLcd();
        const before = lcdCanvas.toDataURL();
        $('lcd-grid').click();
        const same = !lcdCanvas.hidden && lcdCanvas.width === 131 && lcdCanvas.height === 64 &&
            lcdCanvas.toDataURL() === before;
        $('lcd-grid').click();
        return same;
    }"""), '1x changed the HP 48GX LCD with grid lines enabled'


def check(browser, args, model, width, height, ratio):
    with browser.new_context(viewport={"width": width, "height": height}, device_scale_factor=ratio) as context:
        page = open_page(context, f"{args.base.rstrip('/')}/?sessions=off#{model}")
        page.wait_for_function("C.docAvail() && !emulatorSwitchPending && !faceStarting()")
        assert page.evaluate("currentModel.modelId.toLowerCase()") == model
        if page.evaluate("terminalFace"):
            assert page.evaluate("selectKml('real71b-adaptive-1x1.kml', {fresh:true})")
        page.locator("#b-appearance").click()
        label = page.locator("#grid-label")
        if model in ("10b", "20s", "21s"):
            assert label.is_hidden() and page.evaluate("Mod._emuLcdGrid() === 0")
            if args.pictures:
                page.screenshot(path=args.pictures / f"{args.browser}-{model}-segment.png")
            print("PASS", model, "segment artwork has no grid", flush=True)
            return
        assert label.is_visible() and not page.locator("#lcd-grid").is_checked()
        page.locator("#appearancedlg").get_by_text("Close", exact=True).click()
        if model == "48gx":
            check_one_to_one(page)
        page.evaluate("setZoom('fit', false)")
        page.wait_for_timeout(400)
        geometry = page.evaluate(COMPARE)
        assert geometry[0] == (12 if model in ("14b", "22s", "32s", "32sii") else 1), geometry
        name = f"{args.browser}-{model}-{width}-{ratio}"
        if args.pictures:
            page.screenshot(path=args.pictures / f"{name}.png")
            page.locator("#screen-lcd").screenshot(path=args.pictures / f"{name}-lcd.png")
        if model == "48gx":
            colors = []
            for contrast in ("C0", "F0"):
                page.evaluate("v => cc('emuMemWrite', 'number', ['number', 'string'], [0x101, v])", contrast)
                page.wait_for_timeout(300)
                glass, cache, line = page.evaluate("""() => {
                    drawSnappedLcd();
                    const p = Mod._emuLcdGrid();
                    const x = Math.round(lcdCanvas.width / gridLayout.cols);
                    const [r,g,b] = lcdContext.getImageData(x, 1, 1, 1).data;
                    return [new Int32Array(Mod.HEAPU8.buffer, p, 9)[8], gridLayout.glass,
                        (r << 16) | (g << 8) | b];
                }""")
                print(name, contrast, "glass, cache and line", glass, cache, line, flush=True)
                assert glass == cache == line
                colors.append(glass)
            assert colors[0] != colors[1], colors
        if model == "71b":
            assert page.evaluate("selectKml('real71b-terminal.kml', {fresh:true})")
            page.wait_for_function("terminalFace && lcdCanvas.hidden && !faceStarting()")
            page.locator("#b-appearance").click()
            assert label.is_hidden()
            if args.pictures:
                page.screenshot(path=args.pictures / f"{name}-terminal.png")
        if model == "42s":
            page.evaluate("$('compact-mode').click()")
            page.wait_for_function("currentModel.kml.includes('compact') && !faceStarting()")
            page.evaluate("$('b-rotate').click()")
            page.wait_for_function("canvas.width > canvas.height && !lcdCanvas.hidden && !!gridLayout")
            page.evaluate("setZoom('smart', false)")
            page.wait_for_timeout(400)
            if args.pictures:
                page.screenshot(path=args.pictures / f"{name}-compact-turned.png")
            page.reload()
            page.wait_for_function("globalThis.__emuwebReady && C.docAvail() && !lcdCanvas.hidden")
            assert page.evaluate("showGrid && !!gridLayout && readPref('grid') === '1'")
        assert not page.errors, page.errors
        print("PASS", name, geometry, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    parser.add_argument("--pictures", type=Path)
    parser.add_argument("--models", nargs="+", default=["28c", "42s", "48gx", "71b", "32s", "10b", "20s", "21s"])
    args = parser.parse_args()
    if args.pictures:
        args.pictures.mkdir(parents=True, exist_ok=True)
    failures = []
    with sync_playwright() as pw, getattr(pw, args.browser).launch() as browser:
        for model in args.models:
            for size in [(1280, 960, 1.25), (850, 740, 2)]:
                try:
                    check(browser, args, model, *size)
                except Exception as err:
                    print("FAIL", model, size, repr(err), flush=True)
                    failures.append((model, size))
                if model in ("10b", "20s", "21s"):
                    break
    assert not failures, failures


if __name__ == "__main__":
    main()
