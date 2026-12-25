#!/usr/bin/env python3
"""HP 50g with a ROM file of the user's own: saves, reloads and a change of the skin keep the stack and port 2.
GPL-2.0-or-later.

    python3 tools/test_emu48_flash_file.py http://127.0.0.1:8000/ [--build coop] [--browser firefox]

included  the ROM that comes with the page
same      the user's own copy of that ROM
filled    a ROM file that already has an object in port 2, as Emu48+ writes it, and a new calculator
moved     that file together with the state that belongs to it, as taken over from Emu48+
"""
import argparse
import struct
import sys

from playwright.sync_api import sync_playwright

from test_emu48_flash import FLASH_MAGIC, download, native_state, upload
from test_emu48_sd_card import Calculator

ADD = """async bytes => { await addRomFiles([new File([Uint8Array.from(atob(bytes), c => c.charCodeAt(0))], "rom.49g")]); await persistQueue; return romSource("rom.49g"); }"""
STACK = "() => { lastCopied = null; cc('emuStackCopy', null, [], []); return lastCopied?.trim(); }"


def ready(calc):
    page = calc.page
    page.wait_for_function("globalThis.__emuwebReady && currentModel?.modelId === '50g' && C.docAvail()", timeout=90000)
    page.wait_for_timeout(1500)
    page.wait_for_function("Mod._emuIsAsleep() === 1")
    calc.points = page.evaluate("async () => (await skinButtonMap(currentModel.kml)).byId")


def baked(rom, state):
    """The ROM file with the pages of port 2 that the state carries, and the state without them."""
    count = struct.unpack_from("<I", state, len(state) - 12)[0]
    records = state[-(44 + count * 2050):-44]
    rom = bytearray(rom)
    for at in range(0, len(records), 2050):
        page = struct.unpack_from("<H", records, at)[0]
        rom[page * 2048:page * 2048 + 2048] = records[at + 2:at + 2050]
    return bytes(rom), native_state(state)


def way(browser, args, name):
    import base64
    with browser.new_context(viewport={"width": 1320, "height": 950}, accept_downloads=True) as context:
        calc = Calculator(context, args.base.rstrip("/"), "50g", args.build)
        page, wrong = calc.page, []

        def same(stack, objects, when):
            got = page.evaluate(STACK)
            if got != stack:
                wrong.append(f"{when}: stack {got!r}, not {stack!r}")
            for label, content in objects.items():
                got = calc.rpl(f"IFERR :2:{label} RCL THEN DROP 0 END")
                if got != content:
                    wrong.append(f"{when}: port 2 {label} {got!r}, not {content!r}")
                calc.rpl(f"CLEAR {stack}")

        objects = {}
        if name != "included":
            rom = bytes(page.evaluate("[...Mod.FS.readFile(ASSET_DIR + '/rom.49g')]"))
            if name in ("filled", "moved"):
                calc.rpl("CLEAR 41 :2:BEFORE STO 777")
                rom, state = baked(rom, download(page))
                objects["BEFORE"] = "41"
            source = page.evaluate(ADD, base64.b64encode(rom).decode())
            assert source == "user", f"the page did not take the ROM file: {source}"
            page.reload()
            ready(calc)
            if name == "filled":
                page.evaluate("async () => { await restartCalculator(currentModel); }")
                page.wait_for_timeout(1500)
                from browser_helpers import finish_memory_recovery
                finish_memory_recovery(page, rpn=True)
            if name == "moved":
                upload(page, state)
                page.wait_for_timeout(1500)
                same("777", objects, "the state from Emu48+")
        for turn in (1, 2, 3):
            calc.rpl(f"CLEAR {500 + turn} :2:NEW{turn} STO {777 + turn}")
            objects[f"NEW{turn}"] = str(500 + turn)
            for _ in range(3):
                assert page.evaluate("saveSession()"), "not saved"
            page.wait_for_timeout(500)
            same(str(777 + turn), objects, f"after save {turn}")
            assert page.evaluate("saveSession()"), "not saved"
            page.reload()
            ready(calc)
            same(str(777 + turn), objects, f"after reload {turn}")
        skins = page.evaluate("[...$('skin').options].map(o => o.value)")
        for kml in [kml for kml in skins if kml != page.evaluate("currentModel.kml")][:2]:
            page.evaluate("kml => { $('skin').value = kml; $('skin').dispatchEvent(new Event('change', { bubbles: true })); }", kml)
            page.wait_for_function("kml => currentModel?.kml === kml", arg=kml, timeout=60000)
            ready(calc)
            same("780", objects, f"with the skin {kml}")
        if page.errors:
            wrong.append(str(page.errors))
        print(f"{'FAIL' if wrong else 'PASS'} {name}{': ' + '; '.join(wrong)[:900] if wrong else ''}", flush=True)
        return not wrong


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("base")
    parser.add_argument("--build", choices=("threads", "coop"), default="threads")
    parser.add_argument("--browser", choices=("chromium", "firefox"), default="chromium")
    args = parser.parse_args()
    good = []
    with sync_playwright() as playwright, getattr(playwright, args.browser).launch() as browser:
        for name in ("included", "same", "filled", "moved"):
            try:
                good.append(way(browser, args, name))
            except Exception as error:
                good.append(False)
                print(f"FAIL {name}: {(str(error) or repr(error)).splitlines()[0][:300]}", flush=True)
    print(f"{sum(good)} passed, {len(good) - sum(good)} failed")
    return 0 if all(good) else 1


if __name__ == "__main__":
    sys.exit(main())
