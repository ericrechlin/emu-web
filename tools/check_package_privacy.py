#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Audit release archives and standalone pages, including their embedded data."""
import argparse
import base64
import gzip
import html
import io
import json
import os
from pathlib import Path
import re
from zipfile import ZipFile


# The private terms are not in this file. They are read from a file outside the repository (see
# terms_file below), so the checker can ship in the public source.
GENERAL = {
    "home folder": rb"/home/(?!(?:user|username|you|name|example|runner|build|builder|dev|nobody|ubuntu)/)"
                   rb"[A-Za-z_][A-Za-z0-9._-]*/",
    "Windows user folder": rb"[a-z]:\\Users\\(?!(?:Public|Default|All Users|user|username|you|name|example)\\)[^\\\s\"'<>|]+\\",
    # Token prefixes are case-sensitive: matched without case, random text in
    # a compressed page payload ("aKiasjGuz0wYj2g0UEUQ") looks like a key.
    "access token": rb"(?-i:(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|AKIA[0-9A-Z]{16}"
                    rb"|xox[baprs]-[A-Za-z0-9-]{10,}|-----BEGIN [A-Z ]*PRIVATE KEY-----))",
}
INDEXED_IMAGES = {".bmp", ".ico"}
TERMS_VARIABLE = "NP_PRIVACY_TERMS"


def terms_file(environ=os.environ):
    """The file named by NP_PRIVACY_TERMS, or None. One term per line; `re:` starts a regular expression;
    blank lines and lines starting with # are ignored."""
    return environ.get(TERMS_VARIABLE) or None


def read_terms(path):
    terms = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            terms.append(line)
    if not terms:
        raise SystemExit(f"{path}: no private terms in the file")
    return terms


def term_pattern(terms):
    parts = [t[3:].encode() if t.startswith("re:") else re.escape(t.encode()) for t in terms]
    return re.compile(b"|".join(parts), re.I)


def build_patterns(terms=()):
    patterns = {label: re.compile(pattern, re.I) for label, pattern in GENERAL.items()}
    if terms:
        patterns["private term"] = term_pattern(terms)
    return patterns


def load_patterns():
    path = terms_file()
    return build_patterns(read_terms(path) if path else ())


PATTERNS = load_patterns()


def say_terms():
    """Say which kind of check this run is. True when private terms were given."""
    if terms_file():
        print(f"Private terms read from the file named by {TERMS_VARIABLE}.")
        return True
    print(f"No private terms were given ({TERMS_VARIABLE} is not set): general checks only "
          "(home and user folders, access tokens, private keys).")
    return False
HOST_PATH = re.compile(b"|".join(p.pattern for p in PATTERNS.values()), re.I)
PAYLOAD = re.compile(rb'<script id="payload" type="application/json">(.*?)</script>', re.S)
TEXT_DOWNLOAD = re.compile(rb'href="data:text/plain;base64,([A-Za-z0-9+/=]+)"')
BASE85_FIELDS = ("wasm", "library", "cards", "rear", "hp75Library")


def variants(data, suffix):
    yield data
    if suffix in {".exe", ".dll", ".dex", ".arsc", ".xml"} and b"\0" in data:
        yield data.replace(b"\0", b"")
    if b"&" in data and suffix in {".html", ".xml", ".kml", ".svg", ".md"}:
        yield html.unescape(data.decode(errors="replace")).encode()


def scan(label, data, patterns=None):
    suffix = Path(label).suffix.lower()
    payload = PAYLOAD.search(data) if suffix == ".html" else None
    if payload and payload[1].strip() == b"@PAYLOAD@":
        payload = None
    visible = data[:payload.start()] + data[payload.end():] if payload else data
    is_archive = suffix in {".apk", ".zip", ".jar"}
    visible_variants = [label.encode()]
    if not is_archive:
        visible_variants.extend(variants(visible, suffix))
    for reason, pattern in (patterns or PATTERNS).items():
        # Indexed bitmaps are raw palette nibbles; "AKIA" and sixteen capital
        # letters occur in them by chance (upstream calculator pictures).
        if reason == "access token" and suffix in INDEXED_IMAGES:
            continue
        if any(pattern.search(part) for part in visible_variants):
            yield label, reason
    if is_archive:
        with ZipFile(io.BytesIO(data)) as archive:
            for member in archive.infolist():
                if not member.is_dir():
                    yield from scan(f"{label}/{member.filename}", archive.read(member), patterns)
    elif suffix == ".gz" and data.startswith(b"\x1f\x8b"):
        yield from scan(label[:-3], gzip.decompress(data), patterns)
    if suffix == ".html":
        for index, encoded in enumerate(TEXT_DOWNLOAD.findall(data), 1):
            yield from scan(f"{label}/notice-{index}.txt", base64.b64decode(encoded, validate=True), patterns)
    if payload:
        parts = json.loads(payload[1])
        for name, encoded in parts.get("files", {}).items():
            yield from scan(f"{label}/{name.lstrip('/')}", gzip.decompress(base64.b64decode(encoded)), patterns)
        for field in BASE85_FIELDS:
            if isinstance(parts.get(field), str):
                decoded = gzip.decompress(base64.b85decode(parts[field].replace(":", "<")))
                yield from scan(f"{label}/{field}", decoded, patterns)
                if field == "hp75Library":
                    for _, _, _, entries in json.loads(decoded):
                        for _, filename, ext, contents in entries:
                            yield from scan(f"{label}/{filename}{ext}", base64.b64decode(contents), patterns)
        for field in ("notices", "moduleBytes"):
            if field in parts:
                yield from scan(f"{label}/{field}", gzip.decompress(base64.b64decode(parts[field])), patterns)


def artifacts(paths):
    for path in paths:
        if path.is_dir():
            yield from sorted(file for file in path.rglob("*")
                              if file.is_file() and file.suffix.lower() in {".zip", ".apk", ".html"})
        else:
            yield path


def self_test():
    # Invented names: the real terms are never in this file.
    patterns = build_patterns(["zorbleby", "re:fnord[ ._-]+quux"])
    probe = b"contact@" + b"zorbleby.example"
    encoded = base64.b64encode(gzip.compress(probe)).decode()
    page = (b'<script id="payload" type="application/json">'
            + json.dumps({"files": {"face.kml": encoded}}).encode() + b"</script>"
            + b'<a href="data:text/plain;base64,' + base64.b64encode(probe) + b'">Save</a>')
    packaged = io.BytesIO()
    with ZipFile(packaged, "w") as archive:
        archive.writestr("model.html", page)
        archive.writestr("readme.txt", b"see github.com/Fnord_Quux/example")
        archive.writestr("notes.txt", b"built in /ho" + b"me/somebody/work/tree/")
        archive.writestr("win.txt", b"C:\\Users\\somebody\\Desktop\\x")
        archive.writestr("key.txt", b"-----BEGIN RSA PRIV" + b"ATE KEY-----")
        archive.writestr("fine.txt", b"/ho" + b"me/user/example and C:\\Users\\Public\\x")
        archive.writestr("payload.txt", b"aKia" + b"sjGuz0wYj2g0UEUQ")        # random text, not a key
        archive.writestr("picture.bmp", b"AKIA" + b"KJDMMHPOIPRJOOIJ")        # palette data
        archive.writestr("aws.txt", b"AKIA" + b"KJDMMHPOIPRJOOIJ")
    assert set(scan("test.zip", packaged.getvalue(), patterns)) == {
        ("test.zip/model.html/face.kml", "private term"),
        ("test.zip/model.html/notice-1.txt", "private term"),
        ("test.zip/readme.txt", "private term"),
        ("test.zip/notes.txt", "home folder"),
        ("test.zip/win.txt", "Windows user folder"),
        ("test.zip/key.txt", "access token"),
        ("test.zip/aws.txt", "access token"),
    }
    assert not list(scan("clean.txt", b"Public license: GPL-3.0-only.", patterns))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="*", type=Path)
    parser.add_argument("--require-terms", action="store_true",
                        help=f"fail unless {TERMS_VARIABLE} names a file of private terms (release scripts)")
    args = parser.parse_args()
    self_test()
    have_terms = say_terms()
    if args.require_terms and not have_terms:
        print(f"{TERMS_VARIABLE} is required here and is not set.")
        return 2
    paths = args.paths or [Path(path) for path in os.getenv("NP_PRIVACY_ARTIFACTS", "").split(os.pathsep) if path]
    if not paths:
        print("Package privacy scanner self-test passed.")
        return 0
    files = list(dict.fromkeys(artifacts(paths)))
    if not files:
        parser.error("no release ZIPs, APKs or HTML pages found")
    findings = set()
    for path in files:
        findings.update(scan(path.name, path.read_bytes()))
    for label, reason in sorted(findings):
        print(f"{label}: {reason}")
    print(f"Scanned {len(files)} release files. Private references: {len(findings)}.")
    return int(bool(findings))


if __name__ == "__main__":
    raise SystemExit(main())
