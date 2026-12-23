#!/bin/sh
# Reproducibly vendor the pinned upstream trees into third_party/ (shallow
# clone at tag, COMMIT-verified because tags are mutable, nested .git
# removed). Existing trees are verified against VENDOR-MANIFEST.txt rather
# than silently accepted. GPL-2.0-or-later. Run from the repository root.
#
#   tools/vendor-sources.sh            verify every tree; vendor missing ones
#   tools/vendor-sources.sh --update   also re-record the digests (after a
#                                      deliberate change to a vendored tree)
#
# VENDOR-MANIFEST.txt is rewritten only with --update or when a tree was
# vendored in this run, so a plain run is a read-only check.
set -e
UPDATE=0
[ "${1:-}" = --update ] && UPDATE=1
changed=$(mktemp)
trap 'rm -f "$changed"' EXIT
# The four Emu+ cores that are compiled: the commits in cores/cores.ini plus the
# web changes (tools/cores.py), so they are verified here but never fetched.
# Columns: directory, source commit.
PLUS=$(python3 tools/cores.py pins)
# Columns: directory, tag, commit, clone URL ("local" = kept only here, the files the build and its check take),
# license files whose SHA-256 is recorded in the manifest.
PINNED="emu42android Emu42ForAndroid_2.8 ee1e48b298775fb5ade028363c601d97da21ec18 https://github.com/dgis/emu42android.git COPYING.TXT
emu48android Emu48ForAndroid_3.2 0e5908bcbcb068019ac5ea7ec1b2f52bbe9eb809 https://github.com/dgis/emu48android.git LICENSE-GPL.TXT,LICENSE-MIT.TXT
emu28android Emu28ForAndroid_2.0 e7260ae4ad1dc89d71562ed30a26c5721bca7638 https://github.com/dgis/emu28android.git COPYING.TXT
emu71android - 228834887289aacecac1de463d525df7da520bcb local COPYING.TXT"

manifest() { # content digest of a vendored tree
  (cd "$1" && find . -type f ! -path "./.git/*" -print0 | sort -z | xargs -0 sha256sum | sha256sum | cut -d" " -f1)
}

echo "$PINNED" | while read -r repo tag commit url licenses; do
  dir="third_party/$repo"
  if [ -d "$dir" ]; then
    current=$(manifest "$dir")
    recorded=$(grep "^$repo " third_party/VENDOR-MANIFEST.txt 2>/dev/null | cut -d" " -f2 || true)
    if [ "$UPDATE" = 1 ]; then
      echo "re-recording $repo"
    elif [ -n "$recorded" ] && [ "$current" != "$recorded" ]; then
      echo "VERIFICATION FAILED: $dir content digest mismatch (expected $recorded, got $current)" >&2
      exit 1
    elif [ -z "$recorded" ]; then
      echo "VERIFICATION FAILED: no recorded digest for $repo" >&2
      exit 1
    fi
    echo "verified $repo against manifest"
  else
    echo "vendoring $repo @ $tag (expect $commit)"
    if [ "$url" = local ]; then
      echo "MISSING: $dir has no public source; restore it with: git checkout -- $dir" >&2; exit 1
    else
      git clone --quiet --depth 1 --branch "$tag" "$url" "$dir"
    fi
    got=$(git -C "$dir" rev-parse HEAD)
    if [ "$got" != "$commit" ]; then
      echo "COMMIT MISMATCH for $repo: tag $tag now points at $got, pinned is $commit" >&2
      rm -rf "$dir"; exit 1
    fi
    rm -rf "$dir/.git"
    echo vendored > "$changed"
  fi
done

echo "$PLUS" | while read -r repo commit; do
  current=$(manifest "third_party/$repo")
  recorded=$(grep "^plus $repo " third_party/VENDOR-MANIFEST.txt 2>/dev/null | cut -d" " -f3 || true)
  if [ "$UPDATE" = 1 ]; then
    echo "re-recording $repo"
  elif [ -z "$recorded" ]; then
    echo "VERIFICATION FAILED: no recorded digest for $repo (run with --update after review)" >&2
    exit 1
  elif [ "$current" != "$recorded" ]; then
    echo "VERIFICATION FAILED: third_party/$repo content digest mismatch (expected $recorded, got $current)" >&2
    exit 1
  else
    echo "verified $repo against manifest"
  fi
done

if [ "$UPDATE" != 1 ] && [ ! -s "$changed" ]; then
  echo "all vendored trees verified; VENDOR-MANIFEST.txt unchanged"
  exit 0
fi

# (re)write the manifest from the verified trees
: > third_party/VENDOR-MANIFEST.txt
echo "$PINNED" | while read -r repo tag commit url licenses; do
  [ -d "third_party/$repo" ] || continue
  echo "$repo $(manifest third_party/$repo) # $tag $commit" >> third_party/VENDOR-MANIFEST.txt
  for f in $(echo "$licenses" | tr ',' ' '); do
    echo "  license $repo/$f $(sha256sum "third_party/$repo/$f" | cut -d" " -f1)" >> third_party/VENDOR-MANIFEST.txt
  done
done
echo "$PLUS" | while read -r repo commit; do
  echo "plus $repo $(manifest third_party/$repo) # imported from $commit with the web changes (docs/UPSTREAM.md)" >> third_party/VENDOR-MANIFEST.txt
done
echo "third_party/VENDOR-MANIFEST.txt updated"
