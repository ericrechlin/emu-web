#!/usr/bin/env python3
"""Package a cooperative emu-web calculator as one offline HTML file."""
import argparse
import base64
import difflib
import gzip
import hashlib
import html
import json
import re
import sys
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
WEB = ROOT / "web"
sys.path.insert(0, str(ROOT / "tools"))
from artifact_notices import lite_entries, lite_html, lite_stored, notices as notice_files
from check_artifact_notices import check_lite_page
from check_package_privacy import HOST_PATH, scan

MODELS = {
    "42s": ("emu42", "42S", "Stack and Registers"),
    "28c": ("emu28", "28C", "Stack"),
    "48gx": ("emu48", "48GX", "Stack and Cards"),
    "71b": ("emu71", "71B", "Files and Ports"),
    "32sii": ("emu42", "32SII", "Stack and Registers"),
    "21s": ("emu42", "21S", "Value and Registers"),
    "19bii": ("emu42", "19BII", "Stack and Registers"),
    "50g": ("emu48", "50g", "Stack and Cards"),
    "10b": ("emu42", "10B", "Value and Registers"),
    "14b": ("emu42", "14B", "Value and Registers"),
    "17b": ("emu42", "17B", "Value and Registers"),
    "17bii": ("emu42", "17BII", "Stack and Registers"),
    "20s": ("emu42", "20S", "Value and Registers"),
    "22s": ("emu42", "22S", "Value and Registers"),
    "27s": ("emu42", "27S", "Value and Registers"),
    "28s": ("emu42", "28S", "Stack"),
    "32s": ("emu42", "32S", "Stack and Registers"),
    "38g": ("emu48", "38G", None),
    "39g": ("emu48", "39G", None),
    "39gplus": ("emu48", "39g+", None),
    "39gs": ("emu48", "39gs", None),
    "40g": ("emu48", "40G", None),
    "40gs": ("emu48", "40gs", None),
    "48gii": ("emu48", "48gII", "Stack"),
    "48s": ("emu48", "48S", "Stack"),
    "48g": ("emu48", "48G", "Stack"),
    "48gplus": ("emu48", "48G+", "Stack"),
    "48sx": ("emu48", "48SX", "Stack and Cards"),
    "49g": ("emu48", "49G", "Stack"),
    "49gplus": ("emu48", "49g+", "Stack and Cards"),
}
CARDLESS_VARIANTS = {"48S": "real48s-adaptive", "48G+": "real48gp-adaptive"}
ICON = re.compile(rb'^[ \t]*Icon[ \t]+"[^"]+"[^\r\n]*(?:\r?\n|$)', re.I | re.M)
ALTERNATE = re.compile(rb'^[ \t]*AlternateFace[ \t]+"([^"]+)"[^\r\n]*(?:\r?\n|$)', re.I | re.M)


def text(path):
    return path.read_text(encoding="utf-8")


def credits(family, title):
    emulator = f"Emu{family[3:]}"
    body = (
        f"<p>{html.escape(title)} uses {emulator}+ by Sébastien Carlier and Christoph Gießelink. "
        "Eric Rechlin ported it to WebAssembly with the portability layer after Régis Cosnier’s "
        "Android ports. The Real Adaptive face is by Eric Rechlin.</p>"
        "<p>The engine, the Nonpareil+ face renderer and the interface, adapted from "
        "Nonpareil-Lite, are GPL-2.0-or-later. HP firmware remains HP’s copyright.</p>"
        "<p>HP, Hewlett-Packard and their logos are trademarks "
        "of HP Inc or Hewlett Packard Enterprise Company.</p>"
    )
    if family == "emu71":
        body += (
            "<p>ILPer, ILVideo80 and ILDoslink are by Jean-François Garnier and Christoph Gießelink. "
            "Module images come from hpcalc.org, Sylvain Côté’s HP-71 Compendium and J-F Garnier’s site "
            "(JPC ROM, Joe Horn’s Symbolix and Scott Adams’s Pirate Adventure). "
            "Module images remain their authors’ copyright.</p>"
        )
    return body


def write_html(output, name, result):
    data = result.encode()
    if HOST_PATH.search(data):
        raise ValueError(f"Local path or account name in {name}.html")
    if name != "index":
        check_lite_page(f"{name}.html", result)
    for member, reason in scan(f"{name}.html", data):
        raise ValueError(f"Private reference in {member}: {reason}")
    output.mkdir(parents=True, exist_ok=True)
    path = output / f"{name}.html"
    path.write_bytes(data)
    print(f"{path}: {len(data):,} bytes")


def pack_index(names, output):
    families = {
        "emu42": "Business and scientific",
        "emu28": "Graphing (HP-28)",
        "HP-38/39/40": "Graphing (HP-38, 39 and 40)",
        "emu48": "Graphing (HP-48, 49 and 50)",
        "emu71": "HP-71",
    }
    def index_family(engine, model):
        if model == "28S":
            return "emu28"
        if engine == "emu48" and model.startswith(("38", "39", "40")):
            return "HP-38/39/40"
        return engine

    sections = []
    for family, heading in families.items():
        links = "".join(
            f'<li><a href="{name}.html">{html.escape(standard_face(engine, model)["modelName"])}</a></li>\n'
            for name, (engine, model, _) in MODELS.items()
            if index_family(engine, model) == family and
               (name in names or (output / f"{name}.html").is_file())
        )
        if links:
            sections.append(f"<section><h2>{heading}</h2><ul>\n{links}</ul></section>")
    write_html(output, "index", text(HERE / "index.html").replace("@MODELS@", "\n".join(sections)))


def standard_face(family, model):
    catalog = json.loads(text(WEB / "calculators" / family / "catalog.json"))
    if model in CARDLESS_VARIANTS:
        kml = CARDLESS_VARIANTS[model] + ".kml"
        return next(entry for entry in catalog if entry["kml"] == kml) | {
            "modelId": model, "modelName": f"HP {model}", "standard": True,
        }
    return next(entry for entry in catalog if entry.get("standard") and entry.get("modelId") == model)


def face_ratio(source, compact):
    width, height = map(int, re.search(rb"(?m)^size\s+(\d+)\s+(\d+)", source).groups())
    if compact:
        crop = re.search(rb"(?m)^compact\s+\d+\s+\d+\s+(\d+)\s+(\d+)", source)
        if crop:
            width, height = map(int, crop.groups())
            for axis, length in re.findall(rb"(?m)^compact-collapse\s+([xy])\s+\d+\s+(\d+)", source):
                if axis == b"x":
                    width -= int(length)
                else:
                    height -= int(length)
    return f"{width} / {height}"


def difference(base, target):
    """What makes the text file target out of base: [first line, lines to replace, new lines],
    the last place first, so that each can be applied as it is (assetBody in lite/page.js)."""
    before, after = (data.decode("utf-8").split("\n") for data in (base, target))
    opcodes = difflib.SequenceMatcher(None, before, after, autojunk=False).get_opcodes()
    edits = [[start, end - start, after[first:last]]
             for tag, start, end, first, last in reversed(opcodes) if tag != "equal"]
    for start, count, lines in edits:
        before[start:start + count] = lines
    if "\n".join(before).encode() != target:
        raise ValueError("The difference between two faces does not give the second one")
    return json.dumps(edits, ensure_ascii=False, separators=(",", ":")).encode()


CSS_PART = re.compile(r"""/\*.*?\*/|"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|[{};,()\[\]]""", re.S)


def needs_web(selector):
    """Whether a selector can only match where an element has the web class.
    What is in brackets (:not(.web), :is(.web, p), [class=".web"]) is not looked
    into: such a selector is kept."""
    outside, depth = [], 0
    for char in re.sub(r"/\*.*?\*/", " ", selector, flags=re.S):
        depth += char in "(["
        if not depth:
            outside.append(char)
        depth -= char in ")]"
    return re.search(r"\.web(?![\w-])", "".join(outside)) is not None


def without_web_rules(css):
    """A style sheet for a Lite page, which has no element of class web: the
    selectors that need one are left out, and rules and @media blocks that are
    left with nothing. Every other rule stays as written."""
    out, start, commas, depth = [], 0, [], 0
    parts = CSS_PART.finditer(css)
    for part in parts:
        token = part[0]
        if token in ("(", "["):
            depth += 1
        elif token in (")", "]"):
            depth -= 1
        elif token == "," and not depth:
            commas.append(part.start())
        elif token == ";" and not depth:
            out.append(css[start:part.end()])
            start, commas = part.end(), []
        elif token == "{":
            opened, level = part.end(), 1
            for inner in parts:
                level += {"{": 1, "}": -1}.get(inner[0], 0)
                if not level:
                    break
            if level:
                raise ValueError("Unbalanced braces in a style sheet")
            prelude, body, end = css[start:part.start()], css[opened:inner.start()], inner.end()
            lead = re.match(r"(?:\s+|/\*.*?\*/)*", prelude, re.S)[0]
            if prelude[len(lead):].startswith(("@media", "@supports", "@layer", "@container")):
                kept = without_web_rules(body)
                if re.sub(r"/\*.*?\*/", "", kept, flags=re.S).strip():
                    out.append(prelude + "{" + kept + "}")
            elif prelude[len(lead):].startswith("@"):
                out.append(css[start:end])
            else:
                if any(t[0] == "{" for t in CSS_PART.finditer(body)):
                    raise ValueError(f"Nested style rules are not handled: {prelude.strip()}")
                cuts = [start + len(lead) - 1] + commas + [part.start()]
                selectors = [css[a + 1:b].strip() for a, b in zip(cuts, cuts[1:])]
                kept = [s for s in selectors if not needs_web(s)]
                if len(kept) == len(selectors):
                    out.append(css[start:end])
                elif kept:
                    out.append(lead + ", ".join(kept) + " {" + body + "}")
            start, commas = end, []
    out.append(css[start:])
    return "".join(out)


def unpacked(page):
    """The scripts a Lite page carries compressed."""
    payload = json.loads(re.search(r'<script id="payload" type="application/json">(.*?)</script>', page, re.S)[1])
    return [gzip.decompress(base64.b64decode(data)).decode() for name, data in payload["files"].items()
            if name.startswith("scripts/")]


def lite_script(source):
    """A script as a Lite page carries it: without the hosted-only blocks and the
    lines that are only a comment. The notice at the top stays."""
    source = re.sub(r"// BEGIN HOSTED ONLY\n.*?// END HOSTED ONLY\n", "", source, flags=re.S)
    notice = re.match(r"(?://.*\n)*", source)[0]
    return notice + re.sub(r"(?m)^[ \t]*//.*\n", "", source[len(notice):])


def lite_style(css):
    """style.css as a Lite page carries it: without the rules for class web and
    without comments. The notice at the top stays."""
    css = without_web_rules(css)
    notice = re.match(r"/\*.*?\*/\n", css, re.S)[0]
    css = CSS_PART.sub(lambda part: "" if part[0].startswith("/*") else part[0], css[len(notice):])
    return notice + re.sub(r"\n[ \t\n]*\n", "\n", css)


def compact_entry(family, face):
    kml = face["kml"].removesuffix(".kml") + "-compact.kml"
    return next(entry for entry in json.loads(text(WEB / "calculators" / family / "catalog.json")) if entry["kml"] == kml)


def page_roms(family, face):
    if family == "emu71":
        manifest = json.loads(text(ROOT / "tools/bundled-roms.json"))
        return {rom["rom"] for rom in manifest["roms"] if rom["family"] == family}
    return {face.get("firmware", face["rom"])}


def page_sources(name):
    """The files a page is made of besides its emulator, relative to the repository: they
    give the page its time in the ZIP (tools/package-lite.py). catalog.json and assets.json
    list every calculator, so a change of another one would count: they are left out."""
    if name == "index":
        return ["lite/index.html", "lite/pack.py"]
    family, model, _ = MODELS[name]
    skins = f"web/calculators/{family}"
    assets = json.loads(text(ROOT / skins / "assets.json"))
    face = standard_face(family, model)
    keys = [key for key in dict.fromkeys(face["deps"] + compact_entry(family, face)["deps"])
            if not key.lower().endswith(".ico")]
    files = [f'{skins}/{assets.get(key, {}).get("path", key)}' for key in keys]
    notes = [entry.source for entry in notice_files(family, [Path(file).name for file in files])]
    return [*(f"lite/{file}" for file in ("pack.py", "page.html", "page.js", "boot.js", "notices.js")),
            *(f"web/{file}" for file in ("index.html", "style.css", "app.js", "sha256.js")),
            "tools/artifact_notices.py", *notes, *files,
            *(f"web/bundled-roms/{family}/{rom}" for rom in page_roms(family, face))]


def pack(name, output):
    family, model, panel = MODELS[name]
    directory = WEB / "calculators" / family
    face = standard_face(family, model)
    compact = compact_entry(family, face)
    if model in CARDLESS_VARIANTS:
        compact = compact | {"modelId": model, "modelName": face["modelName"]}
    if any(compact.get(key) != face.get(key) for key in ("modelId", "model", "ram", "rom", "firmware")):
        raise ValueError(f"{compact['kml']} does not use the standard calculator's memory and firmware")
    assets = json.loads(text(directory / "assets.json"))
    rom_dir = WEB / "bundled-roms" / family
    rom_index = json.loads(text(rom_dir / "index.json"))["roms"]
    roms = page_roms(family, face)
    engine = ROOT / "build" / family / f"{family}-lite"
    title = face["modelName"]
    files = {}

    def add(path, data):
        if HOST_PATH.search(data):
            raise ValueError(f"Local path or account name in {path}")
        files[path] = base64.b64encode(gzip.compress(data, compresslevel=9, mtime=0)).decode("ascii")

    def verified(source, pin):
        data = source.read_bytes()
        if pin and (len(data) != pin["bytes"] or hashlib.sha256(data).hexdigest() != pin["sha256"]):
            raise ValueError(f"Integrity check failed for {source.name}")
        return data

    def add_json(path, data):
        add(path, json.dumps(data, separators=(",", ":")).encode())

    skin = f"calculators/{family}"
    firmware = f"bundled-roms/{family}"
    staged = {}
    alternates = set()
    # A Lite page has no tab icon, so leave out the skin's .ico.
    for entry in (face, compact):
        entry["deps"] = [key for key in entry["deps"] if not key.lower().endswith(".ico")]
        entry.pop("icon", None)
    for key in dict.fromkeys(face["deps"] + compact["deps"]):
        asset = assets.get(key, {})
        path = asset.get("path", key)
        data = verified(directory / path, asset)
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError(f"{path} requires the native PNG decoder, which Lite omits")
        if Path(path).suffix.lower() in {".kml", ".kmi"}:
            parent = PurePosixPath(path).parent
            alternates.update(str(parent / match[1].decode()) for match in ALTERNATE.finditer(data))
            data = ICON.sub(b"", ALTERNATE.sub(b"", data))
        staged[key] = (path, data)

    # Preserve both KML names for native states. For each layout package
    # its primary orientation, since AlternateFace loads both at once.
    for entry in (face, compact):
        entry["deps"] = [key for key in entry["deps"] if staged[key][0] not in alternates]
    full_face, compact_face = (
        next(staged[key] for key in entry["deps"] if key.endswith(".face")) for entry in (face, compact)
    )
    index, differences = {}, {}
    for key in dict.fromkeys(face["deps"] + compact["deps"]):
        path, data = staged[key]
        index[key] = {**assets.get(key, {}), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        if path == compact_face[0] != full_face[0]:
            # Two faces of one calculator are nearly the same file.
            differences[f"{skin}/{path}"] = f"{skin}/{full_face[0]}"
            data = difference(full_face[1], data)
        add(f"{skin}/{path}", data)

    add_json(f"{skin}/catalog.json", [face, compact])
    add_json(f"{skin}/assets.json", index)
    add_json(f"{firmware}/index.json", {"roms": {key: rom_index[key] for key in sorted(roms)}})
    for key in sorted(roms):
        add(f"{firmware}/{key}", verified(rom_dir / key, rom_index[key]))
    wasm = engine.with_suffix(".wasm").read_bytes()
    add(f"build/{family}/{family}-coop.wasm", wasm)
    raster_version = hashlib.sha256(wasm + json.dumps(index, sort_keys=True).encode()).hexdigest()
    web_page = text(WEB / "index.html")
    controls = web_page.split("<body>", 1)[1].split("<script>", 1)[0]
    before, face_markup = controls.split("<!-- BEGIN FACE FRAME -->", 1)
    face_markup, after = face_markup.split("<!-- END FACE FRAME -->", 1)
    # lite/page.html has the face's shadow image; the hosted page's copy would be a second one.
    face_markup, removed = re.subn(r'<img id="face-shadow"[^>]*>', "", face_markup)
    if removed != 1:
        raise ValueError("The face frame of web/index.html should have one shadow image")
    face_markup = face_markup.replace(
        'id="face-frame" data-loading',
        f'id="face-frame" data-loading style="--face-ratio: {face_ratio(full_face[1], False)}"'
        f' data-compact-ratio="{face_ratio(compact_face[1], True)}"',
    )
    face_markup, removed = re.subn(r"(<script[^>]*>\n)(.*?)[ \t]*(</script>)", lambda part: part[1] + re.sub(
        r"(?m)^[ \t]+", "", lite_script(part[2])) + part[3], face_markup, flags=re.S)
    if removed != 1:
        raise ValueError("The face frame of web/index.html should have one script")
    controls = before + after
    controls = re.sub(r'<button id="b-sound".*?</button>', "", controls)
    controls = re.sub(r'<div id="memory-recovery-toast".*?</div>', "", controls)
    controls = re.sub(r'<!-- BEGIN HOSTED ONLY -->.*?<!-- END HOSTED ONLY -->', "", controls, flags=re.S)
    controls = re.sub(r'<button data-tab="(?:debugger|memory|kmllog)".*?</button>', "", controls, flags=re.S)
    start = controls.index('<div id="tab-about"')
    end = controls.index("</div>", start)
    controls = (controls[:start] + '<div id="tab-about" class="tab"><p id="about-model"></p>'
                '<p id="about-build"></p>' + controls[end:])
    # The key hints use the plain Heros shapes. Faces with other fonts have none,
    # and the 71B's copy draws ' . and , as the large marks of its faceplate.
    label_font = next((path for path in files
                       if path.endswith("-heros-bold.ttf") and not path.endswith("real71b-adaptive-heros-bold.ttf")), None)
    if label_font is None:
        hint_font = "real48gx-adaptive-heros-bold.ttf"
        source = WEB / "calculators" / "emu48"
        label_font = f"{skin}/{hint_font}"
        add(label_font, verified(source / hint_font, json.loads(text(source / "assets.json"))[hint_font]))
    result = text(HERE / "page.html")
    notices = lite_entries(family, (Path(path).name for path in files), roms)
    for filename in dict.fromkeys(lite_stored(notices).values()):
        add(f"notices/{filename}", notices[filename][1])
    # Lite cannot switch families. Only the HP-71B calls the program loader
    # and its multiline paste routines. The website keeps all families.
    web_app = text(WEB / "app.js")
    if family != "emu71":
        web_app = re.sub(r"// BEGIN EMU71 ONLY\n.*?// END EMU71 ONLY\n", "", web_app, flags=re.S)
    web_app = lite_script(web_app)
    add("scripts/engine.js", text(engine.with_suffix(".js")).replace("/home/web_user", "/web_user").encode())
    add("scripts/page.js", (lite_script(text(WEB / "sha256.js")) + "\n" + lite_script(text(HERE / "page.js"))).encode())
    add("scripts/app.js", web_app.encode())
    fields = {
        "TITLE": html.escape(title),
        "PANEL": html.escape(panel or ""),
        "STACKSTATE": "disabled" if panel else "hidden",
        "CREDITS": credits(family, title),
        "NOTICES": lite_html(notices),
        "NOTICEVIEWER": text(HERE / "notices.js"),
        "WEBSTYLE": lite_style(text(WEB / "style.css")),
        "FACESTYLE": "<style id=\"face-loading-style\">" + without_web_rules(
            re.search(r'<style id="face-loading-style">(.*?)</style>', web_page, re.S)[1]) + "</style>",
        "FACEFRAME": face_markup,
        "WEBCONTROLS": controls,
        "PAYLOAD": json.dumps({"family": family, "model": model, "labelFont": label_font, "files": files, "differences": differences,
                               "fullKml": face["kml"], "compactKml": compact["kml"],
                               "panel": panel, "rasterVersion": raster_version, "withoutCards": model == "48G" or model in CARDLESS_VARIANTS},
                              separators=(",", ":")).replace("<", "\\u003c"),
        "BOOT": text(HERE / "boot.js"),
    }
    result = re.sub(r"@([A-Z]+)@", lambda match: fields[match[1]], result)
    write_html(output, name, result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", action="append", choices=MODELS)
    parser.add_argument("--output", type=Path, default=ROOT / "build" / "lite")
    args = parser.parse_args()
    names = args.model or MODELS
    for name in names:
        pack(name, args.output)
    pack_index(names, args.output)


if __name__ == "__main__":
    main()
