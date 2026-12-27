#!/usr/bin/env python3
"""Exercise flash-backed port 2 through firmware STO/RCL and web state saves."""
import argparse
import base64
import struct
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

import topbar_controls

from browser_helpers import CHROME, finish_memory_recovery, upload_state, wait_condition
from test_emu48_sd_card import Calculator
from test_shared_rom_sessions import pick


READ = "CLEAR IFERR :2:WEBFLASH RCL THEN 0 END"
FLASH_MAGIC = b"EWFLASH1"


def switch(calc, model):
    pick(calc.page, model)
    finish_memory_recovery(calc.page, rpn=True)
    calc.points = calc.page.evaluate("async () => (await skinButtonMap(currentModel.kml)).byId")


def store(calc, value):
    result = calc.rpl(f"CLEAR {value} :2:WEBFLASH STO :2:WEBFLASH RCL")
    assert result == str(value), (value, result)


def rom_hash(page):
    return page.evaluate("sha256HexSync(Mod.FS.readFile(ASSET_DIR + '/rom.49g'))")


def contrast(page):
    return page.evaluate("cc('emuMemRead', 'string', ['number', 'number'], [0x101, 2])")


def download(page):
    page.evaluate("window.__emuwebPane.show('stackfiles')")
    with page.expect_download() as exported:
        topbar_controls.click(page, "#b-save")
    return exported.value.path().read_bytes()


def upload(page, state):
    upload_state(page, "flash.e48", state)
    expect(page.locator("#status")).to_have_text("opened flash.e48")


def native_state(state):
    if not state.endswith(FLASH_MAGIC):
        return state
    count = struct.unpack_from("<I", state, len(state) - 12)[0]
    return state[:-(44 + count * 2050)]


def replay(browser, base, build, extended):
    with browser.new_context(viewport={"width": 1320, "height": 950}, accept_downloads=True) as context:
        calc = Calculator(context, base, "50g", build)
        page = calc.page
        calc.assert_working_stack()
        store(calc, 123)
        # Set a non-default contrast in the Saturn's display registers.
        page.evaluate("cc('emuMemWrite', 'number', ['number', 'string'], [0x101, 'C0'])")
        initial_contrast = contrast(page)
        initial_rom = rom_hash(page)
        first = download(page)
        switch(calc, "49g+")
        calc.assert_working_stack()
        other_rom = rom_hash(page)
        switch(calc, "50g")
        resumed_contrast = contrast(page)
        result = calc.rpl(READ)
        print(f"{build} 50g after switch: port 2 {result!r}, contrast {initial_contrast} → {resumed_contrast}, "
              f"49g+ ROM {other_rom}", flush=True)
        assert result == "123"
        assert resumed_contrast == initial_contrast == "C0"
        assert rom_hash(page) == initial_rom
        assert initial_rom == other_rom == page.evaluate("async () => (await bundledRomIndex())['rom-215.49g'].sha256")
        assert 0 < len(first) - len(native_state(first)) < 128 * 1024
        if not extended:
            assert not page.errors, page.errors
            return

        sizes = [len(download(page)) for _ in range(3)]
        assert sizes == [len(first)] * 3, sizes

        assert page.evaluate("saveSession()")
        page.reload()
        page.wait_for_function("globalThis.__emuwebReady && currentModel?.modelId === '50g' && C.docAvail()")
        assert calc.rpl(READ) == "123"

        topbar_controls.click(page, "#b-new")
        page.locator("#confirm-ok").click()
        expect(page.locator("#status")).to_contain_text("memory cleared")
        page.wait_for_function("""() => Mod._emuIsAsleep() === 1 &&
          JSON.parse(cc("emuDbgDescribe", "string", [], [])).pc === "0497F" """)
        assert not page.evaluate("rplStackInitialized(currentModel.model)")
        expect(page.locator("#memory-recovery-toast")).to_have_text(
            "Calculator reset. Press No to start a fresh calculator.")
        finish_memory_recovery(page, rpn=True)
        assert calc.rpl(READ) == "0"
        legacy = native_state(download(page))
        store(calc, 456)
        second = download(page)
        upload(page, first)
        assert calc.rpl(READ) == "123"
        upload(page, second)
        assert calc.rpl(READ) == "456"
        assert calc.rpl("CLEAR :2:WEBFLASH PURGE IFERR :2:WEBFLASH RCL THEN 0 END") == "0"
        deleted = download(page)
        upload(page, first)
        upload(page, deleted)
        assert calc.rpl(READ) == "0"
        upload(page, legacy)
        assert calc.rpl(READ) == "0"
        assert not page.errors, page.errors
        print(f"PASS {build} 50g: reload, New, independent saved states and native-only legacy state", flush=True)


def shared_firmware(browser, base, build):
    with browser.new_context(viewport={"width": 1320, "height": 950}, accept_downloads=True) as context:
        calc = Calculator(context, base, "49g+", build)
        page = calc.page
        calc.assert_working_stack()
        store(calc, 215)
        image = rom_hash(page)
        saved = download(page)
        flash = saved[len(native_state(saved)):]
        assert flash.endswith(FLASH_MAGIC)
        switch(calc, "48gII")
        calc.assert_working_stack()
        state = download(page)
        # The 48gII firmware has no RPL flash port. Exercise the chip's
        # state handling with a page captured on the other 2.15 model.
        assert state == native_state(state)
        upload(page, state + flash)
        switch(calc, "49g+")
        assert calc.rpl(READ) == "215"
        switch(calc, "48gII")
        assert download(page).endswith(flash)
        assert rom_hash(page) == image
        switch(calc, "49G")
        calc.assert_working_stack()
        store(calc, 1196)
        switch(calc, "49g+")
        switch(calc, "49G")
        assert calc.rpl(READ) == "1196"
        assert not page.errors, page.errors
        print(f"PASS {build} 49g+, 48gII and 49G: independent flash across model switches", flush=True)


STORED = """async () => { const db = await new Promise(done => Mod.IDBFS.getDB(PERSIST, (error, db) => done(db)));
    const files = db.transaction("FILE_DATA").objectStore("FILE_DATA"), all = {};
    return new Promise(done => { files.openCursor().onsuccess = event => { const at = event.target.result;
        if (!at) return done(all);
        if (at.value.contents && /^.persist.(states|originals)./.test(at.key)) all[at.key.split("/").pop()] = [...at.value.contents];
        at.continue(); }; }); }"""


def unopened(browser, base, build):
    """Save state as keeps the saved state that this tab neither wrote nor opened, whatever the tab knows of it."""
    from test_emu48_flash_file import ADD, Own       # that file uses this one
    with browser.new_context(viewport={"width": 1320, "height": 950}, accept_downloads=True) as context:
        address = f"{base}/?build={build}#50g"

        def refused():
            wait_condition(page, "$('confirmdlg').open || /needs the ROM/.test($('status').textContent)", timeout=20000)
            if page.evaluate("$('confirmdlg').open"):
                page.locator("#confirm-ok").click()
            wait_condition(page, "/needs the ROM/.test($('status').textContent)", timeout=30000)

        other = Calculator(context, base, "48GX", build)       # opened before there is a saved state
        calc = Own(context, address)
        page = calc.page
        rom = (Path(__file__).resolve().parents[1] / "web/bundled-roms/emu48/rom-210.49g").read_bytes()
        calc.own_rom(rom)
        store(calc, 123)
        first = download(page)
        page.evaluate("persistQueue")
        assert calc.rpl("CLEAR :2:WEBFLASH PURGE IFERR :2:WEBFLASH RCL THEN 0 END") == "0"
        store(calc, 456)
        page.evaluate("saveSession()")
        page.evaluate("() => { globalThis.before = true; void useIncludedRom(); }")
        for title in ("Use the included ROM", "Keep this"):
            wait_condition(page, "title => $('confirmdlg').open && $('confirm-title').textContent.startsWith(title)", arg=title, timeout=20000)
            page.locator("#confirm-ok").click()
        wait_condition(page, "!globalThis.before && globalThis.__emuwebReady && C.docAvail() && storageReady", timeout=90000)
        finish_memory_recovery(page, rpn=True)
        page.wait_for_timeout(1500)
        page.evaluate("() => { globalThis.setItem = Storage.prototype.setItem; Storage.prototype.setItem = () => { throw new DOMException('full', 'QuotaExceededError'); }; status(''); $('b-resume').click(); }")
        refused()

        def kept(where, saved, earlier):
            where.evaluate("persistQueue")
            files, said = where.evaluate(STORED), where.locator("#status").text_content()
            assert bytes(files.pop("state.e48")) == saved, "the new state is not stored"
            assert sorted(map(bytes, files.values())) == sorted(earlier), f"the earlier state is gone: {list(files)}"
            return files, said

        second = download(page)
        files, said = kept(page, second, [first])
        assert [name for name in files if name in said], said
        store(calc, 789)
        third = download(page)                  # over this tab's own: no copy
        kept(page, third, [first])
        # Another ROM and model without a reload: Resume state refuses what this tab itself wrote.
        page.evaluate("() => { Storage.prototype.setItem = setItem; }")
        assert page.evaluate(ADD, base64.b64encode(rom).decode()) == "user"
        switch(calc, "48GX")
        page.evaluate("() => { status(''); $('b-resume').click(); }")
        refused()
        own = download(page)
        files, said = kept(page, own, [first, third])
        assert [name for name in files if name in said and bytes(files[name]) == third], said
        third, earlier = own, [first, third]
        fourth = download(other.page)           # its file system has no saved state
        files, said = kept(other.page, fourth, [*earlier, third])
        assert [name for name in files if name in said and bytes(files[name]) == third], said
        page.reload()
        wait_condition(page, "globalThis.__emuwebReady && C.docAvail() && storageReady", timeout=90000)
        assert page.evaluate("names => names.every(name => $(name))", list(files)), "Settings does not offer them"
        assert not page.errors, page.errors
        print(f"PASS {build}: Save state as keeps a state that Resume state could not open, and another tab's", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("--build", choices=("threads", "coop"), default="threads")
    parser.add_argument("--only-unopened", action="store_true")
    parser.add_argument("--extended", action="store_true", help="also exercise New, state files and the other 49-series models")
    args = parser.parse_args()
    with sync_playwright() as playwright, playwright.chromium.launch(executable_path=CHROME) as browser:
        unopened(browser, args.base.rstrip("/"), args.build)
        if args.only_unopened:
            return
        replay(browser, args.base.rstrip("/"), args.build, args.extended)
        if args.extended:
            shared_firmware(browser, args.base.rstrip("/"), args.build)


if __name__ == "__main__":
    main()
