#!/usr/bin/env python3
"""Two calculators write different values to the same SD image and recall them after reopening.
GPL-2.0-or-later.
"""
import argparse
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from browser_helpers import finish_memory_recovery, open_page, wait_condition
from test_emu48_sd_card import Calculator, MIB
from test_two_tabs_card import TOLD


class LiteCalculator(Calculator):
    """The same file opened again: the Lite page has the card's controls in its side pane."""
    def __init__(self, context, page):
        self.page = open_page(context, page.resolve().as_uri() + "?sessions=off")
        wait_condition(self.page, "C.docAvail() && storageReady")
        if self.page.locator("#stack").is_hidden():
            self.page.locator("#stack-link").click()
        finish_memory_recovery(self.page, rpn=True)
        self.points = self.page.evaluate("async () => (await skinButtonMap(currentModel.kml)).byId")
        self.dialog = self.page.locator("#sddlg")

    def settings(self):
        self.page.evaluate("renderSdCards()")
        expect(self.dialog).to_be_visible()

    def close(self):
        pass


def mount(calc, name, size=None):
    calc.settings()
    page = calc.page
    if size:
        page.locator("#sd-size").select_option(str(size))
        page.locator("#sd-create").click()
        page.locator("#confirm-input").fill(name)
        page.locator("#confirm-ok").click()
        expect(page.locator("#sd-status")).to_contain_text("Image saved", timeout=30000)
    else:
        page.locator("#sd-image").select_option(label=name)
    calc.apply(f"Inserted {name}.")
    calc.close()
    calc.key(101, button="right")
    calc.key(13)
    page.wait_for_timeout(1700)
    assert calc.rpl("PINIT 17") == "17"


def put(calc, key, value):
    assert calc.rpl(f"CLEAR {value} :3:{key} STO :3:{key} RCL") == str(value)
    calc.page.wait_for_function("(Mod._emuSdCardWrites() >>> 0) === sdPersistedWrites", timeout=30000)


def run(context, args):
    def start():
        if args.lite:
            return LiteCalculator(context, args.lite / f"{args.model.replace('+', 'plus')}.html")
        # Isolate the SD library from conflicts over the saved calculator.
        return Calculator(context, args.base.rstrip("/"), args.model, args.build + "&sessions=off")

    context.add_init_script(TOLD)
    size = 64 if args.model == "49g+" else 16
    name, copy = "shared.img", "shared-1.img"
    a = start()
    mount(a, name, size)
    put(a, "BASESD", 123)
    b = start()
    mount(b, name)
    assert b.rpl("CLEAR :3:BASESD RCL") == "123"
    put(a, "WEBSD", 111)
    put(b, "WEBSD", 222)
    images = b.page.evaluate("""async () => {
        const db = await new Promise(done => Mod.IDBFS.getDB("/persist", (err, db) => done(db)));
        return new Promise(done => {
            const read = db.transaction("FILE_DATA").objectStore("FILE_DATA").getAllKeys();
            read.onsuccess = () => done(read.result.filter(k => k.startsWith(SD_DIR + "/")).map(cardBase));
        });
    }""")
    assert sorted(images) == sorted([name, copy]), f"after both SD writes: {images}"
    b.page.locator("#confirmdlg[open]").wait_for(timeout=7000)
    said = b.page.locator("#confirm-text").text_content()
    assert name in said and copy in said and "Both are kept" in said, said
    b.page.locator("#confirm-ok").click()
    put(b, "LATER", 333)
    b.settings()
    expect(b.page.locator("#sd-image option:checked")).to_have_text(copy)
    with b.page.expect_download() as download:
        b.page.locator("#sd-download").click()
    assert download.value.suggested_filename == copy
    assert download.value.path().stat().st_size == size * MIB
    b.close()
    for calc in (a, b):
        assert not calc.page.errors, calc.page.errors
        calc.page.close()
    for image, wanted in ((name, "111"), (copy, "222")):
        calc = start()
        assert sorted(calc.page.evaluate("sdLibrary()")) == sorted([name, copy])
        mount(calc, image)
        assert calc.rpl("CLEAR :3:BASESD RCL") == "123"
        got = calc.rpl("CLEAR :3:WEBSD RCL")
        assert got == wanted, (image, got, wanted)
        if image == copy:
            assert calc.rpl("CLEAR :3:LATER RCL") == "333"
        assert not calc.page.errors, calc.page.errors
        calc.page.close()
    print(f"PASS {args.browser} {args.model} {'Lite' if args.lite else args.build} shared SD {size} MiB, 123 in both, 111 and 222, then 333 in the copy", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", nargs="?")
    parser.add_argument("--lite", type=Path, help="folder of the Lite pages")
    parser.add_argument("--model", choices=("49g+", "50g"), default="50g")
    parser.add_argument("--browser", choices=("chromium", "firefox"), default="chromium")
    parser.add_argument("--build", choices=("threads", "coop"), default="threads")
    args = parser.parse_args()
    if bool(args.base) == bool(args.lite):
        parser.error("give the address or --lite FOLDER")
    with sync_playwright() as pw, getattr(pw, args.browser).launch() as browser:
        with browser.new_context(viewport={"width": 1320, "height": 950}, accept_downloads=True) as context:
            run(context, args)


if __name__ == "__main__":
    main()
