#!/usr/bin/env python3
"""Generate web/calculators/<emu>/catalog.json, assets.json and manifest.json.

catalog.json: one entry per KML script (Global block: Title, Model, Rom,
Bitmap, Hardware, Author, Class) plus what the page needs to load a KML on
its own (lazy loading):
  deps       every file the script reads besides the ROM: the KML itself,
             Include chains (KML/KMI), Bitmap, Icon and Patch files; and
             the icon of the tab when the script does not name it
  icon       the file the script's Icon line names, when it is shipped
             (the page shows it as the tab icon), or
             the one ICON_WITHOUT_LINE lists for the script
  variant    set when the script is a second style of its model rather
             than the model itself; the page opens a model with a script
             that is not one
  ram        the memory configuration the core builds for it (Model letter,
             ROM, effective KML Class); two KMLs with the same value can swap
             faces without a reset
  modelId / modelName / modelRank
             the calculator model the KML emulates, for the Model menu
assets.json: {file: {bytes, sha256}} for every skin file, so the page can
cache files and know when a cached copy is current without asking the
server. manifest.json: the names of those files, sorted.
GPL-2.0-or-later.
"""
import hashlib
import json
import re
import sys
from pathlib import Path

TERMINAL_FONTS = ("Inconsolata-Regular.ttf", "JetBrainsMono-Terminal.ttf", "Emu71TerminalCode-Regular.ttf",
                  "OFL-Inconsolata.txt", "OFL-JetBrainsMono.txt", "OFL-Cascadia.txt", "OFL-Terminus.txt", "LICENSE-Spleen.txt")
GLOBAL_KEYS = ("Title", "Model", "Rom", "Bitmap", "Hardware", "Author")
FILE_DIRECTIVES = ("Include", "Bitmap", "Icon", "Patch")

# Model menu per family: (id, label, test on title+file name), in menu order.
# Emu48's Model letters do not tell 39G from 40G or 49g+ from 50g, so the
# titles decide; the first matching rule wins.
EMU48_MODELS = [
    ("38G", "HP 38G", r"38G"),
    ("39gs", "HP 39gs", r"39gs"),
    ("39g+", "HP 39g+", r"39g\+|39gp"),
    ("39G", "HP 39G", r"39G"),
    ("40gs", "HP 40gs", r"40gs"),
    ("40G", "HP 40G", r"40G"),
    ("48gII", "HP 48gII", r"48gII"),
    ("49g+", "HP 49g+", r"49g\+|49gp"),
    ("49G", "HP 49G", r"49G"),
    ("50g", "HP 50g", r"50g"),
    ("48SX", "HP 48SX", r"48S|\bSx\b"),
    ("48GX", "HP 48GX", r"48G|\bGx\b|GX\b"),
]
EMU48_ORDER = ["38G", "39G", "39g+", "39gs", "40G", "40gs", "48SX", "48G", "48GX", "48gII", "49G", "49g+", "50g"]
# Emu42/Emu28/Emu71: the ROM names the model (HP42S.ROM -> 42S).
EMU42_ORDER = ["10B", "14B", "17B", "17BII", "19BII", "20S", "21S", "22S", "27S", "28S", "32S", "32SII", "42S"]
HYPHENATED_MODELS = {"28C", "10B", "14B", "17B", "20S", "21S", "22S", "27S", "28S", "32S", "42S", "71B"}

# Eric Rechlin's two 14B scripts name no icon; the
# 14b.ico beside them is the 14B's.
ICON_WITHOUT_LINE = {"real14b-xxxl.kml": "14b.ico", "real14b50th-xxxl.kml": "14b.ico"}

# The second style of a model in that set.
VARIANTS = {"real14b50th-xxxl.kml": "50th anniversary", "real32siinew-xxxl.kml": "new style"}


def parse_kml(text):
    out = {}
    for key in GLOBAL_KEYS:
        m = re.search(rf'^\s*{key}\s+"([^"]*)"', text, re.M)
        if m:
            out[key.lower()] = m.group(1)
    m = re.search(r'^\s*Class\s+(\d+)', text, re.M)
    if m:
        out["class"] = int(m.group(1))
    return out


def dependencies(kml, files):
    """Walk the same KML includes and face/font references as the core."""
    paths = {name.lower(): path for name, path in files.items()}
    found, scripts = {}, []
    def visit(path):
        if path.name in found:
            return
        found[path.name] = path
        if path.suffix.lower() not in (".kml", ".kmi", ".face"):
            return
        text = path.read_text(encoding="latin-1")
        if path.suffix != ".face":
            scripts.append(text)
        for ref in re.findall(r'^\s*(?:Include|Bitmap|Icon|Patch|AlternateFace|Face|TerminalTallFace|TerminalSideFace\s+\d+\s+\d+|Font\s+\w+)\s+"([^"]+)"', text, re.I | re.M):
            visit(paths[ref.lower()])
    visit(kml)
    return list(found), "\n".join(scripts)


def model_of(family, info):
    rom = info.get("rom", "")
    if family == "emu48":
        if info.get("model") == "G" and info.get("class") == 32:
            return "48G", "HP 48G", EMU48_ORDER.index("48G")
        hay = info.get("title", "") + " " + info["kml"]
        for mid, label, rx in EMU48_MODELS:
            if re.search(rx, hay):
                return mid, label, EMU48_ORDER.index(mid)
        return info.get("model", "?"), info.get("title", "?"), 99
    mid = re.sub(r"(?i)^HP|\.ROM$", "", rom) or info.get("model", "?")
    rank = EMU42_ORDER.index(mid) if mid in EMU42_ORDER else 50
    separator = "-" if mid in HYPHENATED_MODELS else " "
    return mid, f"HP{separator}{mid}", rank


def ram_of(family, info):
    cls = info.get("class", 0)
    if family == "emu42" and cls == 0:
        cls = 8                         # files.c: NCE2Size = 8 KB unless Class says otherwise
    return f'{info.get("model", "")}|{info.get("rom", "")}|{cls}'


def ram_label(family, info):
    cls, model = info.get("class", 0), info.get("model", "")
    if family == "emu42":
        return f"{cls or 8} KB RAM"
    if family == "emu28":
        return f"{cls} KB RAM card" if cls else "no RAM card"
    if family == "emu48":
        if model in ("6", "A"):
            return "64 KB RAM" if model == "6" else "32 KB RAM"
        if model == "G" and cls == 32:
            return "32 KB RAM"
    return ""


def main(asset_dir, out):
    family = asset_dir.name
    files = {p.name: p for p in sorted(asset_dir.rglob("*")) if p.is_file()
             and p.name not in ("catalog.json", "manifest.json", "assets.json", "ASSET-NOTES.txt")}
    catalog = []
    for kml in (p for p in files.values() if p.suffix.lower() == ".kml"):
        deps, script = dependencies(kml, files)
        info = parse_kml(script)
        info["kml"] = kml.name
        info["set"] = "Photo" if kml.parent.name == "photo" else "Adaptive"
        if re.search(r'^\s*Terminal\s+\d+\s+\d+', script, re.M):
            # A Large Screen face: the glass shows the HP-IL video screen, in a
            # font the Large Screen tab chooses among these
            info["terminal"] = True
            deps = deps + [f for f in TERMINAL_FONTS if f in files and f not in deps]
        info["deps"] = deps
        named = re.search(r'^\s*Icon\s+"([^"]+)"', script, re.M)
        if named:
            info["icon"] = next(n for n in deps if n.lower() == named[1].lower())
        if kml.name in VARIANTS:
            info["variant"] = VARIANTS[kml.name]
        info["ram"] = ram_of(family, info)
        info["ramLabel"] = ram_label(family, info)
        info["modelId"], info["modelName"], info["modelRank"] = model_of(family, info)
        if family == "emu48" and info["rom"] == "rom.49g":
            revision = "1196" if info["modelId"] == "49G" else "215"
            info["firmware"] = f"rom-{revision}.49g"
            info["ram"] += "|" + info["firmware"]
        standard = "real" + info["modelId"].lower().replace("+", "p") + "-adaptive.kml"
        info["standard"] = kml.name == standard
        if info["set"] == "Adaptive":
            default = re.sub(r"-adaptive-landscape(?=[.-])", "-adaptive", kml.name)
            if family == "emu71" and "-adaptive-portrait" in kml.name:
                default = kml.name.replace("-portrait", "").replace(".kml", "-4x5.kml")
            if default != kml.name and default in files:
                info["defaultKml"] = default
        catalog.append(info)
    out.write_text(json.dumps(catalog, indent=1), encoding="utf-8")
    assets = {p.name: {"bytes": p.stat().st_size, "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
                       "path": p.relative_to(asset_dir).as_posix()}
              for p in files.values()}
    (out.parent / "assets.json").write_text(json.dumps(assets, indent=1, sort_keys=True), encoding="utf-8")
    (out.parent / "manifest.json").write_text(json.dumps(sorted(files)) + "\n", encoding="utf-8")
    print(f"{out}: {len(catalog)} skins, {len(assets)} files")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
