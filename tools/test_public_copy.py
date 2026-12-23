#!/usr/bin/env python3
"""Reject internal tracking references in public documentation and app copy."""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = re.compile(
    r"\b(?:issues?|items?)[ \t-]+#?\d+\b|/issues/\d+\b"
    r"|(?<![\w/#&])#\d{2,}\b|(?<![\w/])\d+\.\d+ feedback\b|\bfeedback (?:tracker|round)\b"
    r"|\b(?:reviewer|author)['’]s (?:requests?|feedback|reviews?)\b"
    r"|\bworker (?:branch|commit|review)\b",
    re.IGNORECASE,
)
COMMENTS = re.compile(r"<!--[\s\S]*?-->")
# Match strings before comments so URLs and comment-like text in labels are scanned.
STRINGS = r'''"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*' '''
SOURCE_COMMENTS = r"/\*[\s\S]*?\*/|//[^\n]*"
JS_REGEX = r"(?:[=(,:!?&|>;]\s*|\breturn\s+)/(?![*/])(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\[\n])+/[dgimsuvy]*"
CODE_TOKEN = re.compile(f"{SOURCE_COMMENTS}|{STRINGS.rstrip()}")
JS_TOKEN = re.compile(f"{SOURCE_COMMENTS}|{JS_REGEX}|{STRINGS.rstrip()}|[\x60{{}}]")
TEMPLATE_TOKEN = re.compile(r"\\[\s\S]|\$\{|\x60")
PUBLIC_ASSETS = {
    ".css", ".html", ".js", ".json", ".kml", ".kmi", ".md", ".svg", ".txt", ".xml",
}


def public_files():
    yield ROOT / "README.md"
    yield from (ROOT / "docs").glob("*.md")
    yield from (p for p in (ROOT / "web").rglob("*") if p.suffix.lower() in PUBLIC_ASSETS)
    yield from (p for p in (ROOT / "release").iterdir() if p.is_file())
    for folder in ("shim", "targets"):
        yield from (p for p in (ROOT / folder).rglob("*") if p.suffix in {".c", ".h"})
    # These generators contain the templates for the shipped asset notes.
    yield ROOT / "tools/copy-assets.sh"
    yield ROOT / "tools/serve.py"
    yield ROOT / "tools/stamp-release.py"
    yield ROOT / "tools/package-release.sh"


def javascript_strings(source, start=0, interpolation=False):
    """Read strings and template text, including nested template expressions."""
    depth = int(interpolation)
    while token := JS_TOKEN.search(source, start):
        value = token[0]
        start = token.end()
        if value[0] in ('"', "'"):
            yield token.start(), value[1:-1]
        elif value == chr(96):
            start = yield from template_strings(source, start)
        elif interpolation and value == "{":
            depth += 1
        elif interpolation and value == "}":
            depth -= 1
            if depth == 0:
                return start
    return len(source)


def template_strings(source, start):
    segment = start
    while token := TEMPLATE_TOKEN.search(source, start):
        start = token.end()
        if token[0] == chr(96):
            yield segment, source[segment:token.start()]
            return start
        if token[0] == "${":
            yield segment, source[segment:token.start()]
            start = yield from javascript_strings(source, start, interpolation=True)
            segment = start
    return len(source)


def visible_text(path, source):
    suffix = path.suffix.lower()
    if suffix == ".js":
        for offset, value in javascript_strings(source):
            yield source.count("\n", 0, offset) + 1, value
        return
    if suffix in {".c", ".h", ".css"}:
        for token in CODE_TOKEN.finditer(source):
            if token[0].startswith(('"', "'")):
                yield source.count("\n", 0, token.start()) + 1, token[0][1:-1]
        return

    source = COMMENTS.sub(lambda match: "\n" * match[0].count("\n"), source)
    for number, line in enumerate(source.splitlines(), 1):
        if suffix in {".kml", ".kmi"}:
            if line.lstrip().startswith(("#", ";")):
                continue
            # MenuItem numbers and key mappings are KML instructions.
            line = " ".join(match[1] for match in re.finditer(r'"([^"]*)"|#.*', line)
                            if match[1] is not None)
        elif suffix == ".svg":
            labels = re.findall(r'(?:aria-label|title)="([^"]*)"', line)
            line = " ".join([re.sub(r"<[^>]+>", "", line), *labels])
        elif suffix in {".sh", ".py", ".ps1"} and line.lstrip().startswith("#"):
            continue
        yield number, line


# Anything in the source ZIP: local machine paths and development-process
# vocabulary that must not be in it.
LOCAL_PATHS = re.compile(
    r"/tmp/clau" r"de-|/home/[a-z][a-z0-9_-]*/|operator" r"-tmp|review-issue|coordina" r"tor-audit",
    re.IGNORECASE)
# Upstream code says "worker" for threads, so vendored trees get the path check only.
PROCESS_WORDS = re.compile(
    r"\bthis worker\b|\b(?:worker|coordinator) (?:pane|round|branch|review)\b",
    re.IGNORECASE)
GUARD_FILES = {"tools/test_public_copy.py"}


def source_archive_failures():
    """Check every tracked text file the source ZIP ships (tools/archive-release.py)."""
    listed = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z"], capture_output=True)
    if listed.returncode:
        return []  # not a Git checkout (an unpacked source ZIP): nothing to compare
    failures = []
    for name in filter(None, listed.stdout.decode().split("\0")):
        if name in GUARD_FILES:
            continue
        vendored = name.startswith("third_party/")
        try:
            text = (ROOT / name).read_text(encoding="utf-8")
        except (UnicodeDecodeError, FileNotFoundError, IsADirectoryError):
            continue
        for number, line in enumerate(text.splitlines(), 1):
            if LOCAL_PATHS.search(line) or (not vendored and PROCESS_WORDS.search(line)):
                failures.append(f"{name}:{number}: {line.strip()[:160]}")
    return failures


TRADEMARKS = "HP, Hewlett-Packard and their logos are trademarks of HP Inc or Hewlett Packard Enterprise Company."


def main():
    failures = source_archive_failures()
    sys.path.insert(0, str(ROOT / "lite"))
    from pack import credits
    texts = {name: (ROOT / name).read_text(encoding="utf-8")
             for name in ("README.md", "docs/RELEASE-README.md", "web/index.html")}
    texts["About on the Lite pages"] = credits("emu48", "HP 48GX")
    failures += [f"{name}: the trademark line is missing" for name, text in texts.items() if TRADEMARKS not in text]
    for path in sorted(public_files()):
        source = path.read_text(encoding="utf-8", errors="replace")
        for line, text in visible_text(path, source):
            if REFERENCE.search(text):
                failures.append(f"{path.relative_to(ROOT)}:{line}: {text.strip()}")
    if failures:
        raise SystemExit("\n".join(failures))
    print("Public copy check passed")


if __name__ == "__main__":
    main()
