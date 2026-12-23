#!/usr/bin/env python3
"""Every Lite page sets a tab icon drawn from its own face at load.

  python3 lite/test_favicon.py DIR|ZIP [--sheet icons.png] [--model 42s ...]

The sheet shows each icon at 16 and 32 px, as the tab and the bookmark bar do.
"""
import argparse
import base64
import io
import sys
import time
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from lite_pages import lite_pages                                       # noqa: E402


def icon_of(browser, path):
    page = browser.new_context(offline=True).new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(path.resolve().as_uri())
    href = ""
    for _ in range(240):
        href = page.evaluate("() => document.querySelector('link[rel=icon]').href")
        if href.startswith("data:image/png"):
            break
        time.sleep(.25)
    page.context.close()
    return href, errors


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("pages", type=Path)
    parser.add_argument("--sheet", type=Path)
    parser.add_argument("--model", action="append")
    args = parser.parse_args()
    with lite_pages(args.pages) as folder:
        return check(folder, args)


def check(folder, args):
    paths = sorted(p for p in folder.glob("*.html") if p.stem != "index")
    if args.model:
        paths = [p for p in paths if p.stem in args.model]
    if not paths:
        raise SystemExit("no pages to check")
    failures, icons = 0, []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for path in paths:
            href, errors = icon_of(browser, path)
            ok = href.startswith("data:image/png")
            image = Image.open(io.BytesIO(base64.b64decode(href.split(",", 1)[1]))).convert("RGBA") if ok else None
            # The face must show: many opaque pixels and more than a flat colour.
            drawn = ok and sum(a > 200 for a in image.getchannel("A").getdata()) > 400 \
                and len(set(image.convert("RGB").getdata())) > 8
            print("PASS" if drawn and not errors else "FAIL", path.stem,
                  f"icon of {len(href):,} characters, set at load", errors or "")
            failures += not (drawn and not errors)
            if image:
                icons.append((path.stem, image))
        browser.close()
    if args.sheet and icons:
        cell, columns = 80, 6
        rows = -(-len(icons) // columns)
        sheet = Image.new("RGB", (columns * 2 * cell, rows * cell + 0), (236, 232, 222))
        from PIL import ImageDraw
        draw = ImageDraw.Draw(sheet)
        for n, (name, image) in enumerate(icons):
            x, y = (n % columns) * 2 * cell, (n // columns) * cell
            for size, dx in ((32, 6), (16, 46)):
                small = image.resize((size, size), Image.LANCZOS)
                sheet.paste(small, (x + dx, y + 8), small)
            draw.text((x + 6, y + 50), name, fill=(0, 0, 0))
        sheet.save(args.sheet)
    print(f"{failures} failure(s)")
    return 1 if failures else 0


sys.exit(main())
