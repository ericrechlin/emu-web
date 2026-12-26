#!/usr/bin/env python3
"""Replay the HP 49g+/50g SD card settings and firmware through the browser."""
import argparse
from pathlib import Path

from playwright.sync_api import expect, sync_playwright
from browser_helpers import wait_condition, CHROME, finish_memory_recovery, open_page, upload_state

MIB = 1024 * 1024


class Calculator:
    def __init__(self, context, base, model, build):
        self.page = open_page(context, f"{base}/?build={build}#{model}")
        wait_condition(self.page, "C.docAvail() && storageReady")
        finish_memory_recovery(self.page, rpn=True)
        self.points = self.page.evaluate("async () => (await skinButtonMap(currentModel.kml)).byId")
        self.dialog = self.page.locator("#sddlg")

    def key(self, key, button="left"):
        screen = self.page.locator("#screen")
        bounds = screen.bounding_box()
        width, height = screen.evaluate("c => [c.width,c.height]")
        point = self.points[str(key)]
        self.page.mouse.click(bounds["x"] + point["x"] * bounds["width"] / width,
                              bounds["y"] + point["y"] * bounds["height"] / height,
                              button=button, delay=140)
        self.page.wait_for_timeout(210)

    def keys(self, *keys):
        for key in keys:
            self.key(key)

    def assert_working_stack(self):
        # DSKTOP is zero at the firmware's first-use recovery question.
        stack_top, flags = self.page.evaluate("""() => {
          const read = (address, count) => cc("emuMemRead", "string", ["number", "number"], [address, count]);
          return [read(0x806f8, 5), parseInt(read(0x80f19, 1), 16)];
        }""")
        assert int(stack_top, 16), "First start is still at Try To Recover Memory?"
        assert not flags & 4, "First start did not reach the RPN stack"

    def rpl(self, command):
        page = self.page
        wait_condition(page, "Mod._emuIsAsleep() === 1")
        page.locator("#f-object").set_input_files({
            "name": "sd-command.txt", "mimeType": "text/plain", "buffer": command.encode("ascii"),
        })
        expect(page.locator("#status")).to_have_text("sd-command.txt loaded onto the stack")
        # Alpha lock, S T R, right-shift 0 (→), ENTER.
        self.keys(71, 71, 53, 54, 52, 91, 102, 105)
        wait_condition(page, "Mod._emuIsAsleep() === 1")
        return page.evaluate("lastCopied = null; cc('emuStackCopy', null, [], []); lastCopied?.trim()")

    def settings(self):
        self.page.evaluate("window.__emuwebPane.show('stackfiles')")
        self.page.locator("#b-sd").click()
        expect(self.dialog).to_be_visible()

    def close(self):
        self.dialog.get_by_role("button", name="Close", exact=True).click()

    def apply(self, expected):
        self.page.locator("#sd-apply").click()
        expect(self.page.locator("#sd-status")).to_have_text(expected, timeout=20000)


def replay(browser, base, model, build, screens):
    with browser.new_context(viewport={"width": 1320, "height": 950}, accept_downloads=True) as context:
        calc = Calculator(context, base, model, build)
        page = calc.page
        assert page.evaluate("isSdModel()")
        calc.assert_working_stack()
        assert calc.rpl("PINIT 17") == "17"
        calc.settings()
        size = 64 if model == "49g+" else 16
        page.locator("#sd-size").select_option(str(size))
        page.locator("#sd-create").click()
        stem = "x" * 60 if model == "50g" else "replay"
        page.locator("#confirm-input").fill(stem)
        page.locator("#confirm-ok").click()
        expect(page.locator("#sd-status")).to_contain_text("Image saved", timeout=30000)
        calc.apply(f"Inserted {stem}.img.")
        assert page.evaluate("Mod.FS.stat(sdImage()).size") == size * MIB
        if screens and model == "50g" and build == "threads":
            calc.dialog.screenshot(path=screens / "50g-sd-settings.png")
        calc.close()

        # The same ON+C chord as the desktop warm-start replay.
        calc.key(101, button="right")
        calc.key(13)
        page.wait_for_timeout(1700)
        assert calc.rpl("PINIT 17") == "17"
        before = page.evaluate("Mod._emuSdCardWrites()")
        assert calc.rpl("CLEAR 123 :3:WEBSD STO :3:WEBSD RCL") == "123"
        assert page.evaluate("Mod._emuSdCardWrites()") > before
        page.wait_for_function("(Mod._emuSdCardWrites() >>> 0) === sdPersistedWrites", timeout=20000)

        page.reload()
        page.wait_for_function("name => globalThis.__emuwebReady && C.docAvail() && sdImage().endsWith(name)",
                               arg=f"/{stem}.img")
        assert calc.rpl("CLEAR :3:WEBSD RCL") == "123"

        if model == "50g":
            with page.expect_download() as saved:
                page.evaluate("$('b-save').onclick()")
            state = saved.value.path().read_bytes()
        calc.settings()
        with page.expect_download() as exported:
            page.locator("#sd-download").click()
        downloaded = exported.value.path()
        assert downloaded.stat().st_size == size * MIB
        if model == "50g":
            # In a fresh browser the state must find its card by the name on
            # the download, before the user has ever pressed Apply.
            assert exported.value.suggested_filename == stem + ".img"
            with browser.new_context(viewport={"width": 1320, "height": 950}) as clean:
                other = Calculator(clean, base, model, build)
                other.settings()
                other.page.locator("#f-sd").set_input_files({
                    "name": exported.value.suggested_filename, "mimeType": "application/octet-stream",
                    "buffer": downloaded.read_bytes(),
                })
                expect(other.page.locator("#sd-status")).to_contain_text("Image saved", timeout=30000)
                other.close()
                upload_state(other.page, saved.value.suggested_filename, state)
                other.page.wait_for_function("name => sdImage().endsWith(name)", arg=f"/{stem}.img")
                assert other.rpl("CLEAR :3:WEBSD RCL") == "123"
                print("PASS 50g recalled WEBSD from a 64-character image name in a fresh profile", flush=True)
        page.locator("#sd-image").select_option("")
        calc.apply("SD card removed.")
        calc.close()
        assert calc.rpl("PINIT 17") == "17"

        calc.settings()
        page.locator("#f-sd").set_input_files(downloaded)
        expect(page.locator("#sd-status")).to_contain_text("Image saved", timeout=30000)
        name = page.locator("#sd-image option:checked").text_content()
        calc.apply(f"Inserted {name}.")
        calc.close()
        assert calc.rpl("CLEAR :3:WEBSD RCL") == "123"
        assert not page.errors, page.errors
        print(f"PASS {model} ({build}): {size} MiB, ON+C, PINIT, firmware STO/RCL, IndexedDB reload, "
              "eject and image export/import", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("--screens", type=Path)
    parser.add_argument("--build", nargs="+", choices=["threads", "coop"])
    parser.add_argument("--model", nargs="+", choices=["50g", "49g+"])
    args = parser.parse_args()
    # By default a sample: the 50g threaded and the 49g+ cooperative build.
    runs = ([(b, m) for b in args.build or ["threads", "coop"] for m in args.model or ["50g", "49g+"]]
            if args.build or args.model else [("threads", "50g"), ("coop", "49g+")])
    if args.screens:
        args.screens.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=CHROME)
        for build, model in runs:
            replay(browser, args.base.rstrip("/"), model, build, args.screens)
        browser.close()


if __name__ == "__main__":
    main()
