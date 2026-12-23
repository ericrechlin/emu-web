# Releasing emu-web

Every release is cut from a commit on `main`, so `main` always contains the
latest published version and new work never starts from an older one.

1. Merge the release work into `main` (fast-forward or merge commit).
2. Check out that commit of `main` in a clean tree. `tools/package-release.sh`
   refuses a dirty tree and, unless `EMU_WEB_ALLOW_UNMERGED=1` is set for a
   throwaway test package, a commit that is not on `origin/main`.
3. Install the bundled ROMs (`tools/fetch-bundled-roms.py`, see
   [BUNDLED-ROMS.md](BUNDLED-ROMS.md)) and build with the pinned Emscripten
   (`docs/UPSTREAM.md`): `make all`.
4. Run the checks: `make check` for the tiers `static`, `smoke` and `browser`, the last
   with `LIFE_DIR=... REVERSI=...` (the files two HP-71B checks need: [TESTING.md](TESTING.md)).
   NOT COMPLETE is not a pass.
5. Package: `tools/package-release.sh VERSION /absolute/output/directory`, then
   the Lite pages: `python3 lite/pack.py --output build/lite` and
   `python3 tools/package-lite.py VERSION /absolute/output/directory build/lite`.
   Every file in the ZIPs has the date and time of its own last change
   (`tools/release_times.py`), so packaging a commit twice gives the same bytes.
   Then check the package itself, as users run it:
   `make check TIER=release PACKAGE=/absolute/output/directory/emu-web-VERSION.zip`, and
   `make check TIER=lite LITE_PACKAGE=build/lite`.
6. Tag the same commit `vVERSION` and publish the files the
   packager wrote, including `SHA256SUMS` and `SOURCE-COMMIT`.
7. Confirm: `git merge-base --is-ancestor vVERSION origin/main`
   succeeds, and `SOURCE-COMMIT` equals the tagged commit.
