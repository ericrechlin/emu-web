"""License and attribution inputs for emu-web's hosted, source and Lite packages."""
import argparse
from dataclasses import dataclass
import html
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FAMILIES = ("emu28", "emu42", "emu48", "emu71")
SDK = "third_party/emscripten-notices"


@dataclass(frozen=True)
class Notice:
    name: str
    title: str
    source: str
    excerpt: str = ""

    def content(self):
        data = (ROOT / self.source).read_bytes()
        if self.excerpt == "stb":
            marker = data.index(b"This software is available under 2 licenses")
            return data[data.rindex(b"/*", 0, marker):data.index(b"*/", marker) + 2]
        if self.excerpt == "dlmalloc":
            start = data.index(b" This is a version (aka dlmalloc)")
            return data[start:data.index(b" * Version 2.8.6", start)]
        return data


def notices(family=None, dependencies=()):
    """A hosted/source package includes every family. A Lite page selects its assets."""
    yield Notice("GPL-2.0.txt", "GNU General Public License, version 2", "COPYING.GPL-2-PLUS.TXT")
    for filename, title in (
        ("Emscripten", "Emscripten"), ("musl", "musl libc"), ("compiler-rt", "LLVM compiler-rt")
    ):
        yield Notice(filename + ".txt", title, f"{SDK}/{filename}.txt")
    yield Notice("dlmalloc.txt", "dlmalloc", f"{SDK}/dlmalloc.c", "dlmalloc")
    if family in (None, "emu71"):
        for filename in ("libcxx", "libcxxabi", "libunwind"):
            yield Notice(filename + ".txt", f"LLVM {filename.replace('libcxx', 'libc++')}",
                         f"{SDK}/{filename}.txt")
    yield Notice("stb_truetype.txt", "stb_truetype (MIT or public domain)",
                 f"third_party/{family or 'emu48'}plus/core/third_party/stb/stb_truetype.h", "stb")
    if not family:
        yield Notice("components.md", "Third-party components", "THIRD-PARTY-NOTICES.md")
        yield Notice("PRINTER-NOTICE.txt", "HP 82240B printer artwork and software", "release/PRINTER-NOTICE.txt")
        yield Notice("Android-port-MIT.txt", "Emu48 Android source notices (MIT)",
                     "third_party/emu48android/LICENSE-MIT.TXT")
        for name in FAMILIES:
            yield Notice(f"{name}-lodepng.txt", f"LodePNG header ({name})",
                         f"third_party/{name}plus/core/lodepng.h")
    yield Notice("ROMS-NOTICE.txt", "Firmware and HP-71B module provenance", "release/ROMS-NOTICE.txt")
    for name in (family,) if family else FAMILIES:
        skins = f"web/calculators/{name}"
        prefix = f"{name}-" if not family else ""
        for filename, title in (
            ("ASSET-NOTES.txt", "Faceplate and keyboard sources"),
            ("README-TeX-Gyre-Heros.txt", "TeX Gyre Heros attribution"),
            ("GUST-FONT-LICENSE.txt", "GUST Font License"),
            ("LPPL-1.3c.txt", "LaTeX Project Public License 1.3c"),
        ):
            yield Notice(prefix + filename, f"{title} ({name})", f"{skins}/{filename}")
        if name == "emu48" and (not family or any(dep.startswith("BezelSans-") for dep in dependencies)):
            yield Notice("README-Bezel-Sans.txt", "Bezel Sans attribution", f"{skins}/README-Bezel-Sans.txt")
            yield Notice("OFL-Jost.txt", "Jost font", f"{skins}/OFL-Jost.txt")
        if name == "emu71":
            for filename, title in (
                ("OFL-Terminus.txt", "Terminus font"), ("LICENSE-Spleen.txt", "Spleen font"),
                ("OFL-Cascadia.txt", "Cascadia Code / Emu71 Terminal Code"),
                ("OFL-Inconsolata.txt", "Inconsolata font"),
                ("OFL-JetBrainsMono.txt", "JetBrains Mono font"),
            ):
                yield Notice(filename, title, f"{skins}/{filename}")
            for device, title in (("ilper", "ILPer / ILDoslink"), ("ilvideo80", "ILVideo80")):
                origin = f"third_party/emu71plus/core/third_party/{device}"
                yield Notice(f"{device}-COPYING.txt", f"{title} license", f"{origin}/COPYING.txt")
                yield Notice(f"{device}-README.md", f"{title} attribution", f"{origin}/README.md")


def index(entries):
    links = "\n".join(f'  <li><a href="{html.escape(n.name)}">{html.escape(n.title)}</a></li>'
                      for n in entries)
    return ("<!doctype html>\n<html lang=\"en\"><meta charset=\"utf-8\">\n"
            "<title>emu-web licenses and credits</title>\n<h1>Licenses and credits</h1>\n"
            f"<ul>\n{links}\n</ul>\n</html>\n").encode()


def hosted_files():
    entries = list(notices())
    return {"index.html": index(entries), **{entry.name: entry.content() for entry in entries}}


def lite_entries(family, dependencies, rom_names):
    dependencies = set(dependencies)
    entries = {entry.name: (entry.title, entry.content()) for entry in notices(family, dependencies)}
    title, provenance = entries["ASSET-NOTES.txt"]
    header, rows = provenance.split(b"\n\n", 1)
    lines = rows.splitlines(keepends=True)
    scoped = [line for line in lines[1:] if line.decode().rstrip().split("  ", 2)[-1] in dependencies]
    entries["ASSET-NOTES.txt"] = (title, header + b"\n\n" + lines[0] + b"".join(scoped))
    manifest = json.loads((ROOT / "tools/bundled-roms.json").read_text())
    lines = []
    for rom in manifest["roms"]:
        if rom["family"] == family and rom["rom"] in rom_names:
            archive = manifest["archives"].get(rom.get("archive"), {})
            origin = archive.get("origin") or archive.get("url") or rom.get("source") or "HP"
            detail = rom.get("source")
            if detail and detail != origin:
                origin += f" ({detail})"
            lines.append(f'{rom["rom"]}  {rom["sha256"]}  {origin}')
    if len(lines) != len(rom_names):
        raise ValueError(f"Missing provenance for a bundled ROM in {family}")
    entries["BUNDLED-ROMS.txt"] = ("Firmware bundled in this page", ("\n".join(lines) + "\n").encode())
    return entries


def lite_stored(entries):
    """Which stored copy each About section reads. Identical texts share one."""
    first = {}
    return {filename: first.setdefault(data, filename) for filename, (_, data) in entries.items()}


def lite_html(entries):
    """The About sections. lite/notices.js fills each one from the page's compressed data."""
    stored = lite_stored(entries)
    return "\n  ".join(
        f'<details data-notice="{html.escape(filename)}" data-stored="{html.escape(stored[filename])}">'
        f'<summary>{html.escape(label)}</summary></details>'
        for filename, (label, _) in entries.items())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    args.directory.mkdir(parents=True, exist_ok=True)
    for name, data in hosted_files().items():
        (args.directory / name).write_bytes(data)


if __name__ == "__main__":
    main()
