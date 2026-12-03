#!/usr/bin/env python3
"""Install the HP ROM images that emu-web bundles. GPL-2.0-or-later.

tools/bundled-roms.json pins every bundled ROM: its source archive (URL and
SHA-256), or vendored path, plus the member's size and SHA-256. ROM bytes are
never committed; this tool rebuilds web/bundled-roms/<family>/<rom> from the
pinned sources and writes web/bundled-roms/<family>/index.json, which the page
uses to verify each ROM before loading it.

  tools/fetch-bundled-roms.py --archive-dir DIR [--download] [--out DIR]
  tools/fetch-bundled-roms.py --verify DIR      # check an installed tree

Archives are looked up in --archive-dir by name; --download fetches the ones
that have a URL and are missing. PioneerROMs.zip has no public URL and must
be supplied. Any hash mismatch aborts without writing a partial tree.
Run with python3 -I (archives are untrusted input).
"""
import argparse
import hashlib
import io
import json
import shutil
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "tools" / "bundled-roms.json"
FAMILIES = ("emu28", "emu42", "emu48", "emu71")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def load_archive(name, info, archive_dir, download):
    path = archive_dir / name if archive_dir else None
    if path and path.is_file():
        data = path.read_bytes()
    elif download and info.get("url"):
        req = urllib.request.Request(info["url"], headers={"User-Agent": "emu-web-fetch/1"})
        with urllib.request.urlopen(req, timeout=60) as r:
            data = r.read(info["bytes"] + 1)
        if path:
            path.write_bytes(data)
    else:
        how = "download it or pass --download" if info.get("url") else info.get("supplied_by", "supply it")
        raise SystemExit(f"missing archive {name} in {archive_dir}: {how}")
    if sha(data) != info["sha256"]:
        raise SystemExit(f"{name}: SHA-256 {sha(data)} != pinned {info['sha256']}")
    return zipfile.ZipFile(io.BytesIO(data))


def verify_tree(out, manifest):
    bad = []
    for r in manifest["roms"]:
        p = out / r["family"] / r["rom"]
        if not p.is_file():
            bad.append(f"missing {p}")
        elif sha(p.read_bytes()) != r["sha256"]:
            bad.append(f"hash mismatch {p}")
    for fam in FAMILIES:
        idx = out / fam / "index.json"
        want = {r["rom"]: {"bytes": r["bytes"], "sha256": r["sha256"]} for r in manifest["roms"] if r["family"] == fam}
        for path in idx.parent.glob("*"):
            if path != idx and path.name not in want:
                bad.append(f"unexpected {path}")
        if not idx.is_file() or json.loads(idx.read_text())["roms"] != want:
            bad.append(f"index mismatch {idx}")
    return bad


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--archive-dir", type=Path)
    ap.add_argument("--download", action="store_true")
    ap.add_argument("--out", type=Path, default=ROOT / "web" / "bundled-roms")
    ap.add_argument("--verify", type=Path, metavar="DIR")
    a = ap.parse_args()
    manifest = json.loads(MANIFEST.read_text())
    if a.verify:
        bad = verify_tree(a.verify, manifest)
        print("\n".join(bad) or f"{len(manifest['roms'])} bundled ROMs verified in {a.verify}")
        return 1 if bad else 0

    zips = {}
    files = {}
    for r in manifest["roms"]:
        if "archive" in r:
            name = r["archive"]
            if name not in zips:
                zips[name] = load_archive(name, manifest["archives"][name], a.archive_dir, a.download)
            data = zips[name].read(r["member"])
        elif "supplied" in r:
            path = (a.archive_dir or Path(".")) / r["supplied"]
            if not path.is_file():
                raise SystemExit(f"Supply {path.name} from the matching firmware package in --archive-dir")
            data = path.read_bytes()
        else:
            data = (ROOT / r["vendored"]).read_bytes()
        if len(data) != r["bytes"] or sha(data) != r["sha256"]:
            raise SystemExit(f"{r['family']}/{r['rom']}: content does not match the pinned hash")
        files[(r["family"], r["rom"])] = data

    tmp = a.out.with_name(a.out.name + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    for (fam, rom), data in files.items():
        (tmp / fam).mkdir(parents=True, exist_ok=True)
        (tmp / fam / rom).write_bytes(data)
    for fam in FAMILIES:
        (tmp / fam).mkdir(parents=True, exist_ok=True)
        roms = {r["rom"]: {"bytes": r["bytes"], "sha256": r["sha256"]} for r in manifest["roms"] if r["family"] == fam}
        (tmp / fam / "index.json").write_text(json.dumps({"schema": 1, "roms": roms}, indent=1) + "\n")
    bad = verify_tree(tmp, manifest)
    if bad:
        raise SystemExit("\n".join(bad))
    shutil.rmtree(a.out, ignore_errors=True)
    tmp.rename(a.out)
    print(f"installed {len(files)} ROMs into {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
