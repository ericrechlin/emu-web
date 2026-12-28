#!/usr/bin/env python3
"""The model read from the head of a state file is the one the core opens, for every model.
GPL-2.0-or-later.

    python3 tools/test_state_models.py http://127.0.0.1:8000/ [--old URL] [--states FILE...] [--browser firefox]

The question before a state is opened (tools/test_open_state.py) stands on it.
--old: a page of an earlier version whose states are tried too. --states: state
files of other programs. Each state is opened with the name of the skin it has
and with that of a skin that is not here; the model must also be right with the
name of every shipped skin of that model.
"""
import argparse
import base64
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

MODELS = {"emu42": "10B 14B 17B 17BII 19BII 20S 21S 22S 27S 28S 32S 32SII 42S", "emu28": "28C", "emu71": "71B",
          "emu48": "38G 39G 39g+ 39gs 40G 40gs 48G 48GX 48SX 48gII 49G 49g+ 50g"}
MAKE = """async () => {
    if (stackStartup) await stackStartup;
    if (C.fileSaveAs("/tmp/for-the-test") !== 1) throw new Error("not saved");
    const bytes = savedStateBytes("/tmp/for-the-test");
    return await new Promise(done => { const r = new FileReader(); r.onload = () => done(r.result.split(",")[1]); r.readAsDataURL(new Blob([bytes])); });
}"""
SKINS = "model => catalog.filter(e => e.modelId === model).map(e => e.kml)"
HEAD = """async state => {
    Mod.FS.writeFile("/tmp/state-to-open", Uint8Array.from(atob(state), c => c.charCodeAt(0)));
    return stateModel("/tmp/state-to-open", await stageForStateFile("/tmp/state-to-open"))?.modelId ?? null;
}"""
# A calculator that is in use is replaced only after a question. Without an answer the page
# waits forever: the test gives this one, and any other question ends it.
OPEN = """async () => {
    if (stackStartup) await stackStartup;
    let answer;
    const late = new Promise((_, stop) => {
        const end = performance.now() + 60000;
        answer = setInterval(() => {
            const asked = $("confirmdlg").open && `${$("confirm-title").textContent} ${$("confirm-ok").textContent}`;
            if (asked && /^Replace this .+[?] Open without saving$/.test(asked)) $("confirm-ok").click();
            else if (asked || performance.now() > end) stop(new Error(`not opened, the page asks: ${asked}`));
        }, 50);
    });
    const opened = await Promise.race([openStatePath("/tmp/state-to-open", "the state", undefined, true), late])
        .finally(() => clearInterval(answer));
    return opened ? currentModel.modelId ?? null : `not opened: ${$("status").textContent}`;
}"""


def renamed(state, name):
    """The state with another skin's name in its head."""
    assert state[14] in (0xfe, 0xff), "not a state file"
    if state[14] == 0xff:
        return state
    end = 20 + int.from_bytes(state[16:20], "little")
    return state[:16] + len(name).to_bytes(4, "little") + name.encode() + state[end:]


def text(state):
    return base64.b64encode(state).decode()


def page_of(ctx, base, model, warnings):
    page = ctx.new_page()
    page.on("console", lambda m: warnings.append(m.text) if "names" in m.text and "the core opened" in m.text else None)
    page.goto(f"{base}?sessions=off#{model.lower()}", wait_until="domcontentloaded")
    page.wait_for_function("model => globalThis.__emuwebReady && C.docAvail() && currentModel?.modelId === model", arg=model, timeout=120000)
    return page


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("base")
    parser.add_argument("--old")
    parser.add_argument("--states", type=Path, nargs="*", default=[])
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    args = parser.parse_args()
    good, bad = 0, 0

    def check(right, what):
        nonlocal good, bad
        good, bad = good + bool(right), bad + (not right)
        if not right:
            print(f"FAIL {what}", flush=True)

    with sync_playwright() as playwright, getattr(playwright, args.browser).launch() as browser:
        for family, names in MODELS.items():
            models, states = names.split(), []
            with browser.new_context() as ctx:
                for model in models:
                    for version, base in (("this version", args.base), ("the old version", args.old)):
                        if base:
                            page = page_of(ctx, base, model, [])
                            states.append((model, f"{model} of {version}", base64.b64decode(page.evaluate(MAKE))))
                            page.close()
            for file in args.states:
                state = file.read_bytes()
                if state[:5].decode("latin1").lower() == family:
                    states.append((None, "/".join(file.parts[-3:]), state))
            with browser.new_context() as ctx:
                warnings = []
                page = page_of(ctx, args.base, models[-1], warnings)
                shipped = page.evaluate("[...new Set(catalog.map(e => e.modelId).filter(Boolean))]")
                check(sorted(shipped) == sorted(models), f"{family}: the page ships {shipped}")
                for model, what, state in states:
                    head = page.evaluate(HEAD, text(state))
                    opened = page.evaluate(OPEN)
                    check(head and head == opened and model in (None, opened), f"{what}: head {head}, opened {opened}")
                    head = page.evaluate(HEAD, text(renamed(state, "a-skin-of-my-own.kml")))
                    other = page.evaluate(OPEN)
                    check(head and head == other, f"{what}, with a skin that is not here: head {head}, opened {other}")
                    for kml in page.evaluate(SKINS, model) if model else []:
                        head = page.evaluate(HEAD, text(renamed(state, kml)))
                        check(head == model, f"{what}, with the skin {kml}: head {head}")
                check(not warnings, f"{family}: {warnings[:3]}")
                print(f"{family}: {len(states)} states of {len(models)} models; {good} right, {bad} wrong so far", flush=True)
    print(f"{good} passed, {bad} failed, {args.browser}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
