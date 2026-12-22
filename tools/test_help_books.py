#!/usr/bin/env python3
"""The Help menu lists each model's applications books after its manuals: exactly these, in this order,
titled as their literature.hpcalc.org pages are; up to three in the menu itself, more in an
Applications submenu that opens without closing the menu."""

import argparse

from playwright.sync_api import sync_playwright

from browser_helpers import CHROME, open_page, running

BOOKS = {
    "14B": [(572, "Step-by-Step Solutions: Business Student Applications (14B)")],
    "17B": [(1140, "Step-by-Step Solutions: Business Finance and Accounting (17B/19B/27S)"), (1142, "Step-by-Step Solutions: Personal Investment and Tax Planning (17B/19B/27S)"), (1139, "Step-by-Step Solutions: Real Estate, Banking, and Leasing (17B/19B/27S)")],
    "19BII": [(1140, "Step-by-Step Solutions: Business Finance and Accounting (17B/19B/27S)"), (1142, "Step-by-Step Solutions: Personal Investment and Tax Planning (17B/19B/27S)"), (1139, "Step-by-Step Solutions: Real Estate, Banking, and Leasing (17B/19B/27S)"), (1143, "Step-by-Step Solutions: Technical Applications (27S/19B)")],
    "22S": [(1149, "Step-by-Step Solutions: Science Student Applications (22S)")],
    "27S": [(1140, "Step-by-Step Solutions: Business Finance and Accounting (17B/19B/27S)"), (1142, "Step-by-Step Solutions: Personal Investment and Tax Planning (17B/19B/27S)"), (1139, "Step-by-Step Solutions: Real Estate, Banking, and Leasing (17B/19B/27S)"), (1143, "Step-by-Step Solutions: Technical Applications (27S/19B)")],
    "28C": [(2114, "Step-by-Step Examples for Your HP-28C: Algebra and College Math"), (1137, "Step-by-Step Examples for Your HP-28C: Calculus"), (2115, "Step-by-Step Examples for Your HP-28C: Probability and Statistics"), (2116, "Step-by-Step Examples for Your HP-28C: Vectors and Matrices"), (1144, "Step-by-Step Solutions: Algebra and College Math (28C/28S)"), (1145, "Step-by-Step Solutions: Calculus (28C/28S)"), (1147, "Step-by-Step Solutions: Vectors and Matrices (28C/28S)")],
    "28S": [(1144, "Step-by-Step Solutions: Algebra and College Math (28C/28S)"), (1145, "Step-by-Step Solutions: Calculus (28C/28S)"), (1148, "Step-by-Step Solutions: Mathematical Applications (28S)"), (1146, "Step-by-Step Solutions: Probability & Statistics (28C/28S)"), (1147, "Step-by-Step Solutions: Vectors and Matrices (28C/28S)")],
    "32S": [(1138, "Step-by-Step Solutions: Engineering Applications (32S)")],
    "42S": [(924, "Step-by-Step Solutions: Electrical Engineering (42S)"), (927, "Step-by-Step Solutions: Mechanical Engineering (42S)")],
}

# [item, title] of the links after the manuals, and whether they are in the submenu
SHOWN = """(model) => {
  currentModel = { ...currentModel, modelId: model };
  buildManuals();
  const box = document.getElementById('help-manuals');
  const manuals = (MANUALS[model] || []).map(([, item]) => item);
  const links = [...box.querySelectorAll('a')].map((a) => ({
    item: Number(a.href.replace('https://literature.hpcalc.org/items/', '')), title: a.textContent,
    sub: !!a.closest('.docs-sub'), ok: a.target === '_blank' && a.rel === 'noopener' }));
  return { manuals: links.slice(0, manuals.length).map((l) => l.item).join() === manuals.join(),
           books: links.slice(manuals.length) };
}"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    args = parser.parse_args()
    failures = 0

    def check(good, what):
        nonlocal failures
        failures += not good
        print(f"{'PASS' if good else 'FAIL'} {what}", flush=True)

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME)
        page = open_page(browser.new_context(), f"{args.base}?emu=emu28&sessions=off")
        assert page.evaluate("(skin) => selectKml(skin, { fresh: true })", "real28c-adaptive.kml")
        running(page)

        # the real menu: the submenu opens, the menu stays, and the books show
        page.click("#b-help")
        button = page.locator("#help-manuals button")
        hidden = not page.locator("#help-manuals .docs-sub").is_visible()
        button.click()
        check(hidden and page.locator("#help-menu").is_visible()
              and page.locator("#help-manuals .docs-sub a").first.is_visible(), "28C: Applications opens in the menu")
        page.keyboard.press("Escape")

        models = page.evaluate("Object.keys(MANUALS)")
        check(set(BOOKS) <= set(models), "every model with books is a model of the menu")
        for model in models:
            got = page.evaluate(SHOWN, model)
            want = BOOKS.get(model, [])
            check(got["manuals"] and [(b["item"], b["title"]) for b in got["books"]] == want
                  and all(b["ok"] and b["sub"] == (len(want) > 3) for b in got["books"]), f"{model}: {len(want)} books")
        check(not page.errors, f"no page errors {page.errors}")
        browser.close()
    print(f"{failures} failure(s)")
    raise SystemExit(1 if failures else 0)


if __name__ == "__main__":
    main()
