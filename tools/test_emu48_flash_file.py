#!/usr/bin/env python3
"""HP 50g family with a ROM file of the user's own: saves, reloads and a change of the skin keep stack, variables and port 2.
GPL-2.0-or-later.

    python3 tools/test_emu48_flash_file.py http://127.0.0.1:8000/ [--build coop] [--browser firefox]
        [--model 49G|49g+|48gII] [--old URL] [--pair ROM STATE] [--only WAY ...]
    python3 tools/test_emu48_flash_file.py --lite PACKAGE [--browser firefox]

included      the ROM that comes with the page
same          the user's own copy of that ROM
filled        a ROM file that already has an object in port 2, as Emu48+ writes it, and a new calculator:
              the ROM is an unknown one, the calculator runs without the ROM patch
moved         that file together with the state that belongs to it, as taken over from Emu48+
other         as moved; then the state is changed so that its fingerprint does not fit, and opened with
              another ROM file: what the page did with such states must stay
old-included, old-moved   (with --old, the address of version 1.0) as included and moved, but
              version 1.0 stored the calculator that this version opens
pair          (with --pair ROM STATE) as moved, with files that Emu48+ itself wrote: 41 in port 2 as
              BEFORE and in the variable VBEFORE, 777 on the stack
The HP 48gII has no port 2 for the user: there only the stack and a variable are looked at.
"""
import argparse
import base64
import struct
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

from browser_helpers import wait_condition, finish_memory_recovery, open_page, upload_state
from lite_pages import lite_pages
from test_emu48_flash import FLASH_MAGIC, download, native_state, upload
from test_emu48_sd_card import Calculator

ADD = """async bytes => { await addRomFiles([new File([Uint8Array.from(atob(bytes), c => c.charCodeAt(0))], "rom.49g")]); await persistQueue; return romSource("rom.49g"); }"""
STACK = "() => { lastCopied = null; cc('emuStackCopy', null, [], []); return lastCopied?.trim(); }"
PATCH = r"() => (C.kmlLog().match(/Patch (hp49-[0-9]+\.gpatch) loaded\./) || [])[1] || null"


def ready(calc):
    page = calc.page
    wait_condition(page, "id => globalThis.__emuwebReady && currentModel?.modelId === id && C.docAvail()",
                           arg=calc.model, timeout=90000)
    page.wait_for_timeout(1500)
    wait_condition(page, "Mod._emuIsAsleep() === 1")
    calc.points = page.evaluate("async () => (await skinButtonMap(currentModel.kml)).byId")


class Own(Calculator):
    def __init__(self, context, address, model="50g"):
        self.page, self.model = open_page(context, address), model
        wait_condition(self.page, "C.docAvail() && storageReady")
        finish_memory_recovery(self.page, rpn=True)
        ready(self)

    def flash(self):
        return self.model != "48gII"

    def store(self, name, value, stack):
        """The value in port 2 and in a variable, and a number on the stack."""
        port = f"{value} :2:{name} STO " if self.flash() else ""
        self.rpl(f"CLEAR {port}{value} 'V{name}' STO {stack}")

    def own_rom(self, rom):
        source = self.page.evaluate(ADD, base64.b64encode(rom).decode())
        assert source == "user", f"the page did not take the ROM file: {source}"
        self.page.reload()
        ready(self)


def read_rom(page):
    """Avoid transferring four million individual numbers for a nibble ROM."""
    text = page.evaluate("""() => new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onerror = () => reject(reader.error);
        reader.onload = () => resolve(reader.result.split(',')[1]);
        reader.readAsDataURL(new Blob([Mod.FS.readFile(ASSET_DIR + '/rom.49g')]));
    })""")
    return base64.b64decode(text, validate=True)


def baked(rom, state):
    """The ROM file with the pages of port 2 that the state carries, and the state without them."""
    if not state.endswith(FLASH_MAGIC):
        return rom, state
    count = struct.unpack_from("<I", state, len(state) - 12)[0]
    records = state[-(44 + count * 2050):-44]
    rom = bytearray(rom)
    expanded = len(rom) == 4 * 1024 * 1024
    assert expanded or len(rom) == 2 * 1024 * 1024
    if expanded:
        assert max(rom) < 16
    for at in range(0, len(records), 2050):
        page = struct.unpack_from("<H", records, at)[0]
        data = records[at + 2:at + 2050]
        if expanded:  # 49G. The state always packs two nibbles per byte, low first.
            data = bytes(n for byte in data for n in (byte & 15, byte >> 4))
        start = page * len(data)
        assert start + len(data) <= len(rom)
        rom[start:start + len(data)] = data
    return bytes(rom), native_state(state)


def misfit(state):
    """The state with one more bit cleared in an erased place of its last flash page: another fingerprint."""
    state = bytearray(state)
    end = len(state) - 44
    at = max(i for i in range(end - 2048, end) if state[i] == 0xFF)
    state[at] = 0x7F
    return bytes(state)


def left_by_1_0(browser, args, name, model):
    """The ROM file and the state, as version 1.0 stored it with an object in port 2."""
    with browser.new_context(viewport={"width": 1320, "height": 950}, accept_downloads=True) as context:
        calc = Own(context, f"{args.old.rstrip('/')}/?build={args.build}#{model}", model)
        rom = read_rom(calc.page)
        own = name == "old-moved"
        if own:
            calc.store("BEFORE", 41, 777)
            rom, state = baked(rom, download(calc.page))
            calc.own_rom(rom)
            upload(calc.page, state)
            calc.page.wait_for_timeout(1500)
        calc.store("OLD", 45, 776)
        assert calc.page.evaluate("saveSession()"), "1.0 did not save"
        assert calc.page.evaluate(STACK) == "776"
        return rom if own else None, download(calc.page)


def way(browser, args, name, address, model):
    old = left_by_1_0(browser, args, name, model) if name.startswith("old-") else None
    with browser.new_context(viewport={"width": 1320, "height": 950}, accept_downloads=True) as context:
        calc = Own(context, address, model)
        page, wrong = calc.page, []

        def same(stack, objects, when):
            """Expected and found, in the log for every step."""
            wanted, found = {"stack": stack}, {"stack": page.evaluate(STACK)}
            for label, content in objects.items():
                for place in ([f":2:{label}"] if calc.flash() else []) + [f"'V{label}'"]:
                    wanted[place] = content
                    found[place] = calc.rpl(f"IFERR {place} RCL THEN DROP 0 END")
                calc.rpl(f"CLEAR {stack or ''}".strip())
            wrong.extend(f"{when}: {place} {found[place]!r}, not {wanted[place]!r}"
                         for place in wanted if found[place] != wanted[place])
            print(f"  {model} {name}, {when}: expected {wanted}, found {'the same' if found == wanted else found}", flush=True)

        objects = {}
        if old:
            rom, state = old
            if rom:
                calc.own_rom(rom)
                objects["BEFORE"] = "41"
            objects["OLD"] = "45"
            upload(page, state)
            page.wait_for_timeout(1500)
            same("776", objects, "the state from version 1.0")
        elif name == "pair":
            rom, state = (Path(file).read_bytes() for file in args.pair)
            calc.own_rom(rom)
            objects["BEFORE"] = "41"
            upload(page, state)
            page.wait_for_timeout(1500)
            same("777", objects, "the files from Emu48+")
        elif name != "included":
            rom = plain = read_rom(page)
            if name != "same":
                calc.store("BEFORE", 41, 777)
                rom, state = baked(rom, download(page))
                objects["BEFORE"] = "41"
            calc.own_rom(rom)
            if name == "filled":
                page.evaluate("async () => { await restartCalculator(currentModel); }")
                page.wait_for_timeout(1500)
                finish_memory_recovery(page, rpn=True)
                calc.rpl("CLEAR 41 'VBEFORE' STO 777")
            if name in ("moved", "other"):
                upload(page, state)
                page.wait_for_timeout(1500)
                # These cores restart a calculator whose ROM file differs from the one noted in its state,
                # as in 1.0: memory and port 2 stay, the stack is empty.
                same(None, objects, "the state from Emu48+")
        for turn in (1, 2, 3):
            calc.store(f"NEW{turn}", 500 + turn, 777 + turn)
            objects[f"NEW{turn}"] = str(500 + turn)
            for _ in range(3):
                assert page.evaluate("saveSession()"), "not saved"
            page.wait_for_timeout(500)
            same(str(777 + turn), {}, f"after save {turn}")
            assert page.evaluate("saveSession()"), "not saved"
            page.reload()
            ready(calc)
            same(str(777 + turn), objects, f"after reload {turn}")
        # Lite omits the KML log. The comparisons above read the actual flash objects.
        patch = "no KML log in Lite" if args.lite else page.evaluate(PATCH)
        if name == "other":
            state = download(page)
            assert state.endswith(FLASH_MAGIC), "no flash pages in the state"
            upload(page, misfit(state))
            page.wait_for_timeout(1500)
            same(None, objects, "a state with another fingerprint")
            calc.rpl("CLEAR 5")
            calc.own_rom(plain)
            upload_state(page, "flash.e48", state)
            page.wait_for_timeout(1500)
            text = page.locator("#status").text_content()
            if "needs the ROM that was used to save its flash memory" not in text:
                wrong.append(f"a state of another ROM file: {text!r}")
        elif not args.lite:
            skins = page.evaluate("[...$('skin').options].map(o => o.value)")
            for kml in [kml for kml in skins if kml != page.evaluate("currentModel.kml")][:2]:
                page.evaluate("kml => { $('skin').value = kml; $('skin').dispatchEvent(new Event('change', { bubbles: true })); }", kml)
                wait_condition(page, "kml => currentModel?.kml === kml", arg=kml, timeout=60000)
                ready(calc)
                same("780", objects, f"with the skin {kml}")
        if page.errors:
            wrong.append(str(page.errors))
        print(f"{'FAIL' if wrong else 'PASS'} {model} {name}, ROM patch: {patch}{': ' + '; '.join(wrong)[:900] if wrong else ''}", flush=True)
        return not wrong


def run(args, address):
    good = []
    ways = ["included", "same", "filled", "moved"] + (["other"] if args.model != "48gII" else [])
    if args.old:
        ways += ["old-included", "old-moved"]
    if args.pair:
        ways.append("pair")
    with sync_playwright() as playwright, getattr(playwright, args.browser).launch() as browser:
        for name in args.only or ways:
            try:
                good.append(way(browser, args, name, address, args.model))
            except Exception as error:
                good.append(False)
                print(f"FAIL {args.model} {name}: {(str(error) or repr(error)).splitlines()[0][:300]}", flush=True)
    print(f"{sum(good)} passed, {len(good) - sum(good)} failed: {' '.join(args.only or ways)}{'' if args.pair or args.only else ' (without the pair from Emu48+: no files given)'}")
    return 0 if good and all(good) else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("base", nargs="?")
    parser.add_argument("--build", choices=("threads", "coop"), default="threads")
    parser.add_argument("--browser", choices=("chromium", "firefox"), default="chromium")
    parser.add_argument("--model", choices=("50g", "49g+", "49G", "48gII"), default="50g")
    parser.add_argument("--old", help="the address of version 1.0")
    parser.add_argument("--pair", nargs=2, metavar=("ROM", "STATE"), help="files of the 50g written by Emu48+")
    parser.add_argument("--only", nargs="+")
    parser.add_argument("--lite", help="the Lite package (ZIP or folder)")
    args = parser.parse_args()
    if args.lite:
        assert args.model == "50g" and not args.old, "the 50g's Lite page only"
        with lite_pages(Path(args.lite)) as folder:
            return run(args, f"{folder.as_uri()}/50g.html")
    return run(args, f"{args.base.rstrip('/')}/?build={args.build}#{args.model}")


if __name__ == "__main__":
    sys.exit(main())
