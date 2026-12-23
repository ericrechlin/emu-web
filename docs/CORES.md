# The four Windows cores

`third_party/emu28plus`, `emu42plus`, `emu48plus` and `emu71plus` are kept as three things:

| What | Where |
|---|---|
| the upstream commit | `cores/cores.ini` (one commit per core, and the one `base` address of the repositories) |
| which upstream files are taken, under which name here | `cores/<core>/files.txt` |
| the web changes | `cores/<core>/patches/*.patch`, one `git diff` per file against the pinned commit |

The trees under `third_party/` stay in the repository, so a source archive builds without network. They are always
exactly the pinned commit plus the patches; `tools/cores.py verify --upstream` rebuilds them from the repositories and
compares byte for byte, and `make check` verifies the lists and the digests in `third_party/VENDOR-MANIFEST.txt`.

Emu28+, Emu42+ and Emu48+ prepare a faceplate for a Windows window in `FACEWIN.C`. The page has its own version of it,
`targets/<emu>/facewin_web.c`, which came from these repositories (`FACEWIN_web.C`) and is kept here now: the Windows
programs do not need it. `core/facewin.c` stays in the trees as it is upstream and is not compiled.

## Taking a new core version

    tools/cores.py status                  # what is new, and how the web changes merge (changes nothing)
    tools/cores.py update --write          # all four to upstream main; or --core emu42plus --to <commit>
    tools/vendor-sources.sh                # re-check the manifest; then docs/UPSTREAM.md, make check

`update` merges every patched file with `git merge-file` (the pinned commit is the base). Files without a web change are
simply taken. If a file does not merge, nothing is written; the merged file with conflict markers is left in
`.cache/cores/conflicts/<core>/` - edit it there and run `update --write` again, and your version is used. A web change
that upstream now has itself is dropped (its patch disappears). `take_upstream` in `cores.ini` lists files whose web
change is only a pointer that upstream keeps (for example `core/face/nonpareil-revision`).

New upstream source files are listed, not taken: a new `.c` file needs a line in `files.txt` (`tools/cores.py adopt` shows the
format) and an entry in the Makefile.

## Where the repositories are

`base` in `cores/cores.ini` (now `https://github.com/ericrechlin`; the repositories are `<base>/<core>.git`). To use a
local clone: `EMU42PLUS_REPO=/path/to/emu42plus` (the same for the others). `EMU_WEB_CORES_BASE` overrides the base for
one run. Fetched repositories are cached in `.cache/cores` (`EMU_WEB_CORES_CACHE`).

## The faceplates

The faceplates of all four programs are in one repository, `<base>/emuplus-faceplates.git`, and have one pin, `[faceplates]` in
`cores/cores.ini`. They are kept in the same way under `web/calculators/<emu>`: `cores/<core>/faces.txt` says which file is
taken from where, `cores/<core>/face-patches/` has the web changes, and `faces-own.txt` lists the files that exist only here.
The transparent canvas of the `.face` files is a rule in `tools/cores.py` and needs no patch.

    tools/cores.py status --faces          # what is new there (changes nothing)
    tools/cores.py update --faces --write  # to its main; or --to <commit>
    tools/copy-assets.sh                   # rebuild the catalogs; then docs/UPSTREAM.md, make check

A new faceplate folder is listed, not taken. A local clone: `EMUPLUS_FACEPLATES_REPO=/path/to/emuplus-faceplates`.
The update also refreshes the SHA-256 and the time of every changed file in `ASSET-NOTES.txt`.

## What is not handled here

The ROM list for the web is `tools/bundled-roms.json` and has no counterpart upstream.
