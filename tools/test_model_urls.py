#!/usr/bin/env python3
"""Exercise calculator routing in Chromium using real, bundled firmware."""
import argparse

from playwright.sync_api import TimeoutError, sync_playwright

import topbar_controls
from browser_helpers import HYPHENATED_MODELS, MODEL_NAMES

MODELS = {
    "emu28": "28C",
    "emu42": "42S",
    "emu48": "48GX",
    "emu71": "71B",
}


def running(page, family, model):
    page.wait_for_function(
        "([family, model]) => globalThis.__emuwebReady && C.docAvail() && EMU === family && currentModel?.modelId === model",
        arg=[family, model], timeout=15000)


def exercise(browser, base, build, check):
    for family, model in MODELS.items():
        with browser.new_context() as context:
            page = context.new_page()
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(f"{base}?build={build}&model={model}")
            try:
                running(page, family, model)
            except TimeoutError:
                check(False, f"{build} model-only request {family}/{model}", page.input_value("#calc"))
            else:
                check("emu=" not in page.url and "model=" not in page.url,
                      f"{build} model-only request {family}/{model}", page.url)
            page.goto(f"{base}?build={build}&emu={family}&model={model}")
            running(page, family, model)
            check("model=" not in page.url, f"{build} legacy family/model {family}/{model}", page.url)
            page.goto(base)
            running(page, family, model)
            check(not errors, f"{build} bare URL remembers {family}/{model}", errors)


def exercise_hashes(browser, base, build, check):
    with browser.new_context() as context:
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        query = f"?build={build}&sessions=off"
        # A sample: each family, a hyphenated name, a "+" in the slug.
        for value, name in MODEL_NAMES.items():
            family, model = value.split("/")
            slug = model.lower().replace("+", "plus")
            page.goto("about:blank")
            page.goto(f"{base}{query}#{slug}")
            page.wait_for_function("globalThis.__emuwebReady")
            check(page.input_value("#calc") == value and page.evaluate("C.docAvail() && currentModel?.modelId") == model
                  and page.url.endswith(f"{query}#{slug}"),
                  f"{build} bookmark #{slug} opens {value}", page.input_value("#calc"))
            token = ("HP-" if model in HYPHENATED_MODELS else "HP ") + model
            # Faceplate titles spell the model as the picker does
            # ("Eric's Real HP-10B, Adaptive").
            spellings = {token}
            skins = page.evaluate("id => catalog.filter(entry => entry.modelId === id)"
                                  ".map(entry => [entry.modelName, entry.title])", model)
            about = page.locator("#about-model").text_content()
            check(about == name and page.title() == f"{token} — emu-web"
                  and all(label == token and any(t in title for t in spellings) for label, title in skins),
                  f"{build} display name for #{slug}", [about, page.title(), skins])

        page.goto(f"{base}{query}&emu=emu71&model=71B#49gplus")
        page.wait_for_function("globalThis.__emuwebReady")
        check(page.input_value("#calc") == "emu48/49g+" and page.url.endswith(f"{query}#49gplus"),
              f"{build} hash takes priority and legacy parameters are consumed", page.url)
        page.goto(f"{base}{query}&emu=emu71")
        running(page, "emu71", "71B")
        check(page.url.endswith(f"{query}#71b"), f"{build} legacy engine-only link canonicalized", page.url)
        page.goto("about:blank")
        page.goto(f"{base}{query}#unknown-model")
        page.wait_for_function("globalThis.__emuwebReady")
        check(page.input_value("#calc") == "emu48/50g" and page.url.endswith(f"{query}#50g"),
              f"{build} unknown hash opens the default without looping", page.url)
        page.reload()
        page.wait_for_function("globalThis.__emuwebReady")
        check(page.input_value("#calc") == "emu48/50g" and page.url.endswith(f"{query}#50g"),
              f"{build} default bookmark reloads", page.url)

        page.goto("about:blank")
        page.goto(f"{base}{query}&emu=emu48&model=48GX")
        running(page, "emu48", "48GX")
        history_length = page.evaluate("history.length")
        page.evaluate("window.sameDocument = true")
        page.select_option("#calc", "emu48/49g+")
        running(page, "emu48", "49g+")
        check(page.url.endswith(f"{query}#49gplus") and page.evaluate("window.sameDocument"),
              f"{build} same-family selection replaces the hash in place", page.url)
        page.wait_for_selector('#calc option[value="emu42/14B"]', state="attached")
        page.select_option("#calc", "emu42/14B")
        running(page, "emu42", "14B")
        check(page.url.endswith(f"{query}#14b") and page.evaluate("history.length") == history_length
              and page.evaluate("window.sameDocument"),
              f"{build} cross-family selection replaces the history entry", page.url)
        topbar_controls.select(page, "#skin", "real14b-50th-xxxl.kml")
        page.wait_for_function("currentModel?.kml === 'real14b-50th-xxxl.kml'")
        check(page.url.endswith("#14b") and page.evaluate("history.length") == history_length,
              f"{build} anniversary skin shares the model hash", page.url)
        page.reload()
        running(page, "emu42", "14B")
        check(page.input_value("#skin") == "real14b-50th-xxxl.kml",
              f"{build} bookmark keeps the remembered skin", page.input_value("#skin"))
        page.go_back()
        check(page.url == "about:blank", f"{build} Back skips calculator selections", page.url)

        page.goto(f"{base}{query}&emu=emu42")
        running(page, "emu42", "14B")
        page.evaluate("location.hash = '#42s'")
        try:
            running(page, "emu42", "42S")
            page.evaluate("location.hash = '#71b'")
            running(page, "emu71", "71B")
        except TimeoutError:
            check(False, f"{build} live hash navigation", page.url)
        else:
            check(page.url.endswith(f"{query}#71b"), f"{build} live hash navigation", page.url)
        check(not errors, f"{build} no page errors during hash routing", errors)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("--build", choices=["threads", "coop"], default="threads")
    args = parser.parse_args()
    failures = []

    def check(ok, name, detail=""):
        print(f"{'PASS' if ok else 'FAIL'} {name} {detail}", flush=True)
        if not ok:
            failures.append(name)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        exercise(browser, args.base.rstrip("/") + "/", args.build, check)
        exercise_hashes(browser, args.base.rstrip("/") + "/", args.build, check)
        browser.close()
    return bool(failures)


if __name__ == "__main__":
    raise SystemExit(main())
