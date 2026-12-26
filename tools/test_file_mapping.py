#!/usr/bin/env python3
"""File views in the web shim release owned buffers only. GPL-2.0-or-later."""
from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
source = (root / "shim/win32-layer.c").read_text()
table = source[source.index("#define MAX_FILE_MAPPING_HANDLE"):source.index("HBITMAP rootBITMAP;")]
views = source[source.index("LPVOID MapViewOfFile("):source.index("BOOL SaveMapViewToFile(")]
header = r"""
#define __EMSCRIPTEN__ 1
#include <assert.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/mman.h>
#include "win32-layer.h"

static unsigned char asset[4096];
const void *AAsset_getBuffer(AAsset *a) { return asset; }
static int released;
static int release(void *p, size_t size) {
    assert(p != asset && size == 8 * 1024 * 1024);
    ++released;
    return munmap(p, size);
}
#define munmap release
"""
test = r"""
int main(void) {
    FILE *file = tmpfile();
    struct _HANDLE view = {.handleType=HANDLE_TYPE_FILE_MAPPING, .fileMappingSize=8 * 1024 * 1024};
    assert(file && ftruncate(fileno(file), view.fileMappingSize) == 0);
    view.fileDescriptor = fileno(file);
    void *p = MapViewOfFile(&view, FILE_MAP_WRITE, 0, 0, view.fileMappingSize);
    assert(p && p != MAP_FAILED);
    assert(UnmapViewOfFile(p) && released == 1);
    assert(!UnmapViewOfFile(p) && released == 1);
    fclose(file);
    view.fileDescriptor = -1;
    assert(MapViewOfFile(&view, FILE_MAP_READ, 0, 0, 0) == NULL);
    view.handleType = HANDLE_TYPE_FILE_MAPPING_ASSET;
    assert(MapViewOfFile(&view, FILE_MAP_READ, 0, 0, 0) == asset);
    assert(UnmapViewOfFile(asset) && released == 1);
    return 0;
}
"""
with tempfile.TemporaryDirectory() as temp:
    exe = Path(temp) / "maps"
    subprocess.run(["cc", "-x", "c", "-I", str(root / "shim"), "-o", str(exe), "-"],
                   input=header + table + views + test, text=True, check=True)
    subprocess.run([exe], check=True)
print("PASS card mapping released once, failed mapping refused, asset retained")
