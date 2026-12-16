#!/usr/bin/env python3
"""The HP 48S, 48SX, 48G, 48G+ and 48GX have the same keys in the same places.

Compares the Adaptive faces, upright and turned: each key's position, size and
touch area, and where each part of the key's picture lies, at rest and
pressed. Colors and lettering differ between the models.

    python3 tools/test_48_keys.py [DIRECTORY]
"""
from pathlib import Path
import sys

FACES = Path(__file__).resolve().parents[1] / "web/calculators/emu48"
MODELS = ("48s", "48sx", "48g", "48gp", "48gx")


def keys(path):
    """The key lines and the geometry of the key pictures of one face."""
    table, art = {}, {}
    for line in path.read_text(encoding="utf-8").splitlines():
        words = line.split()
        if line.startswith("key "):
            table[words[1]] = line
        elif line.startswith("when key ") and words[4] == "rect":
            art.setdefault((words[2], words[3]), []).append(tuple(words[5:9]))
    return table, art


def main():
    directory = Path(sys.argv[1]) if len(sys.argv) > 1 else FACES
    failures = []
    for orientation in ("adaptive", "adaptive-landscape"):
        first = f"real{MODELS[0]}-{orientation}.face"
        table, art = keys(directory / first)
        assert table and art, f"{first}: no keys"
        for model in MODELS[1:]:
            name = f"real{model}-{orientation}.face"
            other_table, other_art = keys(directory / name)
            for what, ours, theirs in (("position", table, other_table),
                                       ("picture", art, other_art)):
                differ = [key for key in sorted(ours.keys() | theirs.keys())
                          if ours.get(key) != theirs.get(key)]
                if differ:
                    failures.append(f"{name}: {len(differ)} keys differ from {first} in {what}, "
                                    f"the first {differ[0]}")
    print("\n".join(failures) or "The five HP 48 faces have the same keys.")
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
