#!/usr/bin/env python3
"""Use the HP 32S primary legend outlines on the HP 32SII and HP 42S."""

import argparse
from pathlib import Path
import re

from pioneer_layout import FACE, move_art, number, read_rectangles

BUTTON = re.compile(r"(?m)^# Button (\d+): (.+)$")
ON_CAP = re.compile(r"(?m)^stretch-anchor [^\n]+\nwhen key (\d+) ([01]) (?:path|text) [\s\S]*?^stretch-anchor none\n")
MATCH_32SII = {"STO", "RCL", "SIN", "COS", "TAN", "E"}
WORD_WIDTH = {"EXIT": 98, "LOG": 90}


def buttons(source):
    starts = list(BUTTON.finditer(source))
    for index, match in enumerate(starts):
        end = starts[index + 1].start() if index + 1 < len(starts) else len(source)
        yield int(match[1]), match[2], match.start(), end


def primary(source, key, state):
    return [match for match in ON_CAP.finditer(source)
            if int(match[1]) == key and int(match[2]) == state]


def move_primary(source, dx, dy, old_key, new_key):
    result = []
    for line in source.splitlines():
        fields = re.findall(r'"[^"]*"|\S+', line)
        condition = 4 if fields[0] == "when" else 0
        if condition:
            assert int(fields[2]) == old_key
            fields[2] = str(new_key)
        move_art(fields, condition, dx, dy)
        result.append(" ".join(fields))
    return "\n".join(result) + "\n"


def medium_word(block, label, width, font_path):
    from fontTools.ttLib import TTFont

    with TTFont(font_path) as font:
        cmap = font.getBestCmap()
        metrics = font["hmtx"].metrics
        glyphs = font["glyf"]
        cursor = 0
        bounds = []
        for char in label:
            name = cmap[ord(char)]
            advance, bearing = metrics[name]
            glyph = glyphs[name]
            bounds.append((cursor + bearing, glyph.yMin,
                           cursor + bearing + glyph.xMax - glyph.xMin, glyph.yMax))
            cursor += advance
        x0, y0, x1, y1 = (fn(box[i] for box in bounds)
                          for i, fn in enumerate((min, min, max, max)))
        sy = 38 / (y1 - y0)
        sx = width / (x1 - x0)
        anchor = block.splitlines()[0].split()
        cx, cy = map(float, anchor[1:3])
        # The face text command centers advances horizontally and the font's
        # cap height vertically. Correct both to center the visible ink.
        x = cx - sx * (x0 + x1 - cursor) / 2
        y = cy - sy * (glyphs[cmap[ord("H")]].yMax - y0 - y1) / 2
        em = sx * font["head"].unitsPerEm
    condition = block.splitlines()[1].split()[:4]
    return (" ".join(anchor) + "\n" +
            " ".join([*condition, "text", number(x), number(y), number(em),
                      "white", "center", "medium", "yscale", number(sy / sx), f'"{label}"']) +
            "\nstretch-anchor none\n")


def update(target_path, reference):
    source = target_path.read_text()
    reference_boxes = read_rectangles(reference)
    target_boxes = read_rectangles(source)
    by_label = {label: (key, reference[start:end]) for key, label, start, end in buttons(reference)}
    updated = []
    cursor = 0
    is_42s = target_path.name.startswith("real42s-")
    for key, label, start, end in buttons(source):
        if label == "Shift" or label not in (by_label.keys() | WORD_WIDTH.keys()):
            continue
        if not is_42s and label not in MATCH_32SII:
            continue
        block = source[start:end]
        updated.append(source[cursor:start])
        for state in (0, 1):
            matches = primary(block, key, state)
            if not matches:
                raise ValueError(f"{target_path}: missing primary artwork for {label}")
            if label in by_label:
                ref_key, ref_block = by_label[label]
                reference_art = primary(ref_block, ref_key, state)
                assert reference_art, label
                dx, dy = (b - a for a, b in zip(reference_boxes[ref_key].center, target_boxes[key].center))
                replacement = "".join(move_primary(match[0], dx, dy, ref_key, key) for match in reference_art)
            else:
                font = re.search(r'(?m)^font medium "([^"]+)"', source)[1]
                replacement = medium_word(matches[0][0], label, WORD_WIDTH[label], target_path.with_name(font))
            for i, match in reversed(list(enumerate(matches))):
                block = block[:match.start()] + (replacement if i == 0 else "") + block[match.end():]
        updated.append(block)
        cursor = end
    updated.append(source[cursor:])
    target_path.write_text("".join(updated))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    for landscape in ("", "-landscape"):
        reference, = args.directory.rglob(f"real32s-adaptive{landscape}.face")
        for path in sorted(args.directory.rglob(f"*-adaptive{landscape}.face")):
            if FACE.fullmatch(path.name) and path.name.startswith(("real32sii-", "real42s-")):
                update(path, reference.read_text())


if __name__ == "__main__":
    main()
