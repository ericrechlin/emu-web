#!/usr/bin/env python3
"""Check HP-71B plug-in module images. GPL-2.0-or-later.

    python3 tools/check-hp71-module.py [--hrd] FILE...

A soft-configured module (a ROM the HP-71B configures and lists with CAT)
holds a file chain, as the HP-71B Software IDS describes a plug-in ROM: an
8-nibble field, then file headers of 37 nibbles each (name, 8 characters;
type, 4 nibbles; ... ; at nibble 32 the length of the rest of the file, 5
nibbles), file after file, ended by a header whose name begins with two
zero nibbles. Every file must have a name of printable characters, an
HP-71 file type and a length inside the image. The image itself must be a
whole number of 16 KB (the chips of a ROM module).

A hard-wired module (--hrd: HRDFORTH.BIN, the HP-41 Translator's HRD part,
the Diagnostic ROM) is machine code at a fixed address and has no file
chain; for it only the size is checked (16 KB to 64 KB, a power of two).

Prints one line per file (OK or BAD, and the files of the chain) and exits
1 if any image is bad. Note: the Emu71+ Load program check for a module
image (hp71file.c IsModule, the bytes 3B DD DD ED) is for another format
and none of the HP ROM images here has those bytes, the bundled Math Pac
included.
"""
import argparse
import os
import sys

TYPES = {0xE214: "BASIC", 0xE204: "BIN", 0xE208: "LEX", 0xE20C: "KEY", 0xE218: "FORTH",
         0xE21C: "ROM", 0xE0D0: "SDATA", 0xE0F0: "DATA", 0x0001: "TEXT", 0xE222: "GRAPH",
         0xE220: "FORTH"}


def nibbles(data):
    out = []
    for b in data:
        out += [b & 15, b >> 4]
    return out


def field(n, at, count):
    return sum(n[at + k] << (4 * k) for k in range(count))


def chain(data):
    """The files of the chain, or an error text."""
    n = nibbles(data)
    pos, files = 8, []
    while True:
        # the end: a name that begins with two zero nibbles (the image may end right after them)
        if pos + 2 <= len(n) and n[pos] == 0 and n[pos + 1] == 0:
            break
        if pos + 37 > len(n):
            return None, f"the chain runs past the end of the image at nibble {pos}"
        name = bytes(n[pos + 2 * k] | n[pos + 2 * k + 1] << 4 for k in range(8))
        if not all(32 <= c < 127 for c in name) or name[0] == 32:
            return None, f"file {len(files) + 1}: the name {name!r} is not printable"
        ftype = field(n, pos + 16, 4)
        if ftype not in TYPES:
            return None, f"{name.decode().rstrip()}: unknown file type {ftype:04X}"
        length = field(n, pos + 32, 5)
        span = 32 + length
        if length < 5 or pos + span > len(n):
            return None, f"{name.decode().rstrip()}: length {length} nibbles runs past the image"
        files.append(f"{name.decode().rstrip()} {TYPES[ftype]} {span // 2}")
        pos += span
    if not files:
        return None, "no file in the chain"
    return files, None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--hrd", action="store_true", help="the files are hard-wired modules")
    ap.add_argument("files", nargs="+")
    a = ap.parse_args()
    bad = 0
    for path in a.files:
        data = open(path, "rb").read()
        name, size = os.path.basename(path), len(data)
        if a.hrd:
            ok = 16384 <= size <= 65536 and size & (size - 1) == 0
            print(f"{'OK ' if ok else 'BAD'} {name} {size} bytes, hard-wired" + ("" if ok else ": not 16, 32 or 64 KB"))
        else:
            files, error = (None, "not a whole number of 16 KB") if not size or size % 16384 else chain(data)
            ok = files is not None
            print(f"{'OK ' if ok else 'BAD'} {name} {size} bytes" + (f": {', '.join(files)}" if ok else f": {error}"))
        bad += not ok
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
