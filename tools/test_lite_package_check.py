#!/usr/bin/env python3
"""The Lite page check refuses plain or repeated license texts and oversized pages."""
import base64
import gzip
import json
import sys

from artifact_notices import ROOT, lite_entries, lite_html, lite_stored
sys.path.insert(0, str(ROOT / "lite"))
from pack import difference, without_web_rules
from check_artifact_notices import check_lite_page, check_size


def pack(data):
    return base64.b64encode(gzip.compress(data, mtime=0)).decode()


def page(entries, files, extra=""):
    scripts = [(ROOT / "lite" / name).read_text(encoding="utf-8") for name in ("notices.js", "boot.js")]
    return (f'<dialog id="about">{lite_html(entries)}{extra}</dialog><script>{scripts[0]}</script>'
            f'<script id="payload" type="application/json">{json.dumps({"files": files})}</script>'
            f"<script>{scripts[1]}</script>")


def refused(message, check, *args):
    try:
        check(*args)
    except ValueError as error:
        assert message in str(error), error
        return
    raise AssertionError(f"accepted a page that should fail with: {message}")


def applied(base, edits):
    lines = base.decode().split("\n")
    for start, count, added in json.loads(edits):
        lines[start:start + count] = added
    return "\n".join(lines).encode()


def main():
    old = b"size 1 2\nrect 1\nrect 2\r\nrect 1\ntext \xc3\xa9\n"
    for new in (old, b"", b"first\n" + old + b"last", old.replace(b"rect 1\n", b""), old.replace(b"rect 2", b"a\nb\nc")):
        assert applied(old, difference(old, new)) == new, new
    rom = "HP17B.ROM"
    entries = lite_entries("emu42", (), {rom})
    files = {f"bundled-roms/emu42/{rom}": pack(b"rom"), "bundled-roms/emu42/index.json": pack(b"{}")}
    for name in dict.fromkeys(lite_stored(entries).values()):
        files[f"notices/{name}"] = pack(entries[name][1])
    check_lite_page("17b.html", page(entries, files))

    license_text = entries["GPL-2.0.txt"][1]
    refused("stored uncompressed", check_lite_page, "17b.html",
            page(entries, files, f"<pre>{license_text.decode().replace('<', '&lt;')}</pre>"))
    refused("uncompressed data link", check_lite_page, "17b.html",
            page(entries, files, '<a href="data:text/plain;base64,AAAA">Save</a>'))
    refused("stored 2 times", check_lite_page, "17b.html",
            page(entries, files | {"scripts/app.js": pack(b"/*\n" + license_text + b"*/")}))
    refused("corrupt or missing", check_lite_page, "17b.html",
            page(entries, files | {"notices/GPL-2.0.txt": pack(license_text[:-1])}))
    refused("notice set differs", check_lite_page, "17b.html",
            page(entries, {name: data for name, data in files.items() if name != "notices/GPL-2.0.txt"}))
    refused("missing notices.js", check_lite_page, "17b.html",
            page(entries, files).replace("Unpacking", "Opening"))

    limit = json.loads((ROOT / "tools/lite_size_limits.json").read_text())["17b"]
    check_size("17b.html", limit)
    refused("over the limit", check_size, "17b.html", limit + 1)
    css = (".a, .web .b:is(.c, .d), html:not(.web) p { x: 1 }\n.web .e, .web:root { x: 2 }\n"
           "/* .web { */ @media (min-width: 1px) { .web f { x: 3 } }\n@media print { .website, :root.web g, h { x: \"}\" } }\n")
    got = without_web_rules(css)
    assert got == '.a, html:not(.web) p { x: 1 }\n@media print { .website, h { x: "}" } }\n', repr(got)
    refused("no size limit", check_size, "new.html", 1)
    print("PASS Lite page check refuses plain, repeated, damaged and oversized pages")


if __name__ == "__main__":
    main()
