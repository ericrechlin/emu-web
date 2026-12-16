#!/usr/bin/env python3
"""Use the HP-28S Adaptive key rectangles for all three clamshells."""

import argparse
from pathlib import Path
import re

from pioneer_layout import BUTTON, move, move_art, read_rectangles, resize_cap

NAMES = ("real28c-adaptive.face", "real19bii-adaptive.face",
         "real19bii-international-adaptive.face")


def normalize(source, reference):
    old = read_rectangles(source)
    target = read_rectangles(reference)
    if old.keys() != target.keys():
        raise ValueError(f"Clamshell key slots differ: {sorted(old.keys() ^ target.keys())}")
    reference_keys = {int(line.split()[1]): line for line in reference.splitlines()
                      if line.startswith("key ")}
    lines = []
    owner, legend = None, False
    program = False
    for line in source.splitlines():
        match = BUTTON.match(line)
        if match:
            owner, legend = int(match[1]), False
        if line.startswith("key "):
            lines.append(reference_keys[int(line.split()[1])])
            continue
        if owner is None or not line or line.startswith("#") or line.startswith("compact"):
            lines.append(line)
            continue
        before, after = old[owner], target[owner]
        if before == after:
            lines.append(line)
            continue
        words = re.findall(r'"[^"]*"|\S+', line)
        start = 4 if words[0] == "when" else 0
        command = words[start]
        if command == "stretch-anchor" and words[1:3] == ["215", "805"]:
            program = True
        if program:
            # The 28C's PROGRAM bracket spans four keys on the left bank.
            dx, dy = (b - a for a, b in zip(old[132].center, target[132].center))
            if command == "line":
                words[1:3] = move(words[1:3], dx, dy)
                words[3:5] = move(words[3:5], dx, dy)
            else:
                move_art(words, start, dx, dy)
            program = not (command == "stretch-anchor" and words[1] == "none")
            lines.append(" ".join(words))
            continue
        if command == "text" and words[-1] == '"ATTN"':
            before, after = old[71], target[71]
        if command == "rect" and not legend:
            resize_cap(words, start, before, after)
        elif command in ("rect", "text", "path", "path+", "stretch-anchor"):
            dx, dy = (b - a for a, b in zip(before.center, after.center))
            move_art(words, start, dx, dy)
            if command == "stretch-anchor":
                legend = words[1] != "none"
        else:
            raise ValueError(line)
        lines.append(" ".join(words))
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--reference", type=Path,
                        default=Path("web/calculators/emu42/real28s-adaptive.face"))
    parser.add_argument("faces", nargs="*", type=Path)
    args = parser.parse_args()
    reference = args.reference.read_text()
    faces = args.faces or [Path("web/calculators", family, name)
                           for family, name in zip(("emu28", "emu42", "emu42"), NAMES)]
    for path in faces:
        original = path.read_text()
        updated = normalize(original, reference)
        if original != updated:
            if args.check:
                raise SystemExit(f"{path}: keypad differs from the HP-28S")
            path.write_text(updated)
    print(f"PASS HP-28S shared key rectangles and pressed-key bounds on {len(faces) + 1} clamshell faces")


if __name__ == "__main__":
    main()
