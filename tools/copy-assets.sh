#!/bin/sh
# Rebuild the catalogs for the vendored Adaptive and Photo sets.
set -eu
cd "$(dirname "$0")/.."
for family in emu28 emu42 emu48 emu71; do
    dir="web/calculators/$family"
    python3 tools/build-catalog.py "$dir" "$dir/catalog.json"
done
