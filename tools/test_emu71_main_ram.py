#!/usr/bin/env python3
"""Load the existing Game of Life test LEX into MAIN with expanded RAM."""
import argparse
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from run_checks import SKIPPED


def load_once(page, path):
    page.locator("#f-load").set_input_files(path)
    page.locator("#load-yes:not([hidden]), #load-ok:not([hidden])").first.wait_for(timeout=20000)
    if page.locator("#load-yes").is_visible():
        page.locator("#load-yes").click()
    expect(page.locator("#load-ok")).to_be_visible(timeout=20000)
    report = page.locator("#load-report").inner_text().strip()
    page.locator("#load-ok").click()
    return report


def prompt(page):
    assert page.evaluate("""async () => {
      const atPrompt = () => C.displayOn() && Mod._emuIsAsleep() &&
        Mod.UTF8ToString(Mod._emuMemRead(0x2f47e, 4)) === "10E3";
      for (let tries = 0; tries < 6; ++tries) {
        if (atPrompt()) return true;
        await pressKeys([27]);
        if (await waitUntil(atPrompt, 650)) return true;
      }
      return false;
    }"""), "HP-71B did not reach the empty BASIC prompt"


def load(page, path):
    refused = 0
    for _ in range(3):
        prompt(page)
        report = load_once(page, path)
        if "the HP-71B CPU is not waiting for a key" in report and not refused:
            # The calculator's clock can wake the CPU just when the loader puts
            # it to sleep. The loader says so and changes nothing: once more.
            refused += 1
            print(f"SECOND TRY {refused}: {report}", flush=True)
            continue
        if "HP-71B is busy" not in report and "not at its command line" not in report:
            return report
    return report


def command(page, text):
    return page.evaluate("""async text => {
      await pressKeys([27]);
      cc("emuSetPasteText", null, ["string"], [text]);
      cc("emuStackPaste", null, [], []);
      await pressKeys([13]);
      await waitUntil(() => Mod._emuIsAsleep(), 2000);
      lastCopied = "";
      cc("emuStackCopy", null, [], []);
      return lastCopied;
    }""", text)


def main_bounds(page):
    return page.evaluate("""() => [0x2f558, 0x2f571, 0x2f5b2].map(addr =>
      parseInt([...Mod.UTF8ToString(Mod._emuMemRead(addr, 5))].reverse().join(""), 16))""")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lite", type=Path, help="the Lite page of the HP-71B")
    parser.add_argument("--life-dir", type=Path, help="folder with the LIFELEX.dat of test_emu71_bigscreen.py")
    parser.add_argument("--matrix", action="store_true")
    parser.add_argument("--port-cycle", action="store_true", help="only test the independent and reclaimed RAM cases")
    parser.add_argument("--probe", action="store_true")
    parser.add_argument("--base", help="use the hosted threaded build for the same cases")
    args = parser.parse_args()
    if bool(args.lite) == bool(args.base):
        parser.error("give --lite FILE or --base URL")
    lex = args.life_dir / "LIFELEX.dat" if args.life_dir else None
    if not (lex and lex.is_file()):
        print("SKIPPED loading a LEX file into expanded RAM: --life-dir with LIFELEX.dat is missing")
        return SKIPPED
    arrangements = [([], False, ""), ([(0, 32)], False, "")]
    cycles = [([(0, 32), (3, 64)], True, phase) for phase in ("free", "claim")]
    if args.matrix:
        arrangements += [([(0, 32)], True, "")]
        arrangements += [([(port, size)], port % 2 == 0, "")
                         for port, size in enumerate((4, 8, 16, 32, 64, 96))]
        arrangements += [([(0, 32), (3, 64)], True, ""), *cycles]
    if args.port_cycle:
        arrangements = cycles
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        for modules, preload, phase in arrangements:
            with browser.new_context(offline=not args.base) as context:
                page = context.new_page()
                if args.base:
                    page.goto(f"{args.base}/?build=threads&sessions=off#71b")
                    page.wait_for_function("globalThis.__emuwebReady && EMU === 'emu71'")
                else:
                    page.goto(args.lite.resolve().as_uri() + "?sessions=off")
                    page.locator("#stack-link").click(timeout=25000)
                prompt(page)
                base_ram = main_bounds(page)[2]
                if modules:
                    if args.base:
                        page.evaluate("() => {renderPorts(); $('portdlg').showModal();}")
                    for port, size in modules:
                        page.locator(f"select[data-port='{port}']").select_option("ram")
                        page.locator(f"select[data-port-size='{port}']").select_option(str(size * 1024))
                        if size == 16:
                            # Auto partitions this size into sixteen 1 K
                            # chips, beyond the eight chips the dialog accepts.
                            page.locator(f"select[data-port-chips='{port}']").select_option("1")
                    page.locator("#port-apply").click()
                    expect(page.locator("#port-apply")).to_be_enabled(timeout=30000)
                    for port, size in modules:
                        selected = (f"[data-port-now='{port}']" if args.base
                                    else f"select[data-port='{port}'] option:checked")
                        expect(page.locator(selected)).to_contain_text(f"{size}K")
                    if args.base:
                        page.evaluate("() => $('portdlg').close()")
                    for _ in range(4):
                        if main_bounds(page)[2] > base_ram:
                            break
                        # ON/ATTN lets the ROM finish its module-change
                        # processing before the main-memory loader starts.
                        page.evaluate("() => pressKeys([27])")
                        page.wait_for_timeout(300)
                    if main_bounds(page)[2] == base_ram:
                        # Let the ROM process the configuration and explicitly
                        # claim the RAM if the calculator still lists it apart.
                        command(page, "DISP MEM")
                        for port, _ in modules:
                            command(page, f"FREE PORT({port})")
                            command(page, f"CLAIM PORT({port})")
                    assert main_bounds(page)[2] > base_ram, ("RAMEND did not grow", modules, main_bounds(page))
                if preload:
                    basic = load(page, Path(__file__).parent / "fixtures/emu71/workfile-android.lif")
                    assert "WORKFILE" in basic, (modules, basic)
                if phase:
                    before = main_bounds(page)[2]
                    result = command(page, "FREE PORT(3)")
                    freed = main_bounds(page)[2]
                    print("FREE PORT(3)", result, hex(before), hex(freed), flush=True)
                    assert freed < before, (result, before, freed)
                    if phase == "claim":
                        result = command(page, "CLAIM PORT(3)")
                        claimed = main_bounds(page)[2]
                        print("CLAIM PORT(3)", result, hex(freed), hex(claimed), flush=True)
                        assert claimed == before, (result, before, claimed)
                config = main_bounds(page)
                report = load(page, lex)
                print(modules, "with BASIC" if preload else "no BASIC", [hex(n) for n in config], report, flush=True)
                if args.probe:
                    continue
                assert "LIFELEX  LEX file, 457 bytes" in report, (modules, config, report)
                if preload:
                    prompt(page)
                    names = page.evaluate("() => lifSnapshot()")
                    assert names and any(name.startswith("WORKFILE") for name in names), (modules, names)



if __name__ == "__main__":
    sys.exit(main())
