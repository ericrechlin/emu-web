#!/usr/bin/env python3
"""Pack every Lite page and check it: its size against the limit, its notices,
and that nothing in it gives an element the web class, whose style rules the
pages leave out.

    python3 tools/test_lite_sizes.py
"""
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lite"))
sys.path.insert(0, str(ROOT / "tools"))
from pack import MODELS, lite_script, pack, pack_index, standard_face, unpacked  # noqa: E402
from check_artifact_notices import check_size                  # noqa: E402

WEB_CLASS = re.compile(r"""class\s*=\s*\\?["'][^"']*(?<![\w-])web(?![\w-])|"""
                       r"""classList\.(?:add|toggle)\([^)]*["']web["']|className\s*\+?=\s*["'][^"']*\bweb\b""")


# The tokens of a script, as a JavaScript parser reads them.
TOKENS = """const acorn = require(process.argv[1]);
const source = require("fs").readFileSync(0, "utf8");
console.log(JSON.stringify([...acorn.tokenizer(source, {ecmaVersion: "latest"})].map(t => [t.type.label, String(t.value)])));
"""


def tokens(source):
    emsdk = os.environ.get("EMU_WEB_EMSDK") or os.environ.get("EMSDK")
    if not emsdk:
        sys.exit("set EMU_WEB_EMSDK: its JavaScript parser checks what Lite leaves out of the scripts")
    acorn = Path(emsdk) / "upstream/emscripten/node_modules/acorn"
    return subprocess.run(["node", "-e", TOKENS, str(acorn)], input=source, capture_output=True,
                          text=True, check=True).stdout


def main():
    failures = []
    for name in ("web/app.js", "web/sha256.js", "lite/page.js"):
        script = (ROOT / name).read_text()
        kept = re.sub(r"// BEGIN HOSTED ONLY\n.*?// END HOSTED ONLY\n", "", script, flags=re.S)
        if tokens(lite_script(script)) != tokens(kept):
            failures.append(f"{name}: leaving out the comment lines changed the code")
    with tempfile.TemporaryDirectory() as folder:
        output = Path(folder)
        for name in MODELS:
            pack(name, output)
        pack_index(MODELS, output)
        names = {name: standard_face(family, model)["modelName"] for name, (family, model, _) in MODELS.items()}
        for page in sorted(output.glob("*.html")):
            try:
                check_size(page.name, page.stat().st_size)
                source = page.read_text()
                want = "emu-web Lite" if page.stem == "index" else f"{names[page.stem]} — emu-web"
                if f"<title>{want}</title>" not in source:
                    raise ValueError(f"{page.name}: its title is not {want}")
                scripts = unpacked(source) if page.stem != "index" else []
                for name in ("loadPrograms", "paste71"):
                    found = any(f"async function {name}(" in text for text in scripts)
                    if found != (page.stem == "71b"):
                        raise ValueError(f"{page.name}: only the HP-71B should carry {name}")
                for text in [source] + scripts:
                    if WEB_CLASS.search(text):
                        raise ValueError(f"{page.name}: gives an element the web class: {WEB_CLASS.search(text)[0]}")
            except ValueError as error:
                failures.append(str(error))
    for failure in failures:
        print("FAIL", failure)
    print(f"{'FAIL' if failures else 'PASS'} {len(MODELS)} Lite pages and their index: {len(failures)} failures")
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
