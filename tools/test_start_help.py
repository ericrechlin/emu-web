#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""The box that says why emu-web cannot start can be read in the light and the dark color scheme.

The page is opened from a file, as after unpacking the ZIP. Every visible text of the box, its links,
buttons and code samples needs a contrast of at least 4.5 to what is behind it (WCAG 2, level AA)."""
import argparse
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

WEB = Path(__file__).resolve().parent.parent / "web"

# Colors go through a canvas, so that every notation of a computed color is understood.
CONTRAST = """() => {
  const canvas = document.createElement("canvas"); canvas.width = canvas.height = 1;
  const g = canvas.getContext("2d", {willReadFrequently: true});
  const behind = e => {
    const all = []; for (; e; e = e.parentElement) all.unshift(getComputedStyle(e).backgroundColor);
    g.fillStyle = "#fff"; g.fillRect(0, 0, 1, 1); for (const c of all) { g.fillStyle = c; g.fillRect(0, 0, 1, 1); }
  };
  const light = () => { const [r, gr, b] = [...g.getImageData(0, 0, 1, 1).data].slice(0, 3).map(v => v / 255).map(v => v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
    return 0.2126 * r + 0.7152 * gr + 0.0722 * b; };
  const box = document.getElementById("coi-help");
  // a link in the box, as the page shows it when it is framed
  const p = document.createElement("p"); p.innerHTML = '<a href="#">a link</a>'; box.append(p);
  box.querySelectorAll("details").forEach(d => d.open = true);
  const walk = document.createTreeWalker(box, NodeFilter.SHOW_TEXT), out = [];
  while (walk.nextNode()) {
    const e = walk.currentNode.parentElement, text = walk.currentNode.data.trim();
    if (!text || !e.checkVisibility()) continue;
    behind(e); const back = light(); g.fillStyle = getComputedStyle(e).color; g.fillRect(0, 0, 1, 1); const front = light();
    out.push({tag: e.tagName, text: text.slice(0, 40), contrast: (Math.max(front, back) + 0.05) / (Math.min(front, back) + 0.05)});
  }
  return out;
}"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--browser", default="chromium")
    ap.add_argument("--shots", type=Path)
    args = ap.parse_args()
    failures = 0
    with sync_playwright() as p:
        browser = getattr(p, args.browser).launch()
        for scheme in ("light", "dark"):
            for theme in (None, "light", "dark"):
                page = browser.new_page(color_scheme=scheme, viewport={"width": 1280, "height": 900})
                page.goto((WEB / "index.html").as_uri())
                page.wait_for_selector("#coi-help h2", timeout=30000)
                if theme:
                    page.evaluate("t => document.documentElement.dataset.theme = t", theme)
                    page.wait_for_timeout(300)
                if args.shots:
                    args.shots.mkdir(parents=True, exist_ok=True)
                    page.screenshot(path=args.shots / f"{args.browser}-{scheme}-{theme}.png")
                found = page.evaluate(CONTRAST)
                low = min(found, key=lambda t: t["contrast"])
                tags = {t["tag"] for t in found}
                ok = low["contrast"] >= 4.5 and len(found) >= 12 and {"H2", "A", "BUTTON", "CODE", "PRE", "SUMMARY"} <= tags
                failures += not ok
                print(f"{'PASS' if ok else 'FAIL'} {args.browser}, system {scheme}, page's own setting {theme}: "
                      f"{len(found)} texts, lowest contrast {low['contrast']:.2f} ({low['tag']} {low['text']!r})", flush=True)
                page.close()
        browser.close()
    print(f"{failures} failure(s)")
    return bool(failures)


if __name__ == "__main__":
    sys.exit(main())
