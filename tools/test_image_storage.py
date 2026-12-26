#!/usr/bin/env python3
"""Exercise competing image writes through the page and real IndexedDB.
The small files here are markers, never attached to a drive. GPL-2.0-or-later.
"""
import argparse
from playwright.sync_api import sync_playwright

from browser_helpers import open_page
from test_two_tabs_card import TOLD


WRITE = """async ([files, clock]) => {
    const fs = Mod.FS;
    for (const [file, value] of Object.entries(files)) {
        const path = '/persist/' + file;
        fs.mkdirTree(path.slice(0, path.lastIndexOf('/')));
        if (value == null) fs.unlink(path);
        else {
            fs.writeFile(path, new Uint8Array([value]));
            fs.utime(path, clock, clock);
        }
    }
    return syncPersist();
}"""
READ = """async () => {
    await persistQueue;
    const db = await new Promise((yes, no) => {
        const open = indexedDB.open('/persist');
        open.onsuccess = () => yes(open.result);
        open.onerror = () => no(open.error);
    });
    try {
        return await new Promise((yes, no) => {
            const files = {}, ask = db.transaction('FILE_DATA').objectStore('FILE_DATA').openCursor();
            ask.onerror = () => no(ask.error);
            ask.onsuccess = () => {
                const at = ask.result;
                if (!at) return yes(files);
                if (at.key.startsWith('/persist/hpil/') || at.key.startsWith('/persist/sd/'))
                    files[at.key.slice(9)] = at.value.contents[0];
                at.continue();
            };
        });
    } finally { db.close(); }
}"""


def write(page, files, clock):
    assert page.evaluate(WRITE, [files, clock]), "the save failed"


def rewrite(browser, base, disk, journal, sd):
    with browser.new_context() as ctx:
        ctx.add_init_script(TOLD)
        url = f"{base.rstrip('/')}/?sessions=off#71b"
        page = open_page(ctx, url)
        old = {sd: 1, disk: 2, journal: 3}
        write(page, old, 100)
        write(page, old, 200)  # new local time, no new bytes in the browser
        assert page.evaluate(READ) == old
        current = {sd: 4, disk: 5, journal: 6}
        write(page, current, 300)
        assert page.evaluate(READ) == current
        for i in range(12):
            if i == 6:
                page.reload()
                page.wait_for_function("globalThis.__emuwebReady && storageReady")
                assert page.evaluate(READ) == current
            part = (sd, disk, journal)[i % 3]
            write(page, current, 400 + 2 * i)
            current[part] += 10
            write(page, {part: current[part]}, 401 + 2 * i)
            assert len(ctx.pages) == 1 and page.evaluate(READ) == current
        assert not page.errors, page.errors
        assert not page.evaluate("told.some(text => text.includes('Another tab changed'))")
        # Close before the next queued sync can run, then check a fresh mount.
        current = {sd: 51, disk: 52, journal: 53}
        page.evaluate("() => { persistQueue = new Promise(() => {}); }")
        assert page.evaluate(WRITE.replace("return syncPersist();", "return true;"), [current, 500])
        with page.expect_event("close"):
            page.close(run_before_unload=True)
        page = open_page(ctx, url)
        got = page.evaluate(READ)
        assert got == current, got
        assert page.evaluate("sdLibrary()") == ["test.img"]
        assert page.evaluate("hpilLibrary()") == ["work.dat"]
        print("PASS editing after unchanged sync", got, flush=True)


def check(browser, base, name, old, first, second, expected, later=None, final=None):
    with browser.new_context() as ctx:
        ctx.add_init_script(TOLD)
        # The inactive images are accessible to every family of this site.
        url = f"{base.rstrip('/')}/?sessions=off#42s"
        a = open_page(ctx, url)
        write(a, old, 100)
        b = open_page(ctx, url)
        write(a, first, 200)
        write(b, second, 200)
        got = a.evaluate(READ)
        assert got == expected, (got, expected)
        if later:
            write(b, later, 300)
            got = a.evaluate(READ)
            assert got == final, (got, final)
        assert not a.errors + b.errors, a.errors + b.errors
        print("PASS", name, got, flush=True)


def close_images(browser, base, name, old, first, second, expected):
    # Do not mount the one-byte images. Close before the queued writes run.
    with browser.new_context() as ctx:
        url = f"{base.rstrip('/')}/?sessions=off#71b"
        a = open_page(ctx, url)
        write(a, old, 100)
        b = open_page(ctx, url)
        write(a, first, 200)
        b.evaluate("() => { persistQueue = new Promise(() => {}); }")
        edit = WRITE.replace("return syncPersist();", "return true;")
        if name == "reverted":
            assert b.evaluate(edit, [{key: 8 for key in second}, 250])
        assert b.evaluate(edit, [second, 300])
        with b.expect_event("close"):
            b.close(run_before_unload=True)
        # Opening a different family must settle even the journal before
        # a later HP-71B has a chance to see the disk.
        fresh = open_page(ctx, f"{base.rstrip('/')}/?sessions=off#42s")
        got = fresh.evaluate(READ)
        assert got == expected, (got, expected)
        assert not a.errors + b.errors + fresh.errors
        print("PASS close", name, got, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("--browser", choices=("chromium", "firefox"), default="chromium")
    args = parser.parse_args()
    d, copy = "hpil/work.dat", "hpil/work-1.dat"
    j, jc = d + ".journal", copy + ".journal"
    sd, card = "sd/test.img", "sd/test-1.img"
    stem = "hpil/" + "A" * 42
    one, two = stem + "X.dat", stem + "Y.dat"
    short, other = stem + "-1.dat", stem + "-2.dat"
    cases = [
        ("image and journal", {d: 1, j: 2}, {d: 3, j: 4}, {d: 5, j: 6},
         {d: 3, j: 4, copy: 5, jc: 6}, {d: 7, j: None}, {d: 3, j: 4, copy: 7}),
        ("remote journal changed", {d: 1, j: 2}, {j: 4}, {d: 5, j: None},
         {d: 1, j: 4, copy: 5}),
        ("only local journal changed", {d: 1}, {d: 3}, {j: 6},
         {d: 3, copy: 1, jc: 6}),
        ("image removed here", {d: 1, j: 2}, {d: 3, j: 4}, {d: None, j: None}, {d: 3, j: 4}),
        ("neither overwrites a foreign journal", {d: 1}, {d: 3, jc: 9}, {d: 5},
         {d: 3, jc: 9, "hpil/work-2.dat": 5}),
        ("old journal retained", {}, {j + ".old": 3}, {j + ".old": 5},
         {j + ".old": 3, j + ".old1": 5}),
        ("identical writes", {d: 1}, {d: 3}, {d: 3}, {d: 3}),
        ("two shortened names", {one: 1, two: 2}, {one: 3, two: 4}, {one: 5, two: 6},
         {one: 3, two: 4, short: 5, other: 6}, {one: 7, two: 8}, {one: 3, two: 4, short: 7, other: 8}),
        ("SD image and later writes", {sd: 1}, {sd: 3}, {sd: 5},
         {sd: 3, card: 5}, {sd: 7}, {sd: 3, card: 7}),
        ("SD collision with a new image", {}, {sd: 3, card: 9}, {sd: 5},
         {sd: 3, card: 9, "sd/test-2.img": 5}),
        ("independent images", {d: 1, sd: 1}, {d: 3}, {sd: 5}, {d: 3, sd: 5}),
    ]
    failures = 0
    with sync_playwright() as pw, getattr(pw, args.browser).launch() as browser:
        try:
            rewrite(browser, args.base, d, j, sd)
        except Exception as exc:
            print("FAIL editing after unchanged sync", repr(exc), flush=True)
            failures += 1
        old = {d: 1, j: 2, sd: 1}
        first = {d: 3, j: 4, sd: 3}
        closing = [
            ("unchanged", old, first, {}, first),
            ("reverted", old, first, old, first),
            ("same change", old, first, first, first),
            ("both changed", old, first, {d: 5, j: 6, sd: 5}, {**first, copy: 5, jc: 6, card: 5}),
            ("only the journal", old, first, {j: 6}, {**first, copy: 1, jc: 6}),
            ("journal removed", old, {j: 4}, {d: 5, j: None}, {**old, j: 4, copy: 5}),
            ("one writer", old, {}, {sd: 5, j: None}, {d: 1, sd: 5}),
        ]
        for case in closing:
            try:
                close_images(browser, args.base, *case)
            except Exception as exc:
                print("FAIL close", case[0], repr(exc), flush=True)
                failures += 1
        for case in cases:
            try:
                check(browser, args.base, *case)
            except Exception as exc:
                print("FAIL", case[0], repr(exc), flush=True)
                failures += 1
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
