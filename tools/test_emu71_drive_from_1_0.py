#!/usr/bin/env python3
"""What version 1.0 leaves when the HP-71B wrote to a drive image, opened in this version.
GPL-2.0-or-later.

    python3 tools/test_emu71_drive_from_1_0.py --old OLD --new NEW [--build coop] [--browser firefox]
    python3 tools/test_emu71_drive_from_1_0.py --lite --old OLD --new NEW [--browser firefox]

OLD is the unpacked package of version 1.0 (or the folder with its Lite pages),
NEW the one under test. Version 1.0 had too little stack for such a write. In
one browser profile it gets an HP-42S, an HP 48GX, an HP-71B with a program and
a drive image with 40 files, all saved. Then the HP-71B copies its program to
the image until the page stops or six copies are made, and the page saves on
purpose. What the browser has stored is read without any calculator running and
compared byte for byte with what was there before; then NEW opens it.
"""
import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from browser_helpers import lcd_hash
from test_emu71_main_ram import prompt
from test_emu71_drive_write import cat, command, names, plug_hpil, ready

IMAGE, SECTORS, FILES = "/persist/hpil/OLD.dat", 2560, 40
OTHERS = ("42s", "48gx")
STORED = """async () => {
  const text = bytes => { let s = ''; for (let i = 0; i < bytes.length; i += 8192) s += String.fromCharCode(...bytes.subarray(i, i + 8192)); return btoa(s); };
  const found = {};
  for (const {name} of await indexedDB.databases()) {
    const db = await new Promise((yes, no) => { const r = indexedDB.open(name); r.onsuccess = () => yes(r.result); r.onerror = no; });
    for (const store of db.objectStoreNames) {
      const s = db.transaction(store).objectStore(store);
      const get = what => new Promise((yes, no) => { const r = s[what](); r.onsuccess = () => yes(r.result); r.onerror = no; });
      const [keys, values] = [await get('getAllKeys'), await get('getAll')];
      keys.forEach((key, i) => { if (values[i]?.contents) found[`${name} ${key}`] = text(new Uint8Array(values[i].contents)); });
    }
    db.close();
  }
  return [found, {...localStorage}];
}"""


def nibbles(text):
    return "".join(f"{b & 15:X}{b >> 4:X}" for b in text.encode())


MARKS = [nibbles(f"MARK{n:02d}KEEPTHISLINE") for n in range(20)]


VERSION = """async () => { const sum = async data => [...new Uint8Array(await crypto.subtle.digest('SHA-256', data))].slice(0, 6).map(b => b.toString(16).padStart(2, '0')).join('');
  const found = { script: [...document.scripts].map(s => s.src.split('/').pop()).filter(Boolean).join(' '), worker: Boolean(navigator.serviceWorker?.controller) };
  for (let i = 0; i < localStorage.length; i++) { const key = localStorage.key(i), value = localStorage.getItem(key);
    if (/71/.test(key)) found[key] = value.length < 200 ? value : `${value.slice(0, 13)} ${value.length} ${globalThis.crypto?.subtle ? await sum(new TextEncoder().encode(value)) : ''}`; }
  if (location.protocol === 'http:') found.wasm = await sum(await (await fetch(vurl('build/emu71/emu71.wasm'))).arrayBuffer());
  return JSON.stringify(found); }"""


def lif_image():
    """A LIF disk with FILES text files, each with contents of its own."""
    image = bytearray(b"\xff" * min(SECTORS, 2560) * 256)
    directory = 16
    image[:256] = bytes(256)
    image[:36] = struct.pack(">H6sIHHIHHIII", 0x8000, b"OLDDSK", 2, 0x1000, 0, directory, 1, 0, 1, 1, SECTORS)
    at = 2 + directory
    for n in range(FILES):
        size = 4 + n % 9
        entry = 512 + 32 * n
        image[entry:entry + 32] = struct.pack(">10sHII6sHI", f"OLD{n:02d}".ljust(10).encode(), 1, at, size, bytes(6), 0x8001, 0)
        records, line = b"", 0
        while len(records) + 50 < size * 256:
            text = f"OLD FILE {n:02d} LINE {line:03d} ".ljust(40, "*").encode()
            records, line = records + struct.pack(">H", len(text)) + text, line + 1
        image[at * 256:at * 256 + len(records) + 2] = records + b"\xff\xff"
        at += size
    # An image is as long as what was written to it: on a large one a command writes past its end.
    return bytes(image[:at * 256] if SECTORS > 2560 else image)


def contents(image):
    """Name to the bytes of each file of a LIF image."""
    found, start, count = {}, struct.unpack(">I", image[8:12])[0], struct.unpack(">I", image[16:20])[0]
    for at in range(start * 256, min((start + count) * 256, len(image)), 32):
        name, kind, first, size = struct.unpack(">10sHII", image[at:at + 20])
        if kind == 0xFFFF:
            break
        if kind:
            found[name.decode("latin1").strip()] = image[first * 256:(first + size) * 256]
    return found


class Site:
    """One address that serves one version and then the other."""
    def __init__(self, args, place):
        self.args, self.place, self.run = args, place, None

    def use(self, which):
        self.stop()
        folder = getattr(self.args, which).resolve()
        if self.args.lite:
            shutil.copytree(folder, self.place / "site", dirs_exist_ok=True)
            return
        self.run = subprocess.Popen([sys.executable, "serve.py", str(self.args.port), "--no-browser"], cwd=folder,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(1.5)
        assert self.run.poll() is None, f"{folder} is not served"

    def stop(self):
        if self.run:
            self.run.terminate()
            self.run.wait()
            self.run = None


class Look:
    """A page of one model in the profile."""
    def __init__(self, playwright, args, profile, site):
        options = {"headless": True, "viewport": {"width": 1200, "height": 900}}
        self.args, self.site, self.told = args, site, []
        self.context = getattr(playwright, args.browser).launch_persistent_context(profile, **options)
        self.page = self.context.pages[0] if self.context.pages else self.context.new_page()
        self.page.on("pageerror", lambda error: say(f"page error: {str(error)[:140]}"))
        self.page.on("console", lambda line: line.type in ("error", "warning") and "willReadFrequently" not in line.text and say(f"console: {line.text[:400]}"))

    def model(self, name):
        if self.args.lite:
            self.page.goto((Path(self.site) / f"{name}.html").as_uri())
        else:
            self.page.goto("about:blank")
            self.page.goto(f"http://127.0.0.1:{self.args.port}/?build={self.args.build}#{name}")
        if name == "71b":
            version = self.page.evaluate(VERSION)
            say("version:", version)
            if not self.args.lite:      # the same address served the other version before
                folder = self.args.new if self.args.stage == "open" else self.args.old
                expected = re.search(r'(?<=src=")(?:[a-f0-9]{16}-app\.js|app\.js\?v=\w+)', (folder / "index.html").read_text())[0]
                assert expected in version, f"THE WRONG VERSION RUNS, not {expected}"
            try:
                ready(self.page, self.args, first=self.listen)
            except Exception:
                self.where()
                raise
        else:
            self.page.wait_for_function("() => { try { return Boolean(currentModel && C.docAvail()); } catch (e) { return false; } }", timeout=90000)
            self.page.wait_for_timeout(2500)
        return self.page

    def listen(self, page):
        """What the page says about the drives at the start."""
        for _ in range(6):
            page.wait_for_timeout(500)
            if page.evaluate("() => $('confirmdlg').open"):
                self.told.append(page.locator("#confirm-text").text_content())
                say("the page says:", self.told[-1])
                page.locator("#confirm-ok").click()

    def where(self):
        """The page did not get ready: what does it stand in?"""
        if self.args.browser != "chromium":
            return
        session, frames = self.context.new_cdp_session(self.page), []
        session.on("Debugger.paused", lambda event: frames.append(event["callFrames"]))
        session.send("Debugger.enable")
        session.send("Debugger.pause")
        end = time.monotonic() + 5
        while not frames and time.monotonic() < end:
            session.send("Browser.getVersion")
        say("the page stands in:", " < ".join(frame["functionName"] or "?" for frame in frames[0][:20]) if frames else "nothing")
        if frames:
            session.send("Debugger.resume")
            say("text:", repr(self.page.evaluate("() => [globalThis.__emuwebReady, typeof EMU === 'undefined' ? null : EMU, document.getElementById('status')?.textContent, document.body.innerText.slice(0, 300)]")))

    def stored(self):
        self.page.goto((Path(self.site) / "index.html").as_uri() if self.args.lite else f"http://127.0.0.1:{self.args.port}/BUILD-INFO.txt")
        found, settings = self.page.evaluate(STORED)
        return {"files": found, "settings": settings}


def say(*text):
    print(*text, flush=True)


def looks(page):
    found = []
    for _ in range(25):
        found.append(lcd_hash(page))
        page.wait_for_timeout(80)
    return sorted({shown for shown in found if found.count(shown) > 2})


def memory(page):
    dump = page.evaluate("() => { let s = ''; for (let a = 0x2f400; a < 0x38000; a += 1024) s += Mod.UTF8ToString(Mod._emuMemRead(a, 1024)); return s; }")
    return sum(mark in dump for mark in MARKS), page.evaluate("() => lifSnapshot()")


def drive(page):
    try:
        return page.evaluate("() => driveStatus(0)")
    except Exception as error:
        return {"garbled": str(error).splitlines()[0][:120]}


def save(page):
    return page.evaluate("""async () => { const did = [];
      for (const [name, what] of [['calculator', () => saveBeforeSwitch()], ['image', () => persistDrives()], ['settings', () => saveCoreSettings()]])
        try { did.push(`${name} ${await what() === false ? 'NOT SAVED' : 'saved'}`); } catch (error) { did.push(`${name} FAILED ${String(error).slice(0, 80)}`); }
      return did; }""")


def stage_prepare(look, place):
    shown = {}
    for name in OTHERS:
        page = look.model(name)
        page.locator("#screen").focus()
        for key in ("Escape", "4", "2", "Enter", "1", "7"):
            page.keyboard.press(key, delay=160)
            page.wait_for_timeout(500)
        page.evaluate("async () => saveBeforeSwitch()")
        page = look.model(name)
        shown[name] = looks(page)
    page = look.model("71b")
    plug_hpil(page, look.args)
    for n in range(20):
        command(page, f"{10 + n * 10} REM 'MARK{n:02d}KEEPTHISLINE'")
    command(page, "NAME KEEP")
    command(page, "EDIT KEEP")
    page.evaluate("""([path, bytes]) => { Mod.FS.mkdirTree('/persist/hpil');
        Mod.FS.writeFile(path, Uint8Array.from(atob(bytes), c => c.charCodeAt(0))); attachDrive(0, path, false); }""",
                  [IMAGE, base64.b64encode(lif_image()).decode()])
    first = cat(page, 1)
    assert "OLD00" in first, f"no command reaches the drive: {first!r}"
    prompt(page)
    say("before: drive", json.dumps(drive(page)), "memory", memory(page), save(page))
    if look.args.lite:
        page.wait_for_timeout(15000)    # Chromium writes the settings of a page opened from a file only after a while
    (place / "shown.json").write_text(json.dumps(shown))


def stage_write(look, place):
    page = look.model("71b")
    say("opened again: drive", json.dumps(drive(page)), "memory", memory(page))
    # Typed after the last save: it may be lost with the page, what was saved before may not.
    say("typed after saving:", command(page, "TYPED=4711"))
    if look.args.how == "create":
        ended, shown = command(page, 'CREATE DATA "BIG:HDRIVE1",300', 60000)
        say("CREATE DATA", "ended" if ended else "NOT ENDED", repr(shown.strip()), "drive", json.dumps(drive(page))[:230])
        say("   the page saves:", save(page))
    for n in range(6):
        say(f"COPY number {n + 1}")
        ended, shown = command(page, f'COPY "KEEP" TO "NEW{n}:HDRIVE1"', 30000)
        say("   ended" if ended else "   NOT ENDED", repr(shown.strip()), "drive", json.dumps(drive(page))[:230])
        say("   the page saves:", save(page))
    say("memory", memory(page))
    say("status line:", page.evaluate("() => document.getElementById('status')?.textContent"))


def stage_again(look, place):
    """The old version once more, as a user does it after a stop."""
    page = look.model("71b")
    say("memory", memory(page), "TYPED", repr(command(page, "TYPED")[1].strip()), "drive", json.dumps(drive(page))[:260])
    say("status line:", page.evaluate("() => document.getElementById('status')?.textContent"))
    say("other calculators show", {name: looks(look.model(name)) for name in OTHERS}, "before", json.loads((place / "shown.json").read_text()))


def stage_open(look, place):
    page = look.model("71b")
    result = {"told": look.told, "drive": drive(page), "memory": memory(page), "cat": [True, cat(page, 1)],
              "status": page.evaluate("() => document.getElementById('status')?.textContent"),
              "copy": command(page, 'COPY "KEEP" TO "AFTER:HDRIVE1"', 60000)}
    result["again"], result["saved"] = drive(page), save(page)
    result["shown"] = {name: looks(look.model(name)) for name in OTHERS}
    (place / "opened.json").write_text(json.dumps(result))


def stage_stored(look, place):
    (place / "stored.json").write_text(json.dumps(look.stored()))


def stage(name, args, place, site, limit=400):
    """In a process of its own: a stopped page is ended with its browser."""
    child = subprocess.Popen([sys.executable, __file__, *sys.argv[1:], "--stage", name, "--place", str(place)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        text, ended = child.communicate(timeout=limit)[0], True
    except subprocess.TimeoutExpired:
        ended = False
        child.kill()
        for process in Path("/proc").glob("[0-9]*/cmdline"):
            try:
                if str(place / "profile").encode() in process.read_bytes() and int(process.parent.name) != os.getpid():
                    os.kill(int(process.parent.name), signal.SIGKILL)
            except OSError:
                pass
        text = child.communicate()[0]
        time.sleep(2)
    say(f"-- {name}: " + ("ended" if ended and child.returncode == 0 else "THE PAGE STOPPED, browser ended" if not ended else f"exit {child.returncode}"))
    say("\n".join("   " + line[:330] for line in text.strip().split("\n")[-34:]))
    return ended and child.returncode == 0


def stored(args, place, site):
    assert stage("stored", args, place, site)
    data = json.loads((place / "stored.json").read_text())
    return {key: base64.b64decode(value) for key, value in data["files"].items()}, data["settings"]


def differences(a, b):
    """The places at which two files differ, those less than 16 bytes apart as one."""
    places = []
    for at in (i for i in range(max(len(a), len(b))) if a[i:i + 1] != b[i:i + 1]):
        if places and at - places[-1][1] < 16:
            places[-1][1] = at
        else:
            places.append([at, at])
    return [f"{first}-{last}" for first, last in places]


def compare(before, after, evidence):
    """What the browser holds now against what it held before 1.0 wrote."""
    for key in sorted(before.keys() | after.keys()):
        a, b = before.get(key), after.get(key)
        if a != b:
            say(f"   {key}: " + ("new, %d bytes" % len(b) if a is None else "GONE" if b is None else f"changed, {len(a)} -> {len(b)} bytes"))
        if a and b and a != b and "71B" in key.upper():
            places = differences(a, b)
            say(f"      {len(places)} places: {' '.join(places)[:1500]}")
    others = [key for key in before if any(name.upper() in key.upper() for name in OTHERS)]
    say(f"   other calculators: {sum(before[key] == after.get(key) for key in others)} of {len(others)} files the same bytes: {others}")
    image = next((value for key, value in after.items() if key.endswith(IMAGE)), None)
    if image is None:
        say("   THE IMAGE IS GONE")
        return 0
    was, now = contents(lif_image()), contents(image) if len(image) > 512 else {}
    whole = sum(now.get(name) == data for name, data in was.items())
    changed = sum(x != y for x, y in zip(lif_image(), image))
    say(f"   image: {len(image)} bytes, {changed} bytes changed; {whole} of {len(was)} old files whole; names {[n for n in now if n not in was]} new")
    if evidence:
        folder = evidence / f"stored-{len(list(evidence.glob('stored-*')))}"
        folder.mkdir()
        for n, (key, data) in enumerate(sorted(after.items())):
            if "71B" in key.upper() or "/hpil/" in key:
                (folder / f"{n}-{key.rsplit('/', 1)[-1]}").write_bytes(data)
    return whole


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--old", type=Path, required=True)
    parser.add_argument("--new", type=Path, required=True)
    parser.add_argument("--lite", action="store_true")
    parser.add_argument("--build", default="threads", choices=("threads", "coop"))
    parser.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    parser.add_argument("--port", type=int, default=8520)
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--how", default="copy", choices=("copy", "create"), help="what the old version writes first")
    parser.add_argument("--stage", help=argparse.SUPPRESS)
    parser.add_argument("--place", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.how == "create":
        global SECTORS
        SECTORS = 64000
    if args.stage:
        with sync_playwright() as playwright:
            look = Look(playwright, args, str(args.place / "profile"), args.place / "site")
            {"prepare": stage_prepare, "write": stage_write, "again": stage_again, "open": stage_open, "stored": stage_stored}[args.stage](look, args.place)
            look.context.close()
        return 0
    if args.evidence:
        args.evidence.mkdir(parents=True, exist_ok=True)
    failed = 0
    with tempfile.TemporaryDirectory() as folder:
        place = Path(folder)
        site = Site(args, place)
        try:
            site.use("old")
            assert stage("prepare", args, place, site)
            before, had = stored(args, place, site)
            say(f"   stored before: {len(before)} files")
            assert compare(before, before, args.evidence) == FILES
            stage("write", args, place, site)
            after, settings = stored(args, place, site)
            say("== what 1.0 left in the browser")
            left = compare(before, after, args.evidence)
            for key in sorted(had.keys() | settings.keys()):
                if had.get(key) != settings.get(key):
                    say(f"   setting {key}: {str(had.get(key))[:200]!r} -> {str(settings.get(key))[:200]!r}")
            journal = [key for key in after if key.endswith(".journal")]
            say(f"   journal: {[(key, len(after[key])) for key in journal]}")
            say("== the old version opened once more, on a copy")
            shutil.copytree(place / "profile", place / "kept", ignore_dangling_symlinks=True, symlinks=True)
            stage("again", args, place, site)
            shutil.rmtree(place / "profile")
            (place / "kept").rename(place / "profile")
            site.use("new")
            say("== opened in the version under test")
            ended = stage("open", args, place, site)
            now, _ = stored(args, place, site)
            whole = compare(before, now, args.evidence)
            opened = json.loads((place / "opened.json").read_text()) if ended else {}
            shown = json.loads((place / "shown.json").read_text())
            say("   " + json.dumps(opened)[:900])
            checks = [
                (ended, "the calculator opens and answers"),
                (whole >= left, f"no old file is lost by opening it ({whole} of {FILES}, 1.0 left {left})"),
                (opened.get("memory", [0])[0] == 20, "the program is whole in the calculator's memory"),
                (opened.get("drive", {}).get("files", 0) >= left, "the drive shows the files of the image"),
                (opened.get("copy", [False, "ERR"])[0] and "ERR" not in opened["copy"][1].upper(), "a further COPY works"),
                (any("AFTER" in names(data) for key, data in now.items() if key.endswith(IMAGE)), "and is in the stored image"),
                *[(bool(set(opened.get("shown", {}).get(name, [])) & set(shown[name])), f"the {name} shows what it showed") for name in OTHERS]]
            for good, text in checks:
                failed += not good
                say(("PASS " if good else "FAIL ") + text)
        finally:
            site.stop()
    say(f"{len(checks) - failed} passed, {failed} failed, {args.browser}, {'Lite' if args.lite else args.build}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
