#!/usr/bin/env python3
"""A key pressed right after the page has stopped the calculator is not lost.
GPL-2.0-or-later.

    python3 tools/test_keys_after_pause.py http://127.0.0.1:8000/ [--model 42s] [--build coop]
    python3 tools/test_keys_after_pause.py --lite DIR|ZIP [--model 42s]

Copy, saving, loading and others stop the calculator and start it again. In the
same task of the page in which that ends, before the calculator's own thread has
had another turn, a key goes down. No clock and no load is involved: a calculator
that does not run yet ignores the key every time. Then 12 is completed and read
back from the calculator itself.

The other cases are guards: a key held since before is let go at that moment, and
a new calculator starts while a key is held, which it must not have down.
"""
import argparse
import json
import re
from pathlib import Path

from playwright.sync_api import sync_playwright

from browser_helpers import finish_memory_recovery
from lite_pages import lite_pages

# Keys that a new calculator needs before it takes digits.
MODELS = {"28c": ("Escape",), "42s": ("Escape",), "48gx": ("F6", "Escape"), "71b": ("Escape",)}
READY = "() => globalThis.__emuwebReady && C.docAvail()"

# One case; the page's action and the key's edge are in one task.
ACT = """async ({ action, edge }) => {
    const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
    const screen = document.getElementById("screen");
    const send = type => screen.dispatchEvent(new KeyboardEvent(type,
        { code: "Digit1", key: "1", keyCode: 49, bubbles: true, cancelable: true }));
    const file = `/tmp/keys-after-pause.${STATE_EXT}`;
    screen.focus();
    if (action === "load" && C.fileSaveAs(file) !== 1) return { problem: "not saved" };
    if (edge === "release") { send("keydown"); await wait(150); }
    let done = true;
    const copy = () => { lastCopied = null; cc("emuStackCopy", null, [], []); return lastCopied !== null; };
    if (action === "debugger") { cc("emuDbgBreak", null, [], []); await wait(300); }
    const started = performance.now();
    if (action === "copy") done = copy();
    else if (action === "paste") { cc("emuSetPasteText", null, ["string"], ["5"]); cc("emuStackPaste", null, [], []); }
    else if (action === "clock") cc("emuSyncClock", null, [], []);
    else if (action === "debugger") { copy(); cc("emuDbgRun", null, [], []); cc("emuDbgOff", null, [], []); }
    else if (action === "save") done = C.fileSaveAs(file) === 1;
    else if (action === "load") done = C.fileOpen(file, "") === 1;
    else done = await selectKml(currentModel.kml, { fresh: true });
    const took = performance.now() - started, state = Mod._getState();
    send(edge === "release" ? "keyup" : "keydown");
    if (edge === "press") { await wait(150); send("keyup"); }
    if (Mod.FS.analyzePath(file).exists) Mod.FS.unlink(file);
    // A held key keeps the calculator awake: Copy waits for it, and is refused.
    return { problem: done || (action === "copy" && edge === "release") ? "" : "refused", state, took };
}"""

# What the calculator holds, once it has been the same three times.
VALUE = """async () => {
    const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
    let last = null, same = 0;
    for (let attempt = 0; attempt < 40 && same < 2; ++attempt) {
        await wait(150);
        lastCopied = null;
        cc("emuStackCopy", null, [], []);
        for (let i = 0; i < 50 && lastCopied === null; ++i) await wait(10);
        const text = (lastCopied || "").trim();
        same = text === last ? same + 1 : 0;
        last = text;
    }
    await wait(300);
    return last;
}"""


def press(page, *keys):
    for key in keys:
        page.keyboard.press(key, delay=150)
        page.wait_for_timeout(250)


def value(page, model):
    text = page.evaluate(VALUE)
    if model == "71b":
        return text.removeprefix(">")
    try:
        return f"{float(text.replace(',', '')):g}"
    except ValueError:
        return text


def clear(page, model):
    """An empty line on the HP-71B, 0 in the others."""
    page.locator("#screen").focus()
    for _ in range(5):
        if model == "71b":
            page.keyboard.press("Escape", delay=300)
        else:
            press(page, "0", "Enter")
        if value(page, model) == ("" if model == "71b" else "0"):
            return
    raise SystemExit(f"{model}: not clear: {page.evaluate(VALUE)!r}")


def expected(model, action, edge):
    """What the calculator may hold in the end, as a pattern."""
    if action in ("copy", "paste") and edge == "release" and model == "71b":
        return "1+2"                            # the 1 repeats while they wait for the calculator, and are refused
    if action == "paste":                       # a 5 goes into the line of the HP-71B
        return "512"
    # The HP-71B's 1 is in its line when it is let go; a state loaded since
    # then or a new calculator knows nothing of it.
    return "2" if edge == "release" and action in ("load", "new") else "12"


def check(page, model, build, action, edge, tries):
    wanted, longest = expected(model, action, edge), 0
    wrong = []
    for _ in range(tries):
        clear(page, model)
        for attempt in range(5):
            result = page.evaluate(ACT, dict(action=action, edge=edge))
            if not result["problem"]:
                break
            clear(page, model)
        page.wait_for_timeout(1500 if action == "new" else 300)
        if action == "new" and model == "48gx":
            finish_memory_recovery(page)
        elif action == "new":
            press(page, *MODELS[model])
        press(page, "2")
        if model != "71b":
            press(page, "Enter")
        actual = value(page, model)
        # State 0: the calculator ran when the action ended.
        if not re.fullmatch(wanted, actual) or result["problem"] or result["state"] != 0:
            wrong.append([result["problem"], result.get("state"), actual])
        longest = max(longest, result.get("took", 0))
    print(json.dumps(dict(model=model, build=build, action=action, edge=edge, expected=wanted,
                          tries=tries, wrong=wrong, longest_ms=round(longest))), flush=True)
    return len(wrong)


def run(browser, address, model, build, tries):
    with browser.new_context(viewport={"width": 900, "height": 1100}, offline=build == "lite") as context:
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)[:200]))
        page.goto(address)
        page.wait_for_function(READY, timeout=120_000)
        assert page.evaluate("() => globalThis.__emuwebBuild.coop") == (build != "threads")
        page.wait_for_timeout(1500)
        page.locator("#screen").focus()
        press(page, *MODELS[model])
        cases = [(action, edge) for action in ("copy", "save", "load") for edge in ("press", "release")]
        if model == "71b":
            cases += [(action, edge) for action in ("clock", "paste") for edge in ("press", "release")]
        if build != "lite":
            cases += [("debugger", "press"), ("new", "release")]
        failures = sum(check(page, model, build, action, edge, 1 if action == "new" else tries)
                       for action, edge in cases)
        if errors:
            print(f"{model} {build}: page errors {errors[:3]}")
        return failures + len(errors)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("base", nargs="?", help="address of the site")
    parser.add_argument("--lite", help="a Lite package, its folder or ZIP")
    parser.add_argument("--model", choices=MODELS, action="append")
    parser.add_argument("--build", choices=("coop", "threads"), action="append")
    parser.add_argument("--tries", type=int, default=3)
    args = parser.parse_args()
    if bool(args.base) == bool(args.lite):
        parser.error("give the site's address or --lite")
    failures = 0
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        for model in args.model or MODELS:
            if args.lite:
                with lite_pages(args.lite) as folder:
                    failures += run(browser, (Path(folder) / f"{model}.html").as_uri(), model, "lite", args.tries)
                continue
            for build in args.build or ("threads", "coop"):
                failures += run(browser, f"{args.base.rstrip('/')}/?build={build}&sessions=off#{model}",
                                model, build, args.tries)
    print("%d wrong" % failures)
    return int(failures > 0)


if __name__ == "__main__":
    raise SystemExit(main())
