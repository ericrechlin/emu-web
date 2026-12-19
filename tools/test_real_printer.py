#!/usr/bin/env python3
"""Exercise the printer panel, export and firmware through the packaged browser app."""
import argparse
import base64
from io import BytesIO
from pathlib import Path
import traceback

from PIL import Image, ImageChops
from browser_helpers import finish_memory_recovery
from playwright.sync_api import sync_playwright

import topbar_controls

SHOWN = "17B 17BII 19BII 27S 28C 28S 42S 38G 39G 39g+ 39gs 48SX 48G 48GX 48gII 49g+ 50g".split()
HIDDEN = "10B 14B 20S 21S 22S 32S 32SII 40G 40gs 49G 71B".split()


def open_model(page, args, model, navigate=True):
    slug = model.lower().replace("+", "plus")
    if navigate:
        page.goto(f"{args.base.rstrip('/')}/?build={args.build}&sessions=off#{slug}", wait_until="domcontentloaded")
    page.wait_for_function(
        "(id) => globalThis.__emuwebReady && C.docAvail() && currentModel?.modelId === id",
        arg=model, timeout=45000)


def open_printer(page, args, model="50g"):
    open_model(page, args, model)
    topbar_controls.select(page, '#skin', page.locator('#skin optgroup[label="Photo"] option').first.get_attribute("value"))
    page.wait_for_function("!adaptiveFace")
    page.get_by_role("button", name="Printer", exact=True).click()


def write_graphic(page, columns, lines):
    page.evaluate("""([columns, lines]) => {
        for (const [index, line] of lines.entries()) {
            if (index) printer.write(4);
            printer.writeBytes([27, columns, ...line]);
        }
        renderPaper();
    }""", [columns, lines])


def photo(page):
    url = page.evaluate("""async () => {
        const image = document.querySelector('#printer-photo');
        await image.decode();
        const result = document.createElement('canvas');
        result.width = image.naturalWidth;
        result.height = image.naturalHeight;
        const ctx = result.getContext('2d');
        ctx.drawImage(image, 0, 0);
        ctx.drawImage(document.querySelector('#printer-paper'), 151, 0);
        return result.toDataURL();
    }""")
    return Image.open(BytesIO(base64.b64decode(url.split(",")[1]))).convert("RGB")


def geometry(page, args):
    open_printer(page, args)
    width = 131
    sample = Image.open(args.sample).convert("RGB") if args.sample else None
    mask = [[(sample.getpixel((158 + 3 * x, 437 + 3 * y)) == (0, 0, 0)
              if sample else x in (0, width - 1) or y in (0, 79))
             for x in range(width)] for y in range(80)]
    lines = [[sum(mask[y + bit][x] << bit for bit in range(8)) for x in range(width)]
             for y in range(0, 80, 8)]
    write_graphic(page, width, lines)
    # A trailing firmware LF is already one extra row in the plain bitmap.
    page.evaluate("printer.write(4); renderPaper()")
    actual = photo(page)
    paper = actual.crop((151, 413, 663, 680))
    expected = Image.new("RGB", (512, 267), "white")
    dots = Image.new("1", (131, 80), 1)
    dots.putdata([not bit for row in mask for bit in row])
    expected.paste(dots.resize((393, 240), Image.Resampling.NEAREST).convert("RGB"), (16, 24))
    assert ImageChops.difference(paper, expected).getbbox() is None
    assert actual.getpixel((151, 412)) != (255, 255, 255)
    assert actual.getpixel((151, 680)) != (255, 255, 255)
    if sample:
        reference = sample.crop((151, 413, 663, 680))
        diff = ImageChops.difference(paper, reference)
        print(f"sample diff: {paper.width * paper.height - diff.getchannel(0).histogram()[0]} pixels; bbox {diff.getbbox()}")
        aligned = Image.new("RGB", paper.size, "white")
        aligned.paste(reference.crop((7, 24, 400, 264)), (16, 24))
        print(f"sample shifted +9 px diff: {ImageChops.difference(paper, aligned).getbbox()}")
        if args.output:
            actual.save(args.output / "131x80.png")
            diff.save(args.output / "131x80-diff.png")
    if args.output:
        page.screenshot(path=args.output / "real-printer.png", full_page=True)


def feed(page, args):
    open_printer(page, args)
    button = page.get_by_role("button", name="Feed paper")
    handle = page.get_by_role("slider", name="Printer scale")
    image = page.locator("#printer-photo")
    original = image.bounding_box()["width"]
    box = image.bounding_box()
    assert box["y"] + box["height"] < page.viewport_size["height"]
    handle.scroll_into_view_if_needed()
    bounds = handle.bounding_box()
    page.mouse.move(bounds["x"] + bounds["width"] / 2, bounds["y"] + bounds["height"] / 2)
    page.mouse.down()
    page.mouse.move(bounds["x"] + bounds["width"] / 2 + 45, bounds["y"] + bounds["height"] / 2)
    page.mouse.up()
    assert image.bounding_box()["width"] > original
    assert button.evaluate("el => getComputedStyle(el).cursor") == "pointer"
    for key, row in [("Enter", 8), ("Space", 16)]:
        button.press(key)
        assert page.evaluate("printer.status.row") == row
        shown = photo(page)
        assert shown.getpixel((151, 677 - row * 3)) == (255, 255, 255)
        assert shown.getpixel((151, 676 - row * 3)) != (255, 255, 255)
    def click_triangle():
        button.scroll_into_view_if_needed()
        box = image.bounding_box()
        page.mouse.click(box["x"] + box["width"] * 675 / 800,
                         box["y"] + box["height"] * 1055 / 1644)

    click_triangle()
    assert page.evaluate("printer.status.row") == 24
    handle.press("Home")
    assert abs(image.bounding_box()["width"] - original) < 1
    click_triangle()
    assert page.evaluate("printer.status.row") == 32
    assert page.evaluate("printer.getText()") == ""
    write_graphic(page, 1, [[255]])
    assert photo(page).getpixel((167, 676)) == (0, 0, 0)
    button.click()
    shown = photo(page)
    assert shown.getpixel((167, 652)) == (0, 0, 0)
    assert shown.getpixel((167, 676)) == (255, 255, 255)
    before = page.evaluate("printer.paperRows")
    page.get_by_role("button", name="Paper advance").click()
    assert page.evaluate("printer.paperRows") == before + 8
    page.locator("#paper-tear").click()
    page.locator("#confirm-cancel").click()
    assert page.evaluate("printer.paperRows") == before + 8
    page.locator("#paper-tear").click()
    page.locator("#confirm-ok").click()
    assert page.evaluate("printer.status.row") == 0
    page.get_by_role("checkbox", name="Real printer").uncheck()
    write_graphic(page, 1, [[255]])
    plain = page.locator("#paper-bitmap")
    rows = page.evaluate("printer.paperRows")
    plain.click()
    page.locator("#confirm-cancel").click()
    assert page.evaluate("printer.paperRows") == rows
    plain.press("Enter")
    page.locator("#confirm-ok").click()
    assert page.evaluate("printer.paperRows") == 0


def power(page, args):
    open_printer(page, args)
    switch = page.get_by_role("button", name="Printer power")
    feed = page.get_by_role("button", name="Feed paper")
    patches = page.locator(".printer-off-overlay")
    assert switch.evaluate("el => getComputedStyle(el).cursor") == "pointer"
    assert switch.get_attribute("aria-pressed") == "true"
    assert patches.count() == 2
    assert not any(patch.is_visible() for patch in patches.all())

    # Substitute the WASM collector for a batch that has reached the browser
    # but has yet to be drained by the frame loop.
    page.evaluate("""() => {
        window.queuePrinterBytes = bytes => {
            const originalDrain = Mod._emuPrinterDrain;
            const ptr = Mod._emuPrinterStaging();
            let pending = bytes.length;
            Mod._emuPrinterDrain = () => {
                if (!pending) { Mod._emuPrinterDrain = originalDrain; return 0; }
                Mod.HEAPU8.set(bytes, ptr);
                const length = pending;
                pending = 0;
                return length;
            };
        };
        queuePrinterBytes([65, 27, 2, 255]);
        document.querySelector('#printer-power').click();
    }""")
    assert switch.get_attribute("aria-pressed") == "false"
    assert all(patch.is_visible() for patch in patches.all())
    feed.click()
    page.evaluate("queuePrinterBytes([88, 4]); drainPrinter()")
    assert page.evaluate("[printer.getText(), printer.status.row]") == ["A", 0]
    # Undrained off-state output must also be discarded when powering on.
    page.evaluate("queuePrinterBytes([89]); document.querySelector('#printer-power').click()")
    page.evaluate("queuePrinterBytes([66]); drainPrinter()")
    assert page.evaluate("printer.getText()") == "AB"
    assert not any(patch.is_visible() for patch in patches.all())

    switch.click()
    assert switch.get_attribute("aria-pressed") == "false"
    page.reload()
    open_model(page, args, "50g", navigate=False)
    # The printer's panel is still open after the reload.
    page.wait_for_function("window.__emuwebPane.open().includes('printer')")
    assert switch.get_attribute("aria-pressed") == "false"
    if args.output:
        page.screenshot(path=args.output / "power-off.png")
    switch.press("Enter")
    assert switch.get_attribute("aria-pressed") == "true"
    if args.output:
        page.screenshot(path=args.output / "power-on.png")
    feed.press("Space")
    assert page.evaluate("printer.status.row") == 8
    switch.press("Space")
    assert switch.get_attribute("aria-pressed") == "false"


def model_tabs(page, args):
    open_model(page, args, "50g")
    catalog = page.evaluate("""async () => (await Promise.all(
        ['emu28', 'emu42', 'emu48', 'emu71'].map(family =>
            fetch('calculators/' + family + '/catalog.json').then(r => r.json()))
        )).flat().map(entry => entry.modelId)""")
    assert set(catalog) == set(SHOWN + HIDDEN)
    printer_tab = page.locator('[data-tab="printer"]')
    mismatches = []
    # A sample of each list (one per family that has a printer, and models
    # without one); the catalog check above covers every model's listing.
    for model in ("28C", "42S", "48GX", "50g", "10B", "49G", "71B"):
        open_model(page, args, model)
        if printer_tab.is_visible() != (model in SHOWN):
            mismatches.append(model)
    assert not mismatches, mismatches

    open_printer(page, args)
    page.evaluate("location.hash = '#49g'")
    open_model(page, args, "49G", navigate=False)
    assert not printer_tab.is_visible()
    # The printer panel leaves with its model and comes back with one.
    assert page.evaluate("window.__emuwebPane.open()") == []
    page.evaluate("location.hash = '#10b'")
    open_model(page, args, "10B", navigate=False)
    assert not printer_tab.is_visible()
    assert page.evaluate("window.__emuwebPane.collapsed()")
    page.evaluate("location.hash = '#50g'")
    open_model(page, args, "50g", navigate=False)
    assert printer_tab.is_visible()
    page.wait_for_function("window.__emuwebPane.open().includes('printer')")


def png_export(page, args):
    open_printer(page, args)
    write_graphic(page, 1, [[255]])
    assert page.get_by_role("checkbox", name="Real printer").is_checked()
    with page.expect_download() as event:
        page.get_by_role("button", name="Save PNG").click()
    png = Image.open(event.value.path())
    pbm = page.evaluate("Array.from(printer.toPBM())")
    assert event.value.suggested_filename == "hp82240.png"
    assert png.size == (166, 8)
    assert png.convert("1").tobytes() == Image.open(BytesIO(bytes(pbm))).tobytes()


def firmware_keys(page, *sequence):
    page.locator("#screen").focus()
    for key in sequence:
        page.keyboard.press(key, delay=150)
        page.wait_for_timeout(300)
    page.wait_for_timeout(600)


def firmware_50g(page, args):
    model = "50g"
    open_model(page, args, model)
    kml = "real50g-adaptive.kml"
    assert page.evaluate("k => selectKml(k, { fresh: true })", kml)
    finish_memory_recovery(page, rpn=True)
    screen = page.locator("#screen")
    points = page.evaluate("async k => (await skinButtonMap(k)).byId", kml)

    def buttons(*ids):
        for id_ in ids:
            p = points[str(id_)]
            box = screen.bounding_box()
            width, height = screen.evaluate("canvas => [canvas.width, canvas.height]")
            page.mouse.click(box["x"] + p["x"] * box["width"] / width,
                             box["y"] + p["y"] * box["height"] / height, delay=150)
            page.wait_for_timeout(550)

    pr1 = ("F7", "F7", "KeyP", "KeyR", "F7", "Digit1", "Enter")
    firmware_keys(page, "Escape", "Digit5", "Enter", *pr1)
    page.wait_for_timeout(2200)
    default_text = page.evaluate("drainPrinter(); printer.getText().trim()")
    assert default_text == "", f"{model} default port printed {default_text!r}"

    firmware_keys(page, "Escape", "Digit3", "Digit4")
    buttons(62)  # Change sign
    firmware_keys(page, "Enter", "F7", "F7", "KeyC", "KeyF", "F7", "Enter")
    firmware_keys(page, "Escape", "Digit5", "Enter", *pr1)
    page.wait_for_function("""() => {
        drainPrinter();
        return ['5', '5.'].includes(printer.getText().trim()) &&
          printer.status.row > 0 && Mod._emuPrinterOverflow() === 0 &&
          printer.getBitmap().data.some((value, i) => i % 4 === 0 && value === 0);
    }""", timeout=12000)
    page.get_by_role("button", name="Printer", exact=True).click()
    if args.output:
        page.screenshot(path=args.output / f"ir-{model}.png", full_page=True)
    print(f"{model}: default empty, -34 CF prints {page.evaluate('printer.getText().trim()')!r}", flush=True)
    assert "Infrared" in page.locator("#printer-ir-help").inner_text()
    assert "-34 CF" in page.locator("#printer-ir-help").inner_text()


def firmware_default_power(page, args, model):
    open_model(page, args, model)
    assert page.evaluate("globalThis.__emuwebBuild.coop") == (args.build == "coop")
    switch = page.locator("#printer-power")
    assert switch.get_attribute("aria-pressed") == "true"
    assert page.evaluate("readPref('printerPowered')") is None
    assert page.evaluate("[printer.getText(), printer.status.row]") == ["", 0]
    screen = page.locator("#screen")
    command = ("KeyP", "KeyR", "Digit1", "Enter")
    screen.focus()
    page.keyboard.press("Escape", delay=160)
    # ON/ATTN can discard a digit during firmware startup. Check the actual
    # stack before asking the printer to distinguish input from output.
    page.wait_for_timeout(3000)
    for key in ("Digit5", "Enter"):
        page.keyboard.press(key, delay=160)
        page.wait_for_timeout(500)
    page.evaluate("lastCopied = null; cc('emuStackCopy', null, [], [])")
    page.wait_for_function("['5', '5.'].includes(lastCopied?.trim())", timeout=5000)
    for key in command:
        page.keyboard.press(key, delay=160)
        page.wait_for_timeout(450)
    # Let the app's normal frame loop deliver the firmware's IR bytes.
    page.wait_for_function("""() => ['5', '5.'].includes(printer.getText().trim()) &&
        printer.status.row > 0 && Mod._emuPrinterOverflow() === 0""", timeout=12000)

    page.get_by_role("button", name="Printer", exact=True).click()
    assert switch.get_attribute("aria-pressed") == "true"
    assert page.evaluate("readPref('printerPowered')") is None
    if args.output:
        page.screenshot(path=args.output / f"pr1-default-power-{model}.png", full_page=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("--build", default="threads", choices=("threads", "coop"))
    parser.add_argument("--sample", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--case", action="append")
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)
    # The paper, its export, the power switch and which models have a printer,
    # then firmware prints: IR from an HP 50g and PR1 on an HP-28C.
    cases = {test.__name__: test for test in (geometry, model_tabs, png_export, power)}
    cases["IR-50g"] = firmware_50g
    for model in ("28C",):
        cases[f"PR1-default-power-{model}"] = lambda page, args, model=model: firmware_default_power(page, args, model)
    failed = 0
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        for name in args.case or cases:
            context = browser.new_context(viewport={"width": 1440, "height": 1050}, accept_downloads=True)
            page = context.new_page()
            page.set_default_timeout(15000)  # a busy machine (suites run in parallel) is slow, not wrong
            try:
                cases[name](page, args)
                print("PASS", name, flush=True)
            except Exception:
                failed += 1
                print("FAIL", name, flush=True)
                traceback.print_exc()
                if args.output:
                    page.screenshot(path=args.output / f"failed-{name}.png", full_page=True)
            finally:
                context.close()
    raise SystemExit(bool(failed))


if __name__ == "__main__":
    main()
