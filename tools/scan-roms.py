#!/usr/bin/env python3
"""Fail if a release tree or ZIP contains HP ROM data. GPL-2.0-or-later.

Usage: tools/scan-roms.py TARGET (directory or .zip) --reference PATH...

Three independent checks:
  1. Names: files that look like firmware or calculator state (*.rom, rom.*,
     *.bin, *.e28/e42/e48/e49/e71, .zip archives) are rejected outright.
  2. Size heuristic: the reports list every file of a typical ROM size
     (16 KiB .. 4 MiB powers of two) so a human can see what they are.
  3. Content: for every reference ROM image (each file under the given
     --reference paths), 64-byte windows sampled every 1 KiB, in both the
     packed form and the nibble-expanded form the cores also accept, must not
     occur in any packaged file (WASM, JS, BMP, everything). Windows that are
     constant (erased flash, zero fill) are skipped as non-identifying.
Exit 0 only when no check finds anything.

With --expect-bundled tools/bundled-roms.json the scan is inverted for
releases that ship ROMs: every pinned ROM must be present at
bundled-roms/<family>/<rom> with its exact size and SHA-256, the family
index.json files and BUNDLED-ROMS.txt must list exactly those hashes, and
nothing else may look like or contain ROM data (the pinned ROMs are then also
content references, and only their own bundled-roms/ paths are exempt).
"""
import argparse
import hashlib
import json
import re
from collections import defaultdict
import sys
import zipfile
from pathlib import Path

NAME_RE = re.compile(r"(\.(rom|bin|e28|e42|e48|e49|e71|zip)$)|(^rom\.)", re.I)
WINDOW, STEP = 64, 1024


def package_files(target):
    if target.is_dir():
        for p in sorted(target.rglob("*")):
            if p.is_file():
                yield str(p.relative_to(target)), p.read_bytes()
    else:
        with zipfile.ZipFile(target) as z:
            for info in z.infolist():
                if not info.is_dir():
                    yield info.filename, z.read(info)


def windows(image):
    nib = bytearray()
    for b in image:
        nib += bytes((b & 15, b >> 4))
    out = []
    for form, data in (("packed", image), ("nibbles", bytes(nib))):
        step = STEP if form == "packed" else STEP * 2
        for off in range(0, max(0, len(data) - WINDOW), step):
            w = data[off:off + WINDOW]
            if len(set(w)) > 4:                          # identifying content only
                out.append((form, off, w))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("target", type=Path)
    ap.add_argument("--reference", type=Path, nargs="*", default=[])
    ap.add_argument("--expect-bundled", type=Path, metavar="MANIFEST")
    args = ap.parse_args()
    refs = []
    for r in args.reference:
        refs += [(str(p), p.read_bytes()) for p in ([r] if r.is_file() else sorted(r.rglob("*"))) if p.is_file()]
    files = list(package_files(args.target))
    # Paths inside a ZIP carry the top-level folder (emu-web-<version>/).
    prefix = ""
    if files and all("/" in n for n, _ in files) and len({n.split("/", 1)[0] for n, _ in files}) == 1:
        prefix = files[0][0].split("/", 1)[0] + "/"
    rel = lambda n: n[len(prefix):]
    report = {"target": args.target.name, "files": len(files), "references": [], "name_hits": [],
              "rom_sized": [], "content_hits": []}
    expected = {}
    if args.expect_bundled:
        manifest = json.loads(args.expect_bundled.read_text())
        by_rel = {rel(n): d for n, d in files}
        stamped = "SHA256SUMS" in by_rel and "index.html" in by_rel
        expected = {}
        for r in manifest["roms"]:
            prefix = r["sha256"][:16] + "-" if stamped else ""
            expected[f"bundled-roms/{r['family']}/{prefix}{r['rom']}"] = r
        indexes = set()
        report["bundled"] = []
        report["bundled_errors"] = []
        for path, r in sorted(expected.items()):
            data = by_rel.get(path)
            got = hashlib.sha256(data).hexdigest() if data is not None else None
            ok = data is not None and len(data) == r["bytes"] and got == r["sha256"]
            report["bundled"].append({"file": path, "bytes": r["bytes"], "sha256": r["sha256"], "present_and_matching": ok})
            if not ok:
                report["bundled_errors"].append(f"{path}: " + ("missing" if data is None else f"sha256 {got}"))
            else:
                refs.append((path, data))
        for fam in sorted({r["family"] for r in manifest["roms"]}):
            want = {r["rom"]: {"bytes": r["bytes"], "sha256": r["sha256"]} for r in manifest["roms"] if r["family"] == fam}
            folder = f"bundled-roms/{fam}/"
            if stamped:
                valid = [path for path, data in by_rel.items() if path.startswith(folder)
                         and path.endswith("-index.json")
                         and path == folder + hashlib.sha256(data).hexdigest()[:16] + "-index.json"]
                index = valid[0] if len(valid) == 1 else None
            else:
                index = folder + "index.json"
            indexes.add(index)
            idx = by_rel.get(index)
            if idx is None or json.loads(idx).get("roms") != want:
                report["bundled_errors"].append(f"bundled-roms/{fam}/index.json does not list exactly the pinned ROMs")
        if "ROMS-NOTICE.txt" not in by_rel:
            report["bundled_errors"].append("ROMS-NOTICE.txt is missing")
        listing = by_rel.get("BUNDLED-ROMS.txt", b"").decode("utf-8", "replace")
        for path, r in expected.items():
            if f"{r['sha256']}  {path}" not in listing:
                report["bundled_errors"].append(f"BUNDLED-ROMS.txt lacks '{r['sha256']}  {path}'")
        for n, _ in files:
            if rel(n).startswith("bundled-roms/") and rel(n) not in expected and rel(n) not in indexes:
                report["bundled_errors"].append(f"unexpected file in bundled-roms/: {rel(n)}")
    for name, data in files:
        if rel(name) in expected:
            continue
        base = name.rsplit("/", 1)[-1]
        if NAME_RE.search(base):
            report["name_hits"].append(name)
        if len(data) >= 16384 and len(data) & (len(data) - 1) == 0:
            report["rom_sized"].append({"file": name, "bytes": len(data)})
    # Index a distinctive eight-byte chunk of every window, then confirm
    # the full window on a hit. Scan each payload once per byte alignment.
    probes = defaultdict(list)
    for ref_name, image in refs:
        if len(image) < 4096:
            continue
        ws = windows(image)
        report["references"].append({"file": ref_name, "bytes": len(image), "windows": len(ws)})
        for form, off, window in ws:
            offset = max(range(0, WINDOW, 8), key=lambda i: len(set(window[i:i+8])))
            key = int.from_bytes(window[offset:offset+8], sys.byteorder)
            probes[key].append((offset, window, ref_name, form, off))
    for name, data in files:
        if rel(name) in expected or len(data) < WINDOW:
            continue
        found = set()
        view = memoryview(data)
        for alignment in range(8):
            end = alignment + (len(data) - alignment) // 8 * 8
            for i, key in enumerate(view[alignment:end].cast("Q")):
                if key in probes:
                    for offset, window, ref_name, form, off in probes[key]:
                        pos = alignment + i * 8 - offset
                        if ref_name not in found and pos >= 0 and data.startswith(window, pos):
                            found.add(ref_name)
                            report["content_hits"].append({"reference": ref_name, "form": form,
                                                           "offset": off, "file": name})
    report["clean"] = not report["name_hits"] and not report["content_hits"] and not report.get("bundled_errors")
    print(json.dumps(report, indent=1))
    return 0 if report["clean"] else 1


if __name__ == "__main__":
    sys.exit(main())
