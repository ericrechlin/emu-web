#!/usr/bin/env python3
"""Check notice files and About links in completed emu-web downloads."""
import argparse
import base64
import gzip
import html
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import sys
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from artifact_notices import ROOT, hosted_files, lite_entries, lite_stored, notices


class About(HTMLParser):
    """The license sections of the About dialog, as (file name, title) pairs."""

    def __init__(self):
        super().__init__()
        self.sections = []
        self.reads = {}
        self.inside = self.summary = False
        self.name = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "dialog" and attrs.get("id") == "about":
            self.inside = True
        if not self.inside:
            return
        if tag == "details":
            self.name = attrs.get("data-notice")
            if self.name:
                self.reads[self.name] = attrs.get("data-stored")
        elif tag == "summary" and self.name:
            self.summary = True
            self.sections.append((self.name, ""))

    def handle_data(self, data):
        if self.summary:
            name, title = self.sections[-1]
            self.sections[-1] = (name, title + data)

    def handle_endtag(self, tag):
        if tag == "summary":
            self.summary = False
        elif tag == "details":
            self.name = None
        elif tag == "dialog":
            self.inside = False


def plain(data):
    return data.decode(errors="replace").replace("\r", "")


def check_lite_page(filename, body):
    match = re.search(r'<script id="payload" type="application/json">(.*?)</script>', body, re.S)
    payload = json.loads(match[1])
    files = payload.pop("files")
    family = next(name.split("/")[1] for name in files if name.startswith("bundled-roms/"))
    assets = [name for name in files if not name.startswith(("notices/", "scripts/"))]
    roms = {Path(name).name for name in assets
            if name.startswith("bundled-roms/") and not name.endswith("/index.json")}
    expected = lite_entries(family, (Path(name).name for name in assets), roms)
    parser = About()
    parser.feed(body)
    if parser.sections != [(name, title) for name, (title, _) in expected.items()]:
        raise ValueError(f"{filename}: About notice sections differ")
    stored = {name: gzip.decompress(base64.b64decode(data, validate=True))
              for name, data in files.items()}
    notices_stored = {name.removeprefix("notices/") for name in stored if name.startswith("notices/")}
    reads = lite_stored(expected)
    if parser.reads != reads:
        raise ValueError(f"{filename}: About notice sections read the wrong text")
    if notices_stored != set(reads.values()):
        raise ValueError(f"{filename}: notice set differs: {notices_stored ^ set(reads.values())}")
    for script in ("notices.js", "boot.js"):
        if f"<script>{(ROOT / 'lite' / script).read_text(encoding='utf-8')}</script>" not in body:
            raise ValueError(f"{filename}: missing {script}, which unpacks the page")
    # Everything a reader of the page could find without unpacking it.
    visible = body[:match.start()] + body[match.end():] + json.dumps(payload, ensure_ascii=False)
    visible = html.unescape(visible).replace("\r", "").replace("\\n", "\n")
    if re.search(r'href="data:text/plain', visible):
        raise ValueError(f"{filename}: a text file is stored in an uncompressed data link")
    for name, (_, original) in expected.items():
        if stored[f"notices/{reads[name]}"] != original:
            raise ValueError(f"{filename}: corrupt or missing About notice: {name}")
        text = plain(original)
        middle = max(0, len(text) // 2 - 100)
        if text[middle:middle + 200] in visible:
            raise ValueError(f"{filename}: license text stored uncompressed: {name}")
        copies = sum(data.count(original) for data in stored.values())
        if copies != 1:
            raise ValueError(f"{filename}: license text stored {copies} times: {name}")


def check_size(filename, size):
    limits = json.loads((ROOT / "tools/lite_size_limits.json").read_text())
    name = Path(filename).stem
    if name not in limits:
        raise ValueError(f"{filename}: no size limit in tools/lite_size_limits.json")
    if size > limits[name]:
        raise ValueError(f"{filename}: {size:,} bytes is over the limit of {limits[name]:,}. "
                         "Find what grew before raising tools/lite_size_limits.json.")


def check_lite(path):
    if path.is_dir():
        check_lite_set({p.name: p.read_bytes() for p in path.glob("*.html")})
    else:
        with ZipFile(path) as package:
            check_lite_set({name: package.read(name) for name in package.namelist() if name.endswith(".html")})


def check_lite_set(files):
    index = files.pop("index.html").decode()
    links = set(re.findall(r'href="([^"]+\.html)"', index))
    if not files or links != files.keys():
        raise ValueError("Lite download does not contain the pages listed in its index")
    for filename, data in files.items():
        check_size(filename, len(data))
        check_lite_page(filename, data.decode())
    print(f"PASS exact compressed notices and size limits in {len(files)} Lite pages")


def check_zip(path, source=False):
    with ZipFile(path) as package:
        prefix = ""
        if "LICENSES/index.html" not in package.namelist():
            prefix = package.namelist()[0].split("/", 1)[0] + "/"
        for name, expected in hosted_files().items():
            actual = package.read(prefix + "LICENSES/" + name)
            if actual != expected:
                raise ValueError(f"{path}: notice differs from source: {name}")
        if source:
            names = {entry.source for entry in notices()}
            for name in names:
                if package.read(prefix + name) != (ROOT / name).read_bytes():
                    raise ValueError(f"{path}: source notice differs: {name}")
        index = package.read(prefix + ("web/index.html" if source else "index.html"))
        if b'href="LICENSES/index.html"' not in index:
            raise ValueError(f"{path}: About does not link to the packaged notice index")
    print(f"PASS exact notices in {path.name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hosted", type=Path)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--lite", type=Path)
    args = parser.parse_args()
    if not (args.hosted or args.source or args.lite):
        parser.error("pass at least one finished download")
    if args.hosted:
        if args.hosted.is_dir():
            expected = hosted_files()
            for name, data in expected.items():
                if (args.hosted / "LICENSES" / name).read_bytes() != data:
                    raise ValueError(f"Incorrect hosted notice: {name}")
            if 'href="LICENSES/index.html"' not in (args.hosted / "index.html").read_text():
                raise ValueError("Hosted About does not link to the notice index")
            print("PASS exact notices in hosted package")
        else:
            check_zip(args.hosted)
    if args.source:
        check_zip(args.source, source=True)
    if args.lite:
        check_lite(args.lite)


if __name__ == "__main__":
    main()
