#!/usr/bin/env python3
"""Give each resource in a release its own content address.

usage: tools/stamp-release.py STAGE_DIR BUILD_ID [VERSION]

The entry page chooses one set of engines and catalogs. Each catalog or ROM
index already gives the SHA-256 of the files it lists. Keep their logical
names for saved states, the asset cache and the calculator file system.
"""
import hashlib
from html import escape
import json
from pathlib import Path
import re
import sys


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    if len(sys.argv) not in (3, 4):
        sys.exit(__doc__)
    stage, build = Path(sys.argv[1]), sys.argv[2]
    if not re.fullmatch(r"[A-Za-z0-9._-]+", build):
        sys.exit(f"bad build id: {build!r}")

    index = stage / "index.html"
    html = index.read_text()
    names = {}
    resources = {}
    for path in sorted(stage.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(stage)
        if rel.parts[0] not in {"build", "calculators", "bundled-roms"} and not (
                len(rel.parts) == 1 and rel.suffix in {".js", ".css", ".png"}):
            continue
        prefix = digest(path)[:16]
        new = rel.with_name(prefix + "-" + rel.name)
        if (stage / new).exists():
            sys.exit(f"duplicate release name: {new}")
        path.rename(stage / new)
        names[rel.as_posix()] = new.as_posix()
        if rel.parts[0] not in {"calculators", "bundled-roms"} or rel.name in {
                "assets.json", "catalog.json", "index.json", "48gx.ico"}:
            resources[rel.as_posix()] = prefix

    # Give the manifest its own content address after it names the stamped icons.
    manifest = stage / "app.webmanifest"
    app = json.loads(manifest.read_bytes())
    for icon in app["icons"]:
        icon["src"] = names[icon["src"]]
    manifest.write_text(json.dumps(app, indent=2) + "\n")
    names[manifest.name] = digest(manifest)[:16] + "-" + manifest.name
    manifest.rename(stage / names[manifest.name])

    table = escape(json.dumps(resources, separators=(",", ":")))
    substitutions = [
        ('<meta name="emu-web-build" content="">',
         f'<meta name="emu-web-build" content="{build}">\n<meta name="emu-web-files" content="{table}">'),
    ]
    for name in ("style.css", "calculators/emu48/48gx.ico", "sha256.js", "printer82240.js", "app.js", "coi-sw.js",
                 "apple-touch-icon.png", "app.webmanifest"):
        substitutions.append((f'"{name}"', f'"{names[name]}"'))
    if len(sys.argv) == 4:
        version = escape(sys.argv[3])
        html, count = re.subn(r'<p id="about-version">emu-web [^<]+</p>',
                              lambda _: f'<p id="about-version">emu-web {version}</p>', html)
        if count != 1:
            sys.exit(f'{index}: expected one About version')
    for old, new in substitutions:
        if old not in html:
            sys.exit(f'{index}: missing unstamped reference {old!r}')
        html = html.replace(old, new)
    index.write_text(html)

    for name in ("BUNDLED-ROMS.txt", "ROM-MANIFEST.txt", "BUILD-INFO.txt"):
        path = stage / name
        if not path.exists():
            continue
        text = path.read_text()
        for original, stamped in sorted(names.items(), key=lambda pair: -len(pair[0])):
            if original in text:
                text = text.replace(original, stamped)
        path.write_text(text)

    with (stage / "SHA256SUMS").open("w") as sums:
        for path in sorted(stage.rglob("*")):
            if path.is_file() and path != stage / "SHA256SUMS":
                print(f"{digest(path)}  {path.relative_to(stage).as_posix()}", file=sums)
    print(f"stamped {len(names)} files in {stage} with build id {build}")


if __name__ == "__main__":
    main()
