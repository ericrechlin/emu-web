#!/usr/bin/env python3
"""Load a marked BASIC file, export its RAM snapshot and read it back. GPL-2.0-or-later."""
from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
bridge = (root / "targets/emu71/emu-web-lif.c").read_text()
snapshot = bridge[bridge.index("#define MAX_FILES"):bridge.index("#ifdef EMU71_TEST_HOOKS")]
snapshot += bridge[bridge.index("static SavedFile files"):bridge.index("void lif71_clear_snapshot")]
export = bridge[bridge.index("EMSCRIPTEN_KEEPALIVE int emuLifExport"):]
header = r"""
#include <assert.h>
#include <stdio.h>
#include "lif71.c"
#include "lif.c"
#include "hp71file.c"
typedef int BOOL;
typedef uint32_t DWORD;
typedef uint8_t BYTE;
typedef FILE *HANDLE;
#define TRUE 1
#define FALSE 0
#define INVALID_HANDLE_VALUE NULL
#define EMSCRIPTEN_KEEPALIVE
#define CreateFile(p,...) fopen(p,"wb")
#define WriteFile(h,img,n,w,unused) ((*(w)=fwrite(img,1,n,h))==n)
#define SetEndOfFile(h) (fflush(h)==0)
#define CloseHandle(h) (fclose(h)==0)
"""
test = r"""
static unsigned char disk[1024];
static void load(const char *path, int mark, HP71FILE *file) {
    FILE *fp = fopen(path, "rb");
    assert(fp && fread(disk, 1, sizeof disk, fp) == sizeof disk);
    fclose(fp);
    if (mark >= 0) {
        assert(disk[522] == 0xE2 && disk[523] == 0x14);
        disk[523] |= mark;
    }
    assert(Hp71FileLook(disk, sizeof disk, file) == HP71_LIF);
    assert(Hp71FileVolumeEntry(file, file->firstFile));
    assert(Hp71FileUnpack(file));
}
int main(int argc, char **argv) {
    unsigned char select = 1;
    for (int flags = 0; flags < 4; flags++) {
        HP71FILE before = {0}, after = {0};
        load(argv[1], flags, &before);
        file_count = 1;
        strcpy(files[0].header.name, before.name);
        files[0].header.type = before.baseType;
        files[0].header.flags = before.flags;
        files[0].length = before.body;
        files[0].data = before.nibbles;
        assert(emuLifExport("copy.lif", &select, 1));
        load("copy.lif", -1, &after);
        printf("type %04X -> %04X, flags %u -> %u\n", before.type, after.type, before.flags, after.flags);
        fflush(stdout);
        assert(before.flags == flags && after.flags == flags && before.type == after.type);
        assert(before.body == after.body && !memcmp(before.nibbles, after.nibbles, before.body));
    }
    return 0;
}
"""
with tempfile.TemporaryDirectory() as temp:
    exe = Path(temp) / "roundtrip"
    subprocess.run(["cc", "-x", "c", "-I", root / "third_party/emu71android/app/src/main/cpp",
                    "-I", root / "third_party/emu71plus/core", "-o", exe, "-"],
                   input=header + snapshot + export + test, text=True, check=True)
    subprocess.run([exe, root / "tools/fixtures/emu71/workfile-android.lif"], cwd=temp, check=True)
