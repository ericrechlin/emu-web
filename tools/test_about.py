#!/usr/bin/env python3
"""Check the About tab on a dev server or in an extracted release package."""
import argparse
import re
from pathlib import Path

from artifact_notices import hosted_files
from playwright.sync_api import expect, sync_playwright

import topbar_controls

from browser_helpers import CHROME, open_page

PORT_CREDITS = (
    "WebAssembly ports by Eric Rechlin, of Christoph Gießelink's Emu28, Emu42, Emu48 "
    "and Emu71 HP calculator emulators (Sébastien Carlier / Christoph Gießelink), "
    "with the portability layer after Régis Cosnier's Android ports. The Windows “+” cores "
    "run in WebAssembly."
)

# The versions in the table of docs/UPSTREAM.md, beside the pinned commits.
UPSTREAM = Path(__file__).resolve().parents[1] / "docs/UPSTREAM.md"
CORES = " · ".join(" ".join(row) for row in re.findall(r"^\| (Emu\d\d\+) \| (\S+) \|", UPSTREAM.read_text(encoding="utf-8"), re.M))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("--package", action="store_true", help="a release: its version is that of its BUILD-INFO.txt")
    parser.add_argument("--evidence", type=Path)
    args = parser.parse_args()
    base = args.base.rstrip("/") + "/"
    product = "emu-web development version"  # the unstamped placeholder of web/index.html
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME)
        context = browser.new_context(viewport={"width": 1400, "height": 1000})
        if args.package:
            stamp = context.request.get(base + "BUILD-INFO.txt")
            assert stamp.ok, stamp.status
            product = stamp.text().splitlines()[0]
            assert re.fullmatch(r"emu-web \d+\.\d+(\.\d+)?", product), product
        page = open_page(context, base + "#28s")
        topbar_controls.open_panel(page, "about")
        about = page.locator("#tab-about")
        expect(about).to_be_visible()
        if args.evidence:
            page.screenshot(path=args.evidence)
        paragraphs = about.locator("p")
        expect(paragraphs.first).to_have_text(product)
        expect(paragraphs).to_have_count(7)
        expect(paragraphs.nth(1)).to_have_text(CORES)
        model = "HP-28S RPL Programmable Graphing Calculator"
        expect(about.locator("#about-model")).to_have_text(model)
        expect(paragraphs.nth(3)).to_have_text(PORT_CREDITS)
        expect(about.locator("#about-build")).to_contain_text("emu42 threaded build")
        assert not page.errors, page.errors
        about.get_by_role("link", name="Licenses and credits").click()
        expect(page.get_by_role("heading", name="Licenses and credits")).to_be_visible()
        for name, expected in hosted_files().items():
            response = context.request.get(base + "LICENSES/" + name)
            assert response.ok and response.body() == expected, name
        print(f"PASS About opens the local license index and all original texts for {product!r}")


if __name__ == "__main__":
    main()
