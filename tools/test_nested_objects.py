#!/usr/bin/env python3
"""An object file with lists inside lists: up to 1,000 load, 200,000 are refused, and the page goes on.
GPL-2.0-or-later.

    python3 tools/test_nested_objects.py http://127.0.0.1:8000/ [--build coop] [--browser firefox]
    python3 tools/test_nested_objects.py --lite PACKAGE
"""
import argparse
import signal
import sys

from playwright.sync_api import sync_playwright

from lite_pages import lite_pages
from test_two_tabs import Tabs, enter, expect, value

LIMIT = 240     # seconds for one model; a page that hangs has no limit of its own
# model: the first 8 bytes of a file, the prolog of a list, its end
MODELS = {
    "48gx": (b"HPHP48-R", 0x02A74, 0x0312B),
    "50g": (b"HPHP49-C", 0x02A74, 0x0312B),
    "28c": (b"HPHP28-C", 0x02A96, 0x02F90),
    "28s": (b"HPHP28-S", 0x02A96, 0x02F90),
}
LOAD = """async bytes => {
    const ok = await loadObject(new File([new Uint8Array(bytes)], "nested.hp"));
    return [ok, $("status").textContent];
}"""


def nested(model, levels):
    head, prolog, end = MODELS[model]
    word = lambda number: [number >> 4 * i & 15 for i in range(5)]
    nibbles = word(prolog) * levels + word(end) * levels
    return head + bytes(a | b << 4 for a, b in zip(nibbles[::2], nibbles[1::2]))


def until(page, what, seconds=60):
    """wait_for_function needs eval, which the Lite pages do not allow."""
    for _ in range(seconds * 5):
        if page.evaluate(what):
            return
        page.wait_for_timeout(200)
    raise AssertionError(f"{what}: not after {seconds} s")


def begin(page, model):
    """Past the first screen of a new calculator."""
    page.locator("#screen").focus()
    if model in ("48gx", "50g") and not page.evaluate("rplStackInitialized(currentModel.model)"):
        page.keyboard.press("F6", delay=150)     # do not try to recover the memory
        until(page, "rplStackInitialized(currentModel.model) && !!Mod._emuIsAsleep()")
        page.keyboard.press("Escape" if model == "48gx" else "F6", delay=150)
    else:
        page.keyboard.press("Escape", delay=150)
    page.wait_for_timeout(800)
    until(page, "!!Mod._emuIsAsleep()")


def one(tabs, model):
    page = tabs.open(model)
    begin(page, model)
    enter(page, "123")
    expect(value(page), "123", "level 1 at the start")

    def load(levels, wanted):
        until(page, "!!Mod._emuIsAsleep()")
        ok, text = page.evaluate(LOAD, list(nested(model, levels)))
        print(f"{model}: {levels} lists, one inside the other: {'loaded' if ok else 'refused'}: {text}", flush=True)
        expect(ok, wanted, f"{levels} lists")
        return text

    assert "valid" in load(200000, False), "refused for another reason than the object"
    enter(page, "77")
    expect(value(page), "77", "level 1 after the refused file")
    load(2, True)
    # The last one: the calculator itself is long busy with the display of 1,000 lists.
    load(1000, True)
    page.wait_for_timeout(2000)
    assert page.evaluate("!!C.docAvail()"), "the page has no calculator any more"
    page.close(run_before_unload=False)


def main():
    parser = argparse.ArgumentParser(description="See the head of this file.")
    parser.add_argument("base", nargs="?")
    parser.add_argument("--lite")
    parser.add_argument("--build", default="")
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    parser.add_argument("--only", nargs="*", default=list(MODELS), choices=list(MODELS))
    args = parser.parse_args()
    failed = []

    def late(*_):
        raise TimeoutError(f"not finished after {LIMIT} s")
    signal.signal(signal.SIGALRM, late)

    def run(base):
        with sync_playwright() as playwright, getattr(playwright, args.browser).launch() as browser:
            for model in args.only:
                tabs = Tabs(browser, base, bool(args.lite))
                if args.build:
                    opened = tabs.open
                    tabs.open = lambda name: opened(name, f"?build={args.build}")
                signal.alarm(LIMIT)
                try:
                    one(tabs, model)
                    expect(tabs.errors, [], "errors of the page")
                except Exception as error:
                    failed.append(model)
                    print(f"FAIL {model}: {str(error).splitlines()[0]} {tabs.errors}", flush=True)
                finally:
                    signal.alarm(0)
                tabs.ctx.close()

    if args.lite:
        with lite_pages(args.lite) as folder:
            run(folder.as_uri())
    else:
        run(args.base.rstrip("/") + "/")
    if failed:
        print("FAIL nested objects:", *failed)
        return 1
    print(f"PASS nested objects, {', '.join(args.only)}, {args.browser}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
