#!/bin/sh
# Build the static-site release ZIP of emu-web. GPL-2.0-or-later.
# Usage: tools/package-release.sh VERSION OUTDIR [EXTRA-ROM-REFERENCE-PATH...]
#   Stages the frontend and printer assets, the calculator
#   skins (web/calculators), build/<emu>/<emu>.{js,wasm} and the cooperative
#   build/<emu>/<emu>-coop.{js,wasm} (no cross-origin isolation) for every target,
#   the bundled ROMs (web/bundled-roms, pinned by tools/bundled-roms.json and
#   listed with hashes in BUNDLED-ROMS.txt, with ROMS-NOTICE.txt), the local launchers and server
#   header configs (release/) plus README/licence/source notes into
#   emu-web-VERSION/, zips it and runs tools/scan-roms.py in bundled mode:
#   every pinned ROM must be present with its exact hash and no other file
#   may contain ROM data. Writes SHA256SUMS. Refuses a dirty tree, a missing
#   target build or an unverified bundled-roms tree. Never includes
#   local-roms/ or anything outside the list.
# Environment: NP_PRIVACY_TERMS is required, a file outside the repository with the private terms
#   (one per line) that tools/check_package_privacy.py and lite/pack.py must not find.
set -e
VERSION=${1:?usage: $0 VERSION OUTDIR [EXTRA-ROM-REFERENCE...]}
OUT=${2:?usage: $0 VERSION OUTDIR [EXTRA-ROM-REFERENCE...]}
shift 2
: "${NP_PRIVACY_TERMS:?package-release: set NP_PRIVACY_TERMS to the file of private terms (kept outside the repository, one per line)}"
python3 -I tools/fetch-bundled-roms.py --verify web/bundled-roms || {
	echo "web/bundled-roms is missing or does not match tools/bundled-roms.json: run tools/fetch-bundled-roms.py" >&2
	exit 1
}
TARGETS="emu28 emu42 emu48 emu71"
NAME="emu-web-$VERSION"

if [ -n "$(git status --porcelain)" ]; then
	echo "working tree is dirty; commit first so the package maps to a commit" >&2
	exit 1
fi
COMMIT=$(git rev-parse HEAD)
# Releases are cut from the default branch only, so main always contains the
# latest release (docs/RELEASING.md). EMU_WEB_ALLOW_UNMERGED=1 overrides this
# for a throwaway test package; never publish such a package.
if [ "${EMU_WEB_ALLOW_UNMERGED:-0}" != 1 ]; then
	git fetch --quiet origin main 2>/dev/null || true
	git merge-base --is-ancestor "$COMMIT" origin/main 2>/dev/null || {
		echo "HEAD $COMMIT is not on origin/main: merge it first (docs/RELEASING.md)" >&2
		exit 1
	}
fi
for t in $TARGETS; do
	for f in "build/$t/$t.js" "build/$t/$t.wasm" "build/$t/$t-coop.js" "build/$t/$t-coop.wasm"; do
		[ -f "$f" ] || { echo "missing $f: run make all" >&2; exit 1; }
		[ "$f" -nt Makefile ] || { echo "$f is older than Makefile: rebuild" >&2; exit 1; }
	done
done

mkdir -p "$OUT"
STAGE="$OUT/$NAME"
[ ! -e "$STAGE" ] || { echo "$STAGE exists; refusing to overwrite" >&2; exit 1; }
mkdir -p "$STAGE/build"
cp web/index.html web/style.css web/app.js web/printer82240.js web/real82240b.png \
	web/app.webmanifest web/apple-touch-icon.png web/icon-192.png web/icon-512.png web/icon-maskable.png \
	web/real82240b-switch-off.png web/real82240b-light-off.png web/sha256.js web/coi-sw.js "$STAGE/"
cp -r web/calculators "$STAGE/calculators"
for t in $TARGETS; do
	mkdir -p "$STAGE/build/$t"
	cp "build/$t/$t.js" "build/$t/$t.wasm" "build/$t/$t-coop.js" "build/$t/$t-coop.wasm" "$STAGE/build/$t/"
done
mkdir -p "$STAGE/build/printer"
cp build/printer/printer.js build/printer/printer.wasm "$STAGE/build/printer/"
cp release/PRINTER-NOTICE.txt "$STAGE/"
cp -r web/bundled-roms "$STAGE/bundled-roms"
cp release/ROMS-NOTICE.txt release/serve.py release/serve.ps1 release/start-windows.cmd release/.htaccess release/_headers release/web.config "$STAGE/"
python3 -I - tools/bundled-roms.json > "$STAGE/BUNDLED-ROMS.txt" <<'PY'
import json, sys
m = json.load(open(sys.argv[1]))
print("ROM images bundled with emu-web (folder bundled-roms/).")
print()
print("Redistribution: " + m["redistribution"])
print()
for k, v in m["upstream_notes"].items():
    print(f"{k}: {v}")
print()
print("Source archives:")
# An archive with "listed_as" is listed by its contents and origin, not by
# its file name or where it was obtained (those stay in tools/bundled-roms.json).
for name, a in m["archives"].items():
    if a.get("listed_as"):
        print(f"  {a['listed_as']}  sha256 {a['sha256']}  from {a['origin']}")
    else:
        print(f"  {name}  sha256 {a['sha256']}  {a.get('url') or a.get('supplied_by')}")
print()
print("Bundled files (sha256  path  bytes  source):")
for r in m["roms"]:
    if "archive" in r:
        listed = m["archives"][r["archive"]].get("listed_as")
        src = r["member"] if listed else f"{r['archive']}:{r['member']}"
    else:
        src = r.get("vendored") or r["supplied"]
    if r.get("source"):
        src += f", {r['source']}"
    print(f"{r['sha256']}  bundled-roms/{r['family']}/{r['rom']}  {r['bytes']}  {src}")
print()
print("Not bundled: " + m["not_bundled"])
print("A ROM file dropped on the calculator replaces the bundled one of the same name.")
PY
cp docs/RELEASE-README.md "$STAGE/README.md"
cp COPYING.GPL-2-PLUS.TXT "$STAGE/COPYING.GPL-2-PLUS.TXT"
python3 -I tools/artifact_notices.py "$STAGE/LICENSES"
{
	echo "emu-web $VERSION"
	echo "source commit: $COMMIT"
	echo "built with: Emscripten ($("$(tools/emsdk-path.sh)/upstream/emscripten/emcc" --version | head -1))"
	echo
	echo "Build artifacts (sha256):"
	for t in $TARGETS; do
		(cd "$STAGE" && sha256sum "build/$t/$t.js" "build/$t/$t.wasm" "build/$t/$t-coop.js" "build/$t/$t-coop.wasm")
	done
	(cd "$STAGE" && sha256sum build/printer/printer.js build/printer/printer.wasm)
} > "$STAGE/BUILD-INFO.txt"

(cd "$STAGE" && { find bundled-roms -type f ! -name index.json
    find calculators -type f \( -iname '*.gpatch' -o -iname 'patch.*' -o -iname '*.pat' \)
} | LC_ALL=C sort | xargs sha256sum > ROM-MANIFEST.txt)
# Then, as comment lines (sha256sum -c skips them), the size and source of each
# bundled ROM that names its source
python3 -I - tools/bundled-roms.json >> "$STAGE/ROM-MANIFEST.txt" <<'PY'
import json, sys
roms = [r for r in json.load(open(sys.argv[1]))["roms"] if r.get("source")]
if roms:
    print("#")
    print("# name  bytes  sha256  source")
    for r in roms:
        print(f"# bundled-roms/{r['family']}/{r['rom']}  {r['bytes']}  {r['sha256']}  {r['source']}")
PY
python3 -I tools/stamp-release.py "$STAGE" "$COMMIT" "$VERSION"
python3 -I tools/archive-release.py "$STAGE"
python3 -I tools/test_release_times.py "$OUT/$NAME.zip" "$OUT/$NAME-source.zip"
python3 -I tools/check_artifact_notices.py --hosted "$OUT/$NAME.zip" --source "$OUT/$NAME-source.zip"
python3 -I tools/check_package_privacy.py --require-terms "$OUT/$NAME.zip" "$OUT/$NAME-source.zip"
python3 -I tools/scan-roms.py "$OUT/$NAME.zip" --expect-bundled tools/bundled-roms.json --reference "$@" > "$OUT/$NAME-rom-scan.json" || {
	echo "ROM scan failed: see $OUT/$NAME-rom-scan.json" >&2
	exit 1
}
echo "$COMMIT" > "$OUT/SOURCE-COMMIT"
cp "$STAGE/ROM-MANIFEST.txt" "$STAGE/BUNDLED-ROMS.txt" "$STAGE/ROMS-NOTICE.txt" "$OUT/"
(cd "$OUT" && sha256sum "$NAME.zip" "$NAME-source.zip" ROM-MANIFEST.txt SOURCE-COMMIT > SHA256SUMS)
echo "packaged $OUT/$NAME.zip (commit $COMMIT); all pinned ROMs present, no other ROM data; SHA256SUMS written"
