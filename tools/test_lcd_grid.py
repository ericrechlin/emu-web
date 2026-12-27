#!/usr/bin/env python3
"""Check LCD borders on each display type, at two densities. GPL-2.0-or-later."""
import argparse
from contextlib import nullcontext
from pathlib import Path

from playwright.sync_api import sync_playwright

from browser_helpers import open_page, wait_condition
from lite_pages import lite_pages


# Toggle twice within a frame. The bitmap used for screen copies and the
# gridded overlay must both be byte-identical afterwards.
COMPARE = """() => {
    const g = gridLayout;
    if (!g || lcdCanvas.hidden || !showGrid) throw Error('no LCD grid');
    const base = () => [canvas.toDataURL(), lcdCanvas.toDataURL()];
    const before = base(), {width, height} = lcdCanvas;
    const bounds = lcdCanvas.getBoundingClientRect();
    const face = canvas.getBoundingClientRect();
    if (Math.abs(bounds.left - face.left - g.x * face.width / canvas.width) * dpr() > 1 ||
        Math.abs(bounds.top - face.top - g.y * face.height / canvas.height) * dpr() > 1)
        throw Error("grid outside the LCD");
    if (Math.abs(bounds.width * dpr() - width) > 1 || Math.abs(bounds.height * dpr() - height) > 1)
        throw Error('wrong grid resolution');
    const size = Math.ceil(g.cols * g.dx * width / g.width);
    if (size < 2 * g.cols || height < g.rows * 2) throw Error('the test needs a larger LCD');
    if (g.cells > 1 && lcdContext.getImageData(size + 1, 0, 1, 1).data[3])
        throw Error('grid crossed the space between digits');
    const toggle = () => $('lcd-grid').click();
    toggle();
    if (showGrid || readPref('grid') !== '0') throw Error('grid stayed on');
    if (canvas.toDataURL() !== before[0]) throw Error('grid changed the screen copy');
    toggle();
    if (!gridLayout || readPref('grid') !== '1') throw Error('grid stayed off');
    if (base().some((value,i) => value !== before[i])) throw Error('toggle changed the picture');
    return [g.cells, g.cols, g.rows, width, height];
}"""

# With every second column of dots black, and then every second row, each black
# dot must have the same width, its full pitch with lines off. A change of one dot
# must give the same picture as painting everything again.
EVEN = """() => {
    const g = gridLayout, { width, height } = lcdCanvas, across = g.cells * g.cols;
    const kept = screenImg.data.slice(), pixels = new Uint32Array(screenImg.data.buffer);
    const paper = (0xff000000 | (g.glass & 255) << 16 | g.glass & 0xff00 | g.glass >> 16) >>> 0;
    const paint = (color) => {
      for (let y = 0; y < g.height; ++y) for (let column = 0; column < across; ++column)
        for (let x = 0; x < g.dx; ++x)
          pixels[(g.y + y) * screenW + g.x + Math.floor(column / g.cols) * g.spacing + column % g.cols * g.dx + x] =
            color(column, Math.floor(y / g.dy));
      drawSnappedLcd();
      return lcdContext.getImageData(0, 0, width, height).data;
    };
    // Fit and Lite leave the original face visible when no dots are lit.
    const off = g.colors.map(rgb => 0xff000000 | (rgb & 255) << 16 | rgb & 0xff00 | rgb >> 16);
    const clear = paint((x, y) => off[(EMU === 'emu28' ? y : x) % off.length]);
    if (clear.some(byte => byte !== 0)) throw Error('visible overlay on a blank LCD');
    // Keep one dot outside the two measured strips to wake the overlay.
    const blank = paint((x, y) => x || y ? paper : 0xff000000);
    // The least and the greatest width of the black dots, in canvas pixels.
    const widths = (data, at, count, pitch) => {
      const sums = [0];
      for (let i = 0; i < Math.floor(count * pitch); ++i) {
        const index = at(i) + 1;
        sums.push(sums[i] + (blank[index] - data[index]) / (g.glass >> 8 & 255));
      }
      const upTo = (x) => sums[Math.floor(x)] + x % 1 * (sums[Math.ceil(x)] - sums[Math.floor(x)]);
      const all = [];
      for (let i = 1; i + 2 < count; i += 2) all.push(upTo((i + 1.5) * pitch) - upTo((i - .5) * pitch));
      return [Math.min(...all) / pitch, Math.max(...all) / pitch, pitch];
    };
    const dx = g.dx * width / g.width, dy = height / g.rows;
    const columns = paint((column) => column % g.cols % 2 ? 0xff000000 : paper);
    const middle = Math.floor(1.4 * dy) * width;
    const sizes = [widths(columns, (x) => 4 * (middle + x), g.cols, dx)];
    const rows = paint((column, row) => row % 2 ? 0xff000000 : paper);
    const inside = Math.floor(1.4 * dx);
    sizes.push(widths(rows, (y) => 4 * (y * width + inside), g.rows, dy));
    const changed = paint((column, row) => column === 2 && row === 2 ? 0xff0000ff : row % 2 ? 0xff000000 : paper);
    gridLayout.picture = null;
    drawSnappedLcd();
    const whole = lcdContext.getImageData(0, 0, width, height).data;
    const same = changed.every((v, i) => v === whole[i]), differs = changed.some((v, i) => v !== rows[i]);
    screenImg.data.set(kept);
    drawSnappedLcd();
    return [sizes, same, differs];
}"""


def check_zoom_title(page):
    """At 1× the tooltip gives the size of the face on the actual display."""
    page.evaluate("setZoom('1', false)")
    wait_condition(page, """() => {
        const size = $('screen').getBoundingClientRect();
        const match = /^1× is ([0-9]+) × ([0-9]+) device pixels/.exec($('zoom').title);
        return match && Math.abs(size.width * devicePixelRatio - match[1]) <= 1 &&
            Math.abs(size.height * devicePixelRatio - match[2]) <= 1;
    }""")


def check_one_to_one(page):
    """At one device pixel per dot there is no room for a line. Keep the sharp overlay."""
    check_zoom_title(page)
    page.wait_for_timeout(250)
    assert page.evaluate("""() => {
        drawSnappedLcd();
        const before = lcdCanvas.toDataURL();
        $('lcd-grid').click();
        const same = !lcdCanvas.hidden && lcdCanvas.width === 131 && lcdCanvas.height === 64 &&
            lcdCanvas.toDataURL() === before;
        $('lcd-grid').click();
        return same;
    }"""), '1x changed the HP 48GX LCD with grid lines enabled'


def check_plain_zoom(page):
    """Count the ink in isolated one-dot strokes, even below one pixel per dot."""
    page.evaluate("$('lcd-grid').click()")
    for zoom in ("0.75", "1.25", "2.63", "3"):
        page.evaluate("v => setZoom(v, false)", zoom)
        page.wait_for_timeout(250)
        widths = page.evaluate("""() => {
            if (showGrid || lcdCanvas.hidden) throw Error("missing plain LCD");
            const {x, y, width, height, cols} = lcdMatrix;
            const saved = ctx.getImageData(x, y, width, height);
            const fill = (image) => {
                ctx.putImageData(image, x, y);
                for (let j = 0; j < height; ++j)
                    screenImg.data.set(image.data.subarray(j*width*4, (j+1)*width*4), ((j+y)*screenW+x)*4);
                drawSnappedLcd();
            };
            const strokes = ctx.createImageData(width, height);
            const words = new Uint32Array(strokes.data.buffer);
            for (let j = 0; j < height; ++j) for (let i = 0; i < width; ++i)
                words[j*width+i] = Math.floor(i*cols/width) % 5 === 2 ? 0xff000000 : 0xffffffff;
            fill(strokes);
            const w = lcdCanvas.width, pitch = w / cols;
            const row = lcdContext.getImageData(0, 1, w, 1).data;
            fill(saved);
            const sums = [];
            for (let n = 0; n + 5 <= cols; n += 5) {
                let ink = 0;
                for (let i = Math.round(n*pitch); i < Math.round((n+5)*pitch); ++i)
                    ink += 1 - row[4*i+1] / 255;
                sums.push(ink);
            }
            if (pitch === 3 && row.some(v => v !== 0 && v !== 255)) throw Error("soft integer zoom");
            return [pitch, Math.min(...sums), Math.max(...sums)];
        }""")
        assert max(abs(w - widths[0]) for w in widths[1:]) < .01, (zoom, widths)
    page.evaluate("$('lcd-grid').click()")


def check_lewis_contrast(page):
    """Darken and lighten a running 42S without changing the size."""
    for level, color in ((30, 0x414642), (31, 0x3b3e3a), (30, 0x414642)):
        page.evaluate("""n => {
            const write = (addr, v) => cc('emuMemWrite', 'number', ['number', 'string'], [addr, v.toString(16)]);
            const control = parseInt(Mod.UTF8ToString(Mod._emuMemRead(0x40303, 1)), 16);
            write(0x40303, control | 2);
            write(0x40301, n & 15);
        }""", level)
        wait_condition(page, """(() => {
            const { x, y, width } = gridLayout;
            const i = 4 * ((y + 4) * screenW + x + width - 4);
            return screenImg.data[i+1] === %d;
        })()""" % (color >> 8 & 255))
        glass, cached, blank = page.evaluate("""() => {
            const p = Mod._emuLcdGrid(), w = lcdCanvas.width, h = lcdCanvas.height;
            const a = lcdContext.getImageData(w - Math.floor(w / 8), 0, Math.floor(w / 8), h).data;
            const colors = new Set();
            for (let i = 0; i < a.length; i += 4) colors.add((a[i]<<16) | (a[i+1]<<8) | a[i+2]);
            return [new Int32Array(Mod.HEAPU8.buffer, p, 9)[8], gridLayout.glass, [...colors]];
        }""")
        assert (glass, cached, blank) == (color, color, [color]), (level, glass, cached, blank[:5])


def check_28c_rows(page):
    """Disable one row and compare the gaps with the displayed background row by row."""
    page.evaluate("""() => {
        const write = (addr, v) => cc('emuMemWrite', 'number', ['number', 'string'], [addr, v]);
        write(0x405f0, '00000000');  // second row driver
        write(0x40701, 'e');         // contrast 26 to 30
    }""")
    wait_condition(page, 'gridLayout.colors.includes(0x727c72)')
    colors, wrong = page.evaluate("""() => {
        const {x, y, dx, dy, rows, cols, colors} = gridLayout, wrong = [];
        for (let r = 0; r < rows; ++r) {
            let matches = 0;
            for (let c = 0; c < cols; ++c) {
                const i = 4 * ((y + r * dy + (dy >> 1)) * screenW + x + c * dx + (dx >> 1));
                const a = screenImg.data;
                if ((a[i] << 16 | a[i+1] << 8 | a[i+2]) === colors[r]) ++matches;
            }
            if (matches <= cols / 2) wrong.push(r);
        }
        return [[...colors], wrong];
    }""")
    assert colors[1] == 0xa8c0b0 and colors[30] == 0x727c72 and not wrong, (colors, wrong)


def check_blank_glass(page):
    """The right side of the 71B startup display is an empty horizontal gradient."""
    spread = page.evaluate("""() => {
        const { width, height } = lcdCanvas;
        const data = lcdContext.getImageData(0, 0, width, height).data;
        let spread = 0;
        for (let x = Math.floor(.7 * width); x < .95 * width; x++) {
            for (let y = 1; y < height; y++) {
                const index = (y * width + x) * 4;
                for (let c = 0; c < 3; c++)
                    spread = Math.max(spread, Math.abs(data[index+c] - data[4*x+c]));
            }
        }
        return spread;
    }""")
    assert spread <= 1, f"grid visible across empty HP 71B glass, range {spread}"


def check(browser, args, base, model, width, height, ratio):
    with browser.new_context(viewport={"width": width, "height": height}, device_scale_factor=ratio) as context:
        url = f"{base}/{model}.html" if args.lite else f"{base}/?sessions=off#{model}"
        page = open_page(context, url)
        wait_condition(page, "C.docAvail() && !faceStarting()")
        assert page.evaluate("currentModel.modelId.toLowerCase()") == model
        if page.evaluate("terminalFace"):
            assert page.evaluate("selectKml('real71b-adaptive-1x1.kml', {fresh:true})")
        page.locator("#settings-link" if args.lite else "#b-settings").click()
        label = page.locator("#grid-label")
        if model in ("10b", "20s", "21s"):
            assert label.is_hidden() and page.evaluate("Mod._emuLcdGrid() === 0 && lcdCanvas.hidden")
            if args.pictures:
                page.screenshot(path=args.pictures / f"{args.browser}-{model}-segment.png")
            print("PASS", model, "segment artwork has no grid", flush=True)
            return
        grid = page.locator("#lcd-grid")
        assert label.is_visible() and not grid.is_checked(), "the grid should start off"
        assert label.inner_text().strip() == "LCD pixel borders"
        assert label.evaluate("""e => e.previousElementSibling.contains(document.getElementById('speed'))
            && e.firstElementChild.id === 'lcd-grid' && !e.firstChild.textContent.trim()""")
        if args.lite:
            assert page.locator("#lite-settings-controls input[type=checkbox]").evaluate_all(
                "inputs => inputs.length >= 3 && inputs.every(e => e === e.parentNode.firstChild)")
        else:
            assert page.locator("#tab-settings input[type=checkbox]").evaluate_all(
                "inputs => inputs.length >= 3 && inputs.every(e => e === e.parentNode.firstChild)")
        assert page.evaluate("!showGrid"), "new user has a gridded display"
        grid.check()
        wait_condition(page, "showGrid && !!gridLayout && readPref('grid') === '1'")
        dialog = page.locator("#settings" if args.lite else "[data-panel=settings]")
        if args.pictures:
            page.screenshot(path=args.pictures / f"{args.browser}-{model}-option.png")
        dialog.get_by_text("Close", exact=True).click()
        if not args.lite:
            assert "1× is " in page.locator("#zoom").get_attribute("title")
            if model == "48gx":
                check_one_to_one(page)
                check_plain_zoom(page)
            page.evaluate("setZoom('fit', false)")
        page.wait_for_timeout(400)
        geometry = page.evaluate(COMPARE)
        if model == "71b":
            check_blank_glass(page)
        for expected in ((3.76 / 4.06, 5.86 / 6.2), (1, 1)):
            assert page.evaluate("!!gridLayout && !lcdCanvas.hidden"), "missing area-scaled LCD"
            sizes, same, changed = page.evaluate(EVEN)
            for (low, high, pitch), fraction in zip(sizes, expected):
                assert max(abs(low - fraction), abs(high - fraction)) * pitch < .1, sizes
            assert same and changed, "a changed dot was not painted like the whole LCD"
            page.evaluate("$('lcd-grid').click()")
        assert geometry[0] == (12 if model in ("14b", "22s", "32s", "32sii") else 1), geometry
        name = f"{args.browser}-{model}-{width}-{ratio}"
        if args.pictures:
            page.screenshot(path=args.pictures / f"{name}.png")
            page.locator("#screen-lcd").screenshot(path=args.pictures / f"{name}-lcd.png")
        if model == "48gx" and not args.lite:
            colors = []
            for contrast in ("C0", "F0"):
                page.evaluate("v => cc('emuMemWrite', 'number', ['number', 'string'], [0x101, v])", contrast)
                page.wait_for_timeout(300)
                glass, cache, line = page.evaluate("""() => {
                    drawSnappedLcd();
                    const p = Mod._emuLcdGrid();
                    // One lit dot in the far corner keeps the overlay active.
                    const blank = Object.assign({}, gridLayout, { picture: null });
                    const real = screenImg.data, g0 = blank.glass;
                    const clear = new Uint32Array(real.length / 4);
                    clear.fill((0xff000000 | (g0 & 255) << 16 | g0 & 0xff00 | g0 >> 16) >>> 0);
                    clear[(blank.y + blank.height - Math.ceil(blank.dy/2)) * screenW + blank.x + (blank.dx >> 1)] =
                        0xff000000;
                    screenImg = new ImageData(new Uint8ClampedArray(clear.buffer), screenW, screenH);
                    drawGrid(blank);
                    const [r,g,b] = lcdContext.getImageData(Math.round(lcdCanvas.width / blank.cols), 1, 1, 1).data;
                    screenImg.data.set(real);
                    gridLayout.picture = null;
                    drawSnappedLcd();
                    return [new Int32Array(Mod.HEAPU8.buffer, p, 9)[8], gridLayout.glass,
                        (r << 16) | (g << 8) | b];
                }""")
                print(name, contrast, "glass, cache and line", glass, cache, line, flush=True)
                assert glass == cache == line
                colors.append(glass)
            assert colors[0] != colors[1], colors
        if model == "28c" and not args.lite:
            check_28c_rows(page)
        if model == "71b" and not args.lite:
            assert page.evaluate("selectKml('real71b-terminal.kml', {fresh:true})")
            wait_condition(page, "terminalFace && lcdCanvas.hidden && !gridLayout && !faceStarting()")
            page.locator("#b-settings").click()
            assert label.is_hidden()
            check_zoom_title(page)
            if args.pictures:
                page.screenshot(path=args.pictures / f"{name}-terminal.png")
        if model == "42s":
            if not args.lite:
                check_lewis_contrast(page)
                page.evaluate("$('compact-mode').click()")
                wait_condition(page, "currentModel.kml.includes('compact') && !faceStarting()")
                page.evaluate("$('b-rotate').click()")
                wait_condition(page, "canvas.width > canvas.height && !lcdCanvas.hidden")
                page.evaluate("setZoom('smart', false)")
                page.wait_for_timeout(400)
                page.evaluate(COMPARE)
                if args.pictures:
                    page.screenshot(path=args.pictures / f"{name}-compact-turned.png")
            for value in ("0", "1"):
                page.evaluate("$('lcd-grid').click()")
                page.reload()
                wait_condition(page, "globalThis.__emuwebReady && C.docAvail() && !faceStarting()", timeout=90000)
                assert page.evaluate("v => readPref('grid') === v && showGrid === (v === '1') && "
                                     "$('lcd-grid').checked === showGrid && !!gridLayout", value)
        assert not page.errors, page.errors
        print("PASS", name, geometry, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", nargs="?")
    parser.add_argument("--lite", help="Standalone Lite ZIP or folder")
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    parser.add_argument("--pictures", type=Path)
    parser.add_argument("--models", nargs="+", default=["28c", "42s", "48gx", "71b", "32s", "10b", "20s", "21s"])
    args = parser.parse_args()
    if bool(args.lite) == bool(args.base):
        parser.error("supply the site URL or --lite PACKAGE")
    if args.pictures:
        args.pictures.mkdir(parents=True, exist_ok=True)
    failures = []
    package = lite_pages(args.lite) if args.lite else nullcontext()
    with package as folder, sync_playwright() as pw, getattr(pw, args.browser).launch() as browser:
        base = folder.as_uri() if args.lite else args.base.rstrip("/")
        for model in args.models:
            for size in [(1280, 960, 1.25), (850, 740, 2)]:
                try:
                    check(browser, args, base, model, *size)
                except Exception as err:
                    print("FAIL", model, size, repr(err), flush=True)
                    failures.append((model, size))
                if model in ("10b", "20s", "21s"):
                    break
    assert not failures, failures


if __name__ == "__main__":
    main()
