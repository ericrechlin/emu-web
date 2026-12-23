#!/usr/bin/env python3
"""Open every license text of the finished Lite pages, offline, and read every calculator file they carry."""
import argparse
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from artifact_notices import lite_entries


def expected_entries(page):
    family, names = page.evaluate("""() => {
      const data = JSON.parse(document.querySelector('#payload').textContent);
      return [data.family, Object.keys(data.files).filter(name => !/^(notices|scripts)\\//.test(name))];
    }""")
    roms = {name.rsplit("/", 1)[-1] for name in names
            if name.startswith("bundled-roms/") and not name.endswith("/index.json")}
    return lite_entries(family, [name.rsplit("/", 1)[-1] for name in names], roms)


def check_page(browser, path):
    context = browser.new_context(offline=True)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(path.as_uri())
    page.wait_for_function("() => globalThis.__emuwebReady", timeout=60000)
    wrong = page.evaluate("""async () => {
      const folder = `calculators/${emuWebLite.family}/`;
      const index = JSON.parse(new TextDecoder().decode(await emuWebLite.readAsset(folder + "assets.json")));
      const wrong = [];
      for (const [name, info] of Object.entries(index)) {
        const data = await emuWebLite.readAsset(folder + (info.path || name));
        const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", data));
        if (data.length !== info.bytes || [...digest].map(b => b.toString(16).padStart(2, "0")).join("") !== info.sha256)
          wrong.push(name);
      }
      return wrong;
    }""")
    assert not wrong, f"{path.name}: unpacks to other files than it was made from: {wrong}"
    page.locator("#about-link").click()
    about = page.locator("#about")
    expected = expected_entries(page)
    sections = about.locator("details")
    expect(sections).to_have_count(len(expected))
    assert about.locator("pre").count() == 0, "license text unpacked before it was opened"
    for index, (name, (title, original)) in enumerate(expected.items()):
        section = sections.nth(index)
        expect(section.locator("summary")).to_have_text(title)
        section.locator("summary").click()
        expect(section.locator("pre")).to_be_visible()
        assert section.locator("pre").evaluate("pre => pre.textContent") == original.decode(), name
        # Closing and opening again must not add a second copy.
        section.locator("summary").click()
        section.locator("summary").click()
        assert section.locator("pre").count() == 1
        section.locator("summary").click()
    assert about.locator("details a, a[download]").count() == 0, "About offers a file to save"
    assert not errors, errors
    context.close()
    return len(expected)


def check_without_unpacking(browser, path):
    context = browser.new_context(offline=True)
    context.add_init_script("delete globalThis.DecompressionStream")
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(path.as_uri())
    expect(page.locator("#face-failed")).to_contain_text("can’t unpack this calculator")
    expect(page.locator("#face-failed")).to_be_visible()
    page.locator("#about-link").click()
    section = page.locator("#about details").first
    section.locator("summary").click()
    expect(section).to_contain_text(re.compile("can’t unpack the license texts"))
    assert not errors, errors
    context.close()


def run(folder, engines):
    pages = sorted(path for path in folder.glob("*.html") if path.name != "index.html")
    assert pages, f"no Lite pages in {folder}"
    with sync_playwright() as playwright:
        for engine in engines:
            browser = getattr(playwright, engine).launch()
            count = sum(check_page(browser, path) for path in pages)
            check_without_unpacking(browser, pages[0])
            browser.close()
            print(f"PASS {engine}: {count} license texts opened in {len(pages)} pages", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("--browser", action="append", choices=("chromium", "firefox"))
    args = parser.parse_args()
    engines = args.browser or ("chromium", "firefox")
    if args.package.is_dir():
        run(args.package.resolve(), engines)
    else:
        with TemporaryDirectory(prefix="emu-lite-notices-") as scratch, ZipFile(args.package) as bundle:
            for member in bundle.namelist():
                if re.fullmatch(r"[\w-]+\.html", member):
                    (Path(scratch) / member).write_bytes(bundle.read(member))
            run(Path(scratch), engines)


if __name__ == "__main__":
    main()
