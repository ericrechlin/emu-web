#!/usr/bin/env python3
"""tools/cores.py on small made-up upstream repositories, four of cores and one of faceplates: adopt, verify, a clean update, a conflict that
stops the update, a conflict resolved once, a patch that upstream took over, and a file taken from upstream."""
import os, shutil, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CORES = ("emu28plus", "emu42plus", "emu48plus", "emu71plus")
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]


def run(cmd, cwd, env=None, expect=0):
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, env=env)
    if p.returncode != expect:
        raise SystemExit("FAIL %s -> %d (wanted %d)\n%s%s" % (" ".join(cmd), p.returncode, expect, p.stdout, p.stderr))
    return p.stdout + p.stderr


def commit(repo, files, message):
    for name, text in files.items():
        path = os.path.join(repo, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "w", newline="").write(text)
    run(GIT + ["add", "-A"], repo)
    run(GIT + ["commit", "-q", "-m", message], repo)
    return run(["git", "rev-parse", "HEAD"], repo).strip()


KML = "title b\r\n" + "".join("k%d\r\n" % i for i in range(1, 11))
BODY = "".join("line %d\r\n" % i for i in range(1, 41))
SDCARD = BODY
with tempfile.TemporaryDirectory() as t:
    proj = os.path.join(t, "proj")
    env = dict(os.environ, EMU_WEB_ROOT=proj, EMU_WEB_CORES_CACHE=os.path.join(t, "cache"))
    pins = {}
    for core in CORES:
        repo = os.path.join(t, "up", core)
        os.makedirs(repo)
        run(["git", "init", "-q", "-b", "main"], repo)
        pins[core] = commit(repo, {"ENGINE.C": BODY, "face/face.c": BODY, "FACEWIN.H": "plain\r\n", "NOTE": "revision 1\n"}, "one")
        env[core.upper() + "_REPO"] = repo
    # the faceplates of all four, each under its number; the other numbers' files have the same names
    faces = env["EMUPLUS_FACEPLATES_REPO"] = os.path.join(t, "up", "emuplus-faceplates")
    os.makedirs(faces)
    run(["git", "init", "-q", "-b", "main"], faces)

    def plates(size, kml):
        return {"adaptive/%s/x/%s" % (core[3:5], name): text for core in CORES for name, text in (
            ("a.face", "size %d\r\nbackground #7f7f7f\r\nkeys 1\r\n" % size), ("b.kml", kml))}

    faces_pin = commit(faces, plates(1, KML), "one")
    # the vendored trees as they are today: lower-case names, one web change in engine.c and one in NOTE
    ini = "[cores]\nbase = https://example.invalid/acct\n\n[faceplates]\ncommit = %s\n" % faces_pin
    for core in CORES:
        ini += "\n[%s]\ncommit = %s\n" % (core, pins[core])
        ini += "take_upstream = core/note\n"
        d = os.path.join(proj, "third_party", core, "core")
        os.makedirs(os.path.join(d, "face"))
        open(os.path.join(d, "engine.c"), "w", newline="").write(BODY.replace("line 20\r\n", "line 20 web\r\n"))
        open(os.path.join(d, "face", "face.c"), "w", newline="").write(BODY)
        open(os.path.join(d, "facewin.h"), "w", newline="").write("plain\r\n")
        open(os.path.join(d, "note"), "w", newline="").write("revision 1 web\n")
        # the faceplates: a.face has the transparent canvas rule, b.kml a real edit, catalog.json is only here
        fd = os.path.join(proj, "web", "calculators", core[:-4])
        os.makedirs(fd)
        open(os.path.join(fd, "a.face"), "w", newline="").write("size 1\r\nbackground #00000000\r\nkeys 1\r\n")
        open(os.path.join(fd, "b.kml"), "w", newline="").write(KML.replace("title b", "title b web"))
        open(os.path.join(fd, "catalog.json"), "w").write("[]")
        open(os.path.join(fd, "ASSET-NOTES.txt"), "w").write("1\n2\n3\n4\nold  2026-01-01T00:00:00Z  a.face\nold  2026-01-01T00:00:00Z  c.png\n")
    os.makedirs(os.path.join(proj, "cores"))
    open(os.path.join(proj, "cores", "cores.ini"), "w").write(ini)
    tool = [sys.executable, os.path.join(HERE, "cores.py")]
    # the mapping is by name without case; core/ is the vendored directory, the upstream files are at the top
    print(run(tool + ["adopt"], proj, env).strip().replace("\n", "; "))
    print(run(tool + ["adopt", "--faces"], proj, env).strip().replace("\n", "; "))
    assert not os.path.exists(os.path.join(proj, "cores/emu42plus/face-patches/a.face.patch")), "the canvas rule needs no patch"
    assert os.path.isfile(os.path.join(proj, "cores/emu42plus/face-patches/b.kml.patch"))
    assert "catalog.json" in open(os.path.join(proj, "cores/emu42plus/faces-own.txt")).read()
    assert "a.face\tadaptive/42/x/a.face\n" in open(os.path.join(proj, "cores/emu42plus/faces.txt")).read()
    run(tool + ["verify"], proj, env)
    run(tool + ["verify", "--upstream", "--offline"], proj, env)
    assert os.path.isfile(os.path.join(proj, "cores/emu42plus/patches/core__engine.c.patch"))
    assert not os.path.exists(os.path.join(proj, "cores/emu42plus/patches/core__facewin.h.patch"))

    # 1. upstream changes line 5 of engine.c and the face file: merges without a hand
    for core in CORES:
        repo = env[core.upper() + "_REPO"]
        commit(repo, {"ENGINE.C": BODY.replace("line 5\r\n", "line 5 up\r\n"), "face/face.c": BODY.replace("line 7\r\n", "line 7 up\r\n"),
                      "NOTE": "revision 2\n"}, "two")
    commit(faces, {**plates(2, KML + "author up\r\n"), "adaptive/42/new/n.kml": KML, "adaptive/48/new48/n.kml": KML}, "two")
    out = run(tool + ["status"], proj, env)
    assert "web-patched, merged cleanly: 1" in out and "CONFLICT" not in out, out
    run(tool + ["update"], proj, env)                      # a dry run changes nothing
    run(tool + ["verify", "--upstream", "--offline"], proj, env)
    out = run(tool + ["update", "--write"], proj, env)
    eng = open(os.path.join(proj, "third_party/emu42plus/core/engine.c"), newline="").read()
    fd = os.path.join(proj, "web/calculators/emu42")
    assert "size 1" in open(os.path.join(fd, "a.face")).read(), "the cores move without the faceplates"
    out = run(tool + ["update", "--faces", "--write"], proj, env)
    assert out.count("adaptive/42/new") == 1 and out.count("adaptive/48/new48") == 1, out
    notes = open(os.path.join(fd, "ASSET-NOTES.txt")).read().split("\n")
    assert not notes[4].startswith("old") and "2026-01-01" not in notes[4] and notes[5].startswith("old  2026-01-01"), notes
    run(tool + ["update", "--faces", "--core", "emu42plus"], proj, env, expect=1)
    assert "line 5 up" in eng and "line 20 web" in eng, "both changes must be in the merged file"
    assert open(os.path.join(fd, "a.face"), newline="").read() == "size 2\r\nbackground #00000000\r\nkeys 1\r\n", "canvas rule on the new face"
    assert open(os.path.join(fd, "b.kml"), newline="").read() == KML.replace("title b", "title b web") + "author up\r\n", "face edit and upstream change merged"
    assert open(os.path.join(proj, "third_party/emu42plus/core/face/face.c"), newline="").read().count("line 7 up") == 1
    assert open(os.path.join(proj, "third_party/emu71plus/core/note"), newline="").read() == "revision 2\n", "take_upstream"
    run(tool + ["verify", "--upstream", "--offline"], proj, env)
    assert not os.path.exists(os.path.join(proj, "cores/emu42plus/patches/core__note.patch")), "taken file keeps no patch"
    new_pin = run(["git", "rev-parse", "HEAD"], env["EMU42PLUS_REPO"]).strip()
    assert new_pin in open(os.path.join(proj, "cores/cores.ini")).read(), "pin moved"

    # 2. upstream and the web both change line 20: the update stops and writes nothing
    for core in CORES:
        commit(env[core.upper() + "_REPO"], {"ENGINE.C": BODY.replace("line 5\r\n", "line 5 up\r\n").replace("line 20\r\n", "line 20 up\r\n")}, "three")
    before = open(os.path.join(proj, "cores/cores.ini")).read()
    out = run(tool + ["update", "--write"], proj, env, expect=1)
    assert "CONFLICT in core/engine.c" in out and "Nothing was written" in out, out
    assert open(os.path.join(proj, "cores/cores.ini")).read() == before
    # 3. a person resolves it once; the next run takes that file
    keep = os.path.join(t, "cache", "conflicts", "emu42plus", "core", "engine.c")
    assert os.path.isfile(keep)
    for core in CORES:
        k = os.path.join(t, "cache", "conflicts", core, "core", "engine.c")
        open(k, "w", newline="").write(BODY.replace("line 5\r\n", "line 5 up\r\n").replace("line 20\r\n", "line 20 up web\r\n"))
    out = run(tool + ["update", "--write"], proj, env)
    assert "conflicts resolved by hand earlier" in out, out
    run(tool + ["verify", "--upstream", "--offline"], proj, env)
    # 4. upstream takes the web change over: the patch can go and does
    for core in CORES:
        commit(env[core.upper() + "_REPO"], {"ENGINE.C": BODY.replace("line 5\r\n", "line 5 up\r\n").replace("line 20\r\n", "line 20 up web\r\n")}, "four")
    out = run(tool + ["update", "--write"], proj, env)
    assert "web change now in upstream" in out, out
    assert not os.path.exists(os.path.join(proj, "cores/emu42plus/patches/core__engine.c.patch"))
    run(tool + ["verify", "--upstream", "--offline"], proj, env)
    # 4b. upstream renames a skin folder: the faceplate follows the file
    for core in CORES:
        folder = "adaptive/%s/x" % core[3:5]
        run(["git", "mv", folder, folder + "-new"], faces)
    run(GIT + ["commit", "-q", "-m", "rename"], faces)
    out = run(tool + ["update", "--faces", "--write"], proj, env)
    assert "moved upstream" in out, out
    assert "adaptive/42/x-new/a.face" in open(os.path.join(proj, "cores/emu42plus/faces.txt")).read()
    run(tool + ["verify", "--upstream", "--offline"], proj, env)
    # 5. a damaged tree is caught offline
    open(os.path.join(proj, "third_party/emu42plus/core/stray.c"), "w").write("x")
    out = run(tool + ["verify"], proj, env, expect=1)
    assert "not in files.txt" in out, out
print("PASS tools/cores.py: adopt, faceplates, verify, clean merge, conflict stop, hand resolution, upstreamed patch, take_upstream")
