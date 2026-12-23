#!/usr/bin/env python3
"""The four Windows cores (Emu28+, Emu42+, Emu48+, Emu71+) and their faceplates as emu-web takes them.

third_party/emu*plus/core is the pinned upstream commit, file by file, plus the
web changes kept as patch files. This script keeps the three in step:

  tools/cores.py verify            offline: lists, patches and trees agree (static check)
  tools/cores.py verify --upstream also rebuild every tree from the pinned commits and compare
  tools/cores.py status [--to REF] what is new upstream since the pins, and how the web changes would merge
  tools/cores.py update [--to REF] [--core emu42plus ...] [--write]
                                   move the pins (default REF: main) and merge the web changes in;
                                   without --write nothing is changed
  tools/cores.py status --faces, update --faces [--to REF] [--write]
                                   the same for the faceplates of all four, which have one pin of their own
  tools/cores.py pins              "<core> <commit>" lines, for tools/vendor-sources.sh

Where the repositories are (one setting): cores/cores.ini, "base". A core can be
read from a local clone instead: EMU42PLUS_REPO=/path/to/emu42plus (same for the
others, and EMUPLUS_FACEPLATES_REPO), or the base can be overridden for one run with EMU_WEB_CORES_BASE.
Fetched repositories are cached in $EMU_WEB_CORES_CACHE (default .cache/cores).

cores/<core>/files.txt     vendored path <TAB> path in the upstream repository, one line per file
cores/<core>/patches/*.patch  the web changes: one `git diff` per file, against the pinned commit
cores/<core>/faces.txt, face-patches/  the same for web/calculators, from the faceplates repository

An update merges each patched file with `git merge-file` (the pinned commit is the
base, the patched file ours, the new upstream file theirs). A conflict stops the
update before anything is written and names the files. GPL-2.0-or-later.
"""
import argparse, configparser, hashlib, os, re, shutil, subprocess, sys, tempfile, time

ROOT = os.environ.get("EMU_WEB_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONF = os.path.join(ROOT, "cores", "cores.ini")
MANIFEST = os.path.join(ROOT, "third_party", "VENDOR-MANIFEST.txt")
CORES = ("emu28plus", "emu42plus", "emu48plus", "emu71plus")


def canvas_rule(path, data):
    """Faceplate rule: the web page draws the face on a transparent canvas."""
    if data is not None and path.lower().endswith(".face"):
        return re.sub(rb"(?m)^background #7f7f7f(\r?)$", rb"background #00000000\1", data)
    return data


# The same machinery serves two lists: the sources of the cores (files.txt, patches/) and the faceplates
# (faces.txt, face-patches/, with the canvas rule applied to what upstream has).
SECTIONS = {
    "core": dict(files="files.txt", patches="patches", tf=None),
    "faces": dict(files="faces.txt", patches="face-patches", tf=canvas_rule),
}
SEC = SECTIONS["core"]


def use(name):
    global SEC
    SEC = SECTIONS[name]


def root_of(core):
    if SEC is SECTIONS["faces"]:
        return os.path.join(ROOT, "web", "calculators", core[:-4])
    return vendored_dir(core)


def die(message):
    print("cores: " + message, file=sys.stderr)
    sys.exit(1)


def load_conf():
    cp = configparser.ConfigParser(interpolation=None)
    if not cp.read(CONF):
        die("missing " + CONF)
    return cp


# The faceplates of all four are in one repository, in <set>/<number>/ (adaptive/48/50g/...).
FACES_REPO = "emuplus-faceplates"


def section_of(core):
    return "faceplates" if SEC is SECTIONS["faces"] else core


def repo_name(core):
    return FACES_REPO if SEC is SECTIONS["faces"] else core


def env_name(core):
    return repo_name(core).upper().replace("-", "_")


def pin_of(cp, core):
    return cp[section_of(core)]["commit"]


def family_of(path):
    """What a moved file keeps: the folder at the top, and in the faceplates repository the calculators' number too."""
    return path.split("/")[:2 if SEC is SECTIONS["faces"] else 1]


def vendored_dir(core):
    return os.path.join(ROOT, "third_party", core)


def core_dir(core):
    return os.path.join(ROOT, "cores", core)


def git(repo, *args, check=True):
    p = subprocess.run(["git", "-C", repo, *args], capture_output=True)
    if check and p.returncode:
        die("git %s failed in %s: %s" % (" ".join(args), repo, p.stderr.decode(errors="replace").strip()))
    return p


# ---- where the upstream repository is -------------------------------------

_FETCHED = set()


def upstream(cp, core, fetch=True):
    """Path of a repository that has the core's history (a local clone, or the cached one)."""
    local = os.environ.get(env_name(core) + "_REPO")
    if local:
        return local
    base = os.environ.get("EMU_WEB_CORES_BASE", cp["cores"]["base"]).rstrip("/")
    cache = os.environ.get("EMU_WEB_CORES_CACHE", os.path.join(ROOT, ".cache", "cores"))
    name = repo_name(core)
    repo = os.path.join(cache, name + ".git")
    url = "%s/%s.git" % (base, name)
    if not os.path.isdir(repo):
        if not fetch:
            die("no cached copy of %s (run tools/cores.py status to fetch it)" % name)
        os.makedirs(cache, exist_ok=True)
        subprocess.run(["git", "clone", "--quiet", "--bare", url, repo], check=True)
    elif fetch and name not in _FETCHED:
        subprocess.run(["git", "-C", repo, "fetch", "--quiet", url, "+refs/heads/*:refs/heads/*"], check=True)
    _FETCHED.add(name)
    return repo


def resolve(repo, ref):
    p = git(repo, "rev-parse", "--verify", "--quiet", ref + "^{commit}", check=False)
    if p.returncode:
        die("%s has no commit %s" % (repo, ref))
    return p.stdout.decode().strip()


def show(repo, commit, path):
    p = git(repo, "show", "%s:%s" % (commit, path), check=False)
    if p.returncode:
        return None
    return SEC["tf"](path, p.stdout) if SEC["tf"] else p.stdout


# ---- the lists and patches ------------------------------------------------

def read_files(core):
    out = []
    if not os.path.exists(os.path.join(core_dir(core), SEC["files"])):
        return out
    with open(os.path.join(core_dir(core), SEC["files"]), encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\n")
            if line and not line.startswith("#"):
                v, u = line.split("\t")
                out.append((v, u))
    return out


def read_own(core):
    """Faceplate files that exist only here (catalogs, notes, a key map the repositories do not have)."""
    path = os.path.join(core_dir(core), "faces-own.txt")
    if SEC is not SECTIONS["faces"] or not os.path.exists(path):
        return set()
    return {l.rstrip("\n") for l in open(path, encoding="utf-8") if l.strip() and not l.startswith("#")}


def write_files(core, pairs):
    with open(os.path.join(core_dir(core), SEC["files"]), "w", encoding="utf-8", newline="\n") as f:
        f.write("# vendored path (under %s)\\tpath in the upstream repository\n" % os.path.relpath(root_of(core), ROOT))
        for v, u in sorted(pairs):
            f.write("%s\t%s\n" % (v, u))


def patch_name(vpath):
    return vpath.replace("/", "__") + ".patch"


def read_patches(core):
    d = os.path.join(core_dir(core), SEC["patches"])
    out = {}
    if os.path.isdir(d):
        for n in sorted(os.listdir(d)):
            if n.endswith(".patch"):
                out[n[:-6].replace("__", "/")] = os.path.join(d, n)
    return out


def make_patch(vpath, base, ours):
    """git diff of base -> ours for one file, as bytes ('' when they are equal)."""
    with tempfile.TemporaryDirectory() as t:
        os.makedirs(os.path.join(t, "a", os.path.dirname(vpath)))
        os.makedirs(os.path.join(t, "b", os.path.dirname(vpath)))
        open(os.path.join(t, "a", vpath), "wb").write(base)
        open(os.path.join(t, "b", vpath), "wb").write(ours)
        p = subprocess.run(["git", "diff", "--no-index", "--binary", "--no-color", "a/" + vpath, "b/" + vpath],
                           cwd=t, capture_output=True)
        # git names the files oddly with --no-index; write the usual a/ and b/ names
        out = []
        for line in p.stdout.split(b"\n"):
            if line.startswith(b"diff --git "):
                line = b"diff --git a/" + vpath.encode() + b" b/" + vpath.encode()
            elif line.startswith(b"--- ") and not out[-1:] == [b"@@"] and b"@@" not in b"".join(out[-1:]):
                line = b"--- a/" + vpath.encode()
            elif line.startswith(b"+++ ") and out and out[-1].startswith(b"--- a/"):
                line = b"+++ b/" + vpath.encode()
            out.append(line)
        return b"\n".join(out)


def apply_patch(patch_file, target_root):
    p = subprocess.run(["git", "apply", "--unsafe-paths", "--whitespace=nowarn", "-p1", "--directory=" + target_root,
                        patch_file], capture_output=True)
    if p.returncode:
        die("the patch %s does not apply: %s" % (patch_file, p.stderr.decode(errors="replace").strip()))


def materialize(cp, core, repo, commit, dest):
    """The vendored tree of `core` at `commit` with the web patches applied, written to dest."""
    pairs = read_files(core)
    for v, u in pairs:
        data = show(repo, commit, u)
        if data is None:
            die("%s: %s is not in commit %s" % (core, u, commit[:12]))
        path = os.path.join(dest, v)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "wb").write(data)
    for v, pf in read_patches(core).items():
        apply_patch(pf, dest)


def tree_files(root):
    out = []
    for dp, _, fs in os.walk(root):
        for f in fs:
            out.append(os.path.relpath(os.path.join(dp, f), root).replace(os.sep, "/"))
    return sorted(out)


def tree_digest(root):
    """The digest tools/vendor-sources.sh records: sha256 of the sorted per-file sha256sum lines."""
    lines = []
    for rel in sorted(tree_files(root), key=lambda s: s.encode()):
        lines.append("%s  ./%s\n" % (hashlib.sha256(open(os.path.join(root, rel), "rb").read()).hexdigest(), rel))
    return hashlib.sha256("".join(lines).encode()).hexdigest()


# ---- commands -------------------------------------------------------------

def cmd_pins(cp, args):
    for core in CORES:
        print(core, pin_of(cp, core))      # the faceplates' pin is not one of a tree under third_party


def cmd_verify(cp, args):
    bad = 0
    for section in SECTIONS:
        use(section)
        bad += verify_section(cp, args)
    sys.exit(1 if bad else 0)


def verify_section(cp, args):
    bad = 0
    for core in CORES:
        vd = root_of(core)
        listed = {v for v, _ in read_files(core)}
        have = set(tree_files(vd))
        for v in sorted(listed - have):
            print("%s: listed but missing: %s" % (core, v)); bad += 1
        for v in sorted(have - listed - read_own(core)):
            print("%s: in the tree but not in %s: %s" % (core, SEC["files"], v)); bad += 1
        for v in read_patches(core):
            if v not in have:
                print("%s: a patch for a file that is not in the tree: %s" % (core, v)); bad += 1
        if args.upstream:
            repo = upstream(cp, core, fetch=not args.offline)
            with tempfile.TemporaryDirectory() as t:
                materialize(cp, core, repo, pin_of(cp, core), t)
                mine = {v for v in have if v in set(tree_files(t))} if SEC is SECTIONS["faces"] else None
                same = all(open(os.path.join(t, v), "rb").read() == open(os.path.join(vd, v), "rb").read() for v in mine) \
                    if mine is not None else tree_digest(t) == tree_digest(vd)
                if not same:
                    for v in sorted(have & set(tree_files(t))):
                        if open(os.path.join(t, v), "rb").read() != open(os.path.join(vd, v), "rb").read():
                            print("%s: differs from pin + patches: %s" % (core, v))
                    bad += 1
                else:
                    print("%s %s: equal to commit %s plus %d patches" % (core, "faces" if SEC is SECTIONS["faces"] else "sources", pin_of(cp, core)[:9], len(read_patches(core))))
        else:
            print("%s %s: %d files, %d patches, lists agree with the tree" % (core, "faces" if SEC is SECTIONS["faces"] else "sources", len(listed), len(read_patches(core))))
    return bad


def take_upstream(cp, core):
    return {x.strip() for x in cp[core].get("take_upstream", "").split(",") if x.strip()}


def conflict_dir(core):
    return os.path.join(os.environ.get("EMU_WEB_CORES_CACHE", os.path.join(ROOT, ".cache", "cores")), "conflicts", core)


_LISTING = {}


def new_listing(repo, commit):
    key = (repo, commit)
    if key not in _LISTING:
        d = {}
        for q in git(repo, "ls-tree", "-r", "--name-only", commit).stdout.decode().split("\n"):
            if q: d.setdefault(os.path.basename(q).lower(), []).append(q)
        _LISTING[key] = d
    return _LISTING[key]


def merge_core(cp, core, repo, new):
    """Plan the move of `core` to commit `new`. Returns (files {vpath: bytes}, report dict)."""
    old = pin_of(cp, core)
    # The pinned commit is normally in `repo`. After a repository moved and its history was rewritten it is not:
    # <CORE>_BASE_REPO names a repository that still has it (used for that one update).
    base_repo = os.environ.get(env_name(core) + "_BASE_REPO") or repo
    pairs = read_files(core)
    patches = read_patches(core)
    vd = root_of(core)
    renames = {}
    out, rep = {}, dict(same=0, took=0, resolved=[], clean=[], redundant=[], conflict=[], gone=[], renamed=[])
    for v, u in pairs:
        theirs = show(repo, new, u)
        if theirs is None:
            # moved upstream (a skin folder renamed): the same file name, in the same folder family, once
            now = new_listing(repo, new)
            same = [q for q in now.get(os.path.basename(u).lower(), []) if family_of(q) == family_of(u)]
            near = [q for q in same if os.path.basename(os.path.dirname(q)).split("-")[0] == os.path.basename(os.path.dirname(u)).split("-")[0]]
            pick = near if len(near) == 1 else (same if len(same) == 1 else [])
            if pick:
                rep["renamed"].append((u, pick[0])); theirs = show(repo, new, pick[0])
                renames[v] = pick[0]
        base = show(base_repo, old, u)
        ours = open(os.path.join(vd, v), "rb").read()
        if theirs is None:
            rep["gone"].append((v, u)); out[v] = ours; continue
        if v not in patches:
            if theirs == base: rep["same"] += 1
            else: rep["took"] += 1
            out[v] = theirs; continue
        if v in take_upstream(cp, core):
            out[v] = theirs; rep["took"] += 1; continue
        if theirs == base:
            out[v] = ours; rep["same"] += 1; continue
        if theirs == ours:
            out[v] = theirs; rep["redundant"].append(v); continue
        if base is None:
            die("%s: %s is not in the pinned commit %s (set %s_BASE_REPO if the repository was rewritten)" % (core, u, old[:9], env_name(core)))
        with tempfile.TemporaryDirectory() as t:
            for n, b in (("ours", ours), ("base", base), ("theirs", theirs)):
                open(os.path.join(t, n), "wb").write(b)
            p = subprocess.run(["git", "merge-file", "-p", "--diff3", os.path.join(t, "ours"), os.path.join(t, "base"),
                                os.path.join(t, "theirs")], capture_output=True)
        if p.returncode == 0:
            out[v] = p.stdout; rep["clean"].append(v)
            continue
        # a person resolves a conflict once, in the file kept here, and runs the update again
        keep = os.path.join(conflict_dir(core), v)
        if os.path.exists(keep) and b"<<<<<<<" not in open(keep, "rb").read():
            out[v] = open(keep, "rb").read(); rep["resolved"].append(v)
            continue
        os.makedirs(os.path.dirname(keep), exist_ok=True)
        open(keep, "wb").write(p.stdout)
        out[v] = p.stdout; rep["conflict"].append((v, p.returncode))
    # files the new upstream added next to the listed ones
    listed_up = {u for _, u in pairs}
    dirs = {os.path.dirname(u) for u in listed_up}
    ls = git(repo, "ls-tree", "-r", "--name-only", new).stdout.decode().split("\n")
    was = set(git(base_repo, "ls-tree", "-r", "--name-only", old).stdout.decode().split("\n"))
    if SEC is SECTIONS["faces"]:
        # new faceplate folders upstream; adding one is a decision, not a merge
        number = core[3:5]
        old_dirs = {os.path.dirname(p) for p in was}
        rep["new_files"] = sorted({os.path.dirname(p) for p in ls if p.split("/")[1:2] == [number]
                                   and p.lower().endswith(".kml") and os.path.dirname(p) not in old_dirs})
    else:
        rep["new_files"] = sorted(p for p in ls if p and p not in was and os.path.dirname(p) in dirs
                                  and p.lower().endswith((".c", ".h", ".cpp")))
    rep["new_pairs"] = renames
    return out, rep


def describe(core, old, new, rep, repo):
    n = git(repo, "rev-list", "--count", "%s..%s" % (old, new), check=False).stdout.decode().strip() or "?"
    print("%s: %s -> %s (%s commits)" % (core, old[:9], new[:9], n))
    print("   files taken as they are: %d (unchanged: %d)" % (rep["took"], rep["same"]))
    print("   web-patched, merged cleanly: %d  %s" % (len(rep["clean"]), " ".join(rep["clean"])))
    if rep["redundant"]:
        print("   web change now in upstream, patch can go: %s" % " ".join(rep["redundant"]))
    if rep["resolved"]:
        print("   conflicts resolved by hand earlier: %s" % " ".join(rep["resolved"]))
    for v, k in rep["conflict"]:
        print("   CONFLICT in %s (%d hunks): edit %s and run the update again" % (v, k, os.path.join(conflict_dir(core), v)))
    for u, q in rep["renamed"][:3]:
        print("   moved upstream: %s -> %s%s" % (u, q, "  (and %d more)" % (len(rep["renamed"]) - 3) if len(rep["renamed"]) > 3 and (u, q) == rep["renamed"][2] else ""))
    for v, u in rep["gone"]:
        print("   GONE upstream: %s (%s)" % (v, u))
    if rep["new_files"]:
        print("   %s new upstream, next to the listed ones (not taken; add to %s%s if the web needs them):" % (
            "faceplate folders" if SEC is SECTIONS["faces"] else "source files", SEC["files"],
            "" if SEC is SECTIONS["faces"] else " and the Makefile"))
        for p in rep["new_files"]:
            print("      " + p)


def write_core(cp, core, repo, new, files, rep=None):
    vd = root_of(core)
    changed = []
    for v, data in files.items():
        path = os.path.join(vd, v)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if not os.path.exists(path) or open(path, "rb").read() != data:
            changed.append(v)
            open(path, "wb").write(data)
    pdir = os.path.join(core_dir(core), SEC["patches"])
    shutil.rmtree(pdir, ignore_errors=True)
    os.makedirs(pdir)
    n = 0
    pairs = read_files(core)
    moved = (rep or {}).get("new_pairs") or {}
    if moved:
        pairs = [(v, moved.get(v, u)) for v, u in pairs]
        write_files(core, pairs)
    for v, u in pairs:
        base = show(repo, new, u)
        if base is not None and base != files[v]:
            open(os.path.join(pdir, patch_name(v)), "wb").write(make_patch(v, base, files[v]))
            n += 1
    if SEC is SECTIONS["faces"]:
        note_changes(core, repo, new, {v: u for v, u in pairs if v in changed})
    cp[section_of(core)]["commit"] = new
    return n


def note_changes(core, repo, new, changed):
    """ASSET-NOTES.txt has the SHA-256 and the time of the last change at the source for faceplate files.
    changed: {file here: path in the repository} of the files whose bytes this update changed."""
    path = os.path.join(root_of(core), "ASSET-NOTES.txt")
    if not changed or not os.path.exists(path):
        return
    lines = open(path, encoding="utf-8").read().split("\n")
    for n, line in enumerate(lines[4:], 4):
        name = line.split("  ", 2)[-1]
        if name in changed:
            digest = hashlib.sha256(open(os.path.join(root_of(core), name), "rb").read()).hexdigest()
            when = int(git(repo, "log", "-1", "--format=%ct", new, "--", changed[name]).stdout)
            lines[n] = "%s  %s  %s" % (digest, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(when)), name)
    open(path, "w", encoding="utf-8", newline="\n").write("\n".join(lines))


def save_conf(cp):
    with open(CONF, "w", encoding="utf-8", newline="\n") as f:
        f.write(CONF_HEADER)
        cp.write(f)


CONF_HEADER = ("# Where emu-web takes the four Windows cores and their faceplates from, and which commit of each.\n"
               "# See tools/cores.py. `base` is the one place that names the account; the repositories are\n"
               "# <base>/<core>.git, and <base>/%s.git for [faceplates].\n" % FACES_REPO)


def rewrite_manifest(cp):
    if not os.path.exists(MANIFEST):
        return
    """Re-record the digests of the four trees in third_party/VENDOR-MANIFEST.txt."""
    lines = open(MANIFEST, encoding="utf-8").read().split("\n")
    out = []
    for line in lines:
        parts = line.split(" ")
        if len(parts) > 2 and parts[0] == "plus" and parts[1] in CORES:
            core = parts[1]
            line = "plus %s %s # imported from %s with the web changes (docs/UPSTREAM.md)" % (
                core, tree_digest(vendored_dir(core)), pin_of(cp, core))
        out.append(line)
    open(MANIFEST, "w", encoding="utf-8", newline="\n").write("\n".join(out))


def cmd_update(cp, args, status=False):
    if args.faces and args.core:
        die("the faceplates of all four cores have one pin: --faces goes without --core")
    section = "faces" if args.faces else "core"
    plan = {}
    bad = 0
    use(section)
    for core in args.core or CORES:
        repo = upstream(cp, core)
        new = resolve(repo, args.to or "main")
        files, rep = merge_core(cp, core, repo, new)
        describe(core + (" faceplates" if args.faces else ""), pin_of(cp, core), new, rep, repo)
        plan[(section, core)] = (repo, new, files, rep)
        bad += len(rep["conflict"]) + len(rep["gone"])
    if status:
        sys.exit(1 if bad else 0)
    if bad:
        print("\nNothing was written: resolve the conflicts above first (move the pin with --to to a nearer commit, or fix upstream).")
        sys.exit(1)
    if not args.write:
        print("\nDry run: nothing written. Add --write to apply.")
        return
    for (section, core), (repo, new, files, rep) in plan.items():
        use(section)
        n = write_core(cp, core, repo, new, files, rep)
        print("%s %s: written, %d patch files" % (core, section, n))
    save_conf(cp)
    if not args.faces:
        rewrite_manifest(cp)
    print("\nNow: %s, update docs/UPSTREAM.md, make check." % (
        "tools/copy-assets.sh (rebuilds the catalogs)" if args.faces else "tools/vendor-sources.sh (verifies the manifest)"))


def cmd_adopt_faces(cp, args):
    """One time: list which upstream file each faceplate file is, and write the patches for the ones that differ."""
    import difflib
    use("faces")
    for core in CORES:
        repo = upstream(cp, core, fetch=False)
        pin = pin_of(cp, core)
        up = [q for q in git(repo, "ls-tree", "-r", "--name-only", pin).stdout.decode().split("\n") if q.split("/")[1:2] == [core[3:5]]]
        by = {}
        for q in up:
            if q:
                by.setdefault(os.path.basename(q).lower(), []).append(q)
        wd = root_of(core)
        pairs, own, patches = [], [], {}
        for v in tree_files(wd):
            ours = open(os.path.join(wd, v), "rb").read()
            best = None
            for q in sorted(by.get(os.path.basename(v).lower(), [])):
                base = show(repo, pin, q)
                if base == ours:
                    best = (0, q, base); break
                a = base.decode("latin-1").split("\n"); b = ours.decode("latin-1").split("\n")
                d = sum(1 for l in difflib.unified_diff(a, b, lineterm="", n=0) if l[:1] in "+-" and l[:3] not in ("+++", "---"))
                if best is None or d < best[0]:
                    best = (d, q, base)
            binary = v.lower().endswith((".png", ".bmp", ".ico", ".ttf", ".gif", ".rom", ".jpg"))
            if best is None or (best[0] and binary):
                own.append(v); continue
            pairs.append((v, best[1]))
            if best[0]:
                patches[v] = make_patch(v, best[2], ours)
        os.makedirs(core_dir(core), exist_ok=True)
        write_files(core, pairs)
        with open(os.path.join(core_dir(core), "faces-own.txt"), "w", encoding="utf-8", newline="\n") as f:
            f.write("# faceplate files that exist only in emu-web (catalogs, notes, key maps the repositories do not have)\n")
            f.write("".join(v + "\n" for v in sorted(own)))
        pdir = os.path.join(core_dir(core), SEC["patches"])
        shutil.rmtree(pdir, ignore_errors=True)
        os.makedirs(pdir)
        for v, data in patches.items():
            open(os.path.join(pdir, patch_name(v)), "wb").write(data)
        print("%s faces: %d files from the repository, %d patches, %d only here" % (core, len(pairs), len(patches), len(own)))
    use("core")


def cmd_adopt(cp, args):
    if args.faces:
        return cmd_adopt_faces(cp, args)
    """One time: write files.txt and the patches from the trees that are vendored now and their pinned commits."""
    for core in CORES:
        repo = upstream(cp, core, fetch=False)
        pin = pin_of(cp, core)
        up = {p.lower(): p for p in git(repo, "ls-tree", "-r", "--name-only", pin).stdout.decode().split("\n") if p}
        vd = root_of(core)
        pairs = []
        for v in tree_files(vd):
            u = up.get((v[5:] if v.startswith("core/") else v).lower()) or up.get(v.lower())
            if u is None:
                die("%s: %s has no counterpart in %s" % (core, v, pin[:9]))
            pairs.append((v, u))
        os.makedirs(core_dir(core), exist_ok=True)
        write_files(core, pairs)
        pdir = os.path.join(core_dir(core), SEC["patches"])
        shutil.rmtree(pdir, ignore_errors=True)
        os.makedirs(pdir)
        n = 0
        for v, u in pairs:
            base, ours = show(repo, pin, u), open(os.path.join(vd, v), "rb").read()
            if base != ours:
                open(os.path.join(pdir, patch_name(v)), "wb").write(make_patch(v, base, ours)); n += 1
        print("%s: %d files, %d patches" % (core, len(pairs), n))


def cmd_repatch(cp, args):
    """After editing a vendored file by hand: write the patch files again from the trees and the pinned commits."""
    for core in ([args.core] if args.core else CORES):
        repo = upstream(cp, core, fetch=False)
        pin = pin_of(cp, core)
        vd = root_of(core)
        pdir = os.path.join(core_dir(core), SEC["patches"])
        shutil.rmtree(pdir, ignore_errors=True)
        os.makedirs(pdir)
        n = 0
        for v, u in read_files(core):
            base, ours = show(repo, pin, u), open(os.path.join(vd, v), "rb").read()
            if base != ours:
                open(os.path.join(pdir, patch_name(v)), "wb").write(make_patch(v, base, ours)); n += 1
        print("%s: %d patches" % (core, n))


def cmd_add(cp, args):
    """Take one more upstream file at the pinned commit (a source file that is new upstream)."""
    core = args.core
    repo = upstream(cp, core, fetch=False)
    data = show(repo, pin_of(cp, core), args.path)
    if data is None:
        die("%s is not in %s at the pinned commit" % (args.path, core))
    v = args.as_ or ("core/" + args.path)
    pairs = read_files(core)
    if any(x == v for x, _ in pairs):
        die(v + " is already listed")
    path = os.path.join(root_of(core), v)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "wb").write(data)
    write_files(core, pairs + [(v, args.path)])
    print("%s: added %s as %s; run tools/vendor-sources.sh --update to record the digest" % (core, args.path, v))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("pins")
    ad = sub.add_parser("adopt")
    ad.add_argument("--faces", action="store_true")
    r = sub.add_parser("repatch")
    r.add_argument("--core", choices=CORES)
    a = sub.add_parser("add")
    a.add_argument("core", choices=CORES)
    a.add_argument("path", help="path in the upstream repository")
    a.add_argument("--as", dest="as_", help="path under third_party/<core> (default core/<path>)")
    v = sub.add_parser("verify")
    v.add_argument("--upstream", action="store_true")
    v.add_argument("--offline", action="store_true", help="with --upstream: use the cached repositories without fetching")
    for name in ("status", "update"):
        s = sub.add_parser(name)
        s.add_argument("--to", help="commit or branch to move to (default: the upstream main branch)")
        s.add_argument("--core", action="append", choices=CORES)
        s.add_argument("--faces", action="store_true", help="the faceplates instead of the cores")
        if name == "update":
            s.add_argument("--write", action="store_true")
    args = ap.parse_args()
    cp = load_conf()
    if args.cmd == "pins": cmd_pins(cp, args)
    elif args.cmd == "adopt": cmd_adopt(cp, args)
    elif args.cmd == "add": cmd_add(cp, args)
    elif args.cmd == "repatch": cmd_repatch(cp, args)
    elif args.cmd == "verify": cmd_verify(cp, args)
    elif args.cmd == "status": cmd_update(cp, args, status=True)
    else: cmd_update(cp, args)


if __name__ == "__main__":
    main()
