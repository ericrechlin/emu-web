#!/usr/bin/env python3
"""Stamp a release tree with its build id.

usage: tools/stamp-release.py STAGE_DIR BUILD_ID [VERSION]

Writes the build id into the entry HTML and versions its CSS, scripts and
tab icon. The app uses the same id for engine and calculator asset requests.
When given a version, stamps the About text with the packaged version.
"""
from html import escape
import re
import sys
from pathlib import Path

def main():
    if len(sys.argv) not in (3, 4):
        sys.exit(__doc__)
    stage, build = Path(sys.argv[1]), sys.argv[2]
    if not re.fullmatch(r"[A-Za-z0-9._-]+", build):
        sys.exit(f"bad build id: {build!r}")

    index = stage / "index.html"
    html = index.read_text()
    substitutions = [
        ('<meta name="emu-web-build" content="">',
         f'<meta name="emu-web-build" content="{build}">'),
        ('href="style.css"', f'href="style.css?v={build}"'),
        ('href="calculators/emu48/48gx.ico"', f'href="calculators/emu48/48gx.ico?v={build}"'),
    ]
    substitutions.extend((f'src="{name}"', f'src="{name}?v={build}"')
                         for name in ("sha256.js", "printer82240.js", "app.js"))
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
    print(f"stamped {stage} with build id {build}")

if __name__ == "__main__":
    main()
