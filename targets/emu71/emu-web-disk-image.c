// Compile the pinned disk implementation here for access to its private
// drive lock and mounted images. The filesystem can lag behind the medium
// after journal replay, especially on a read-only mount.
// SPDX-License-Identifier: GPL-2.0-or-later
#include <emscripten.h>
#include "core/hpildisk.c"
#include "emscripten/coop.h"

// First query the byte count, then copy the complete physical image under
// the lock. A path or size change between the calls cancels the copy.
EMSCRIPTEN_KEEPALIVE unsigned emuDriveCopy(int drive, const char *path, BYTE *out, unsigned capacity)
{
    unsigned size = 0;
    if (!bDiskInit || drive < 0 || drive >= HPIL_DISK_DRIVES || !path) EMUWEB_RET(0);
    EnterCriticalSection(&csDisk);
    DISKSLOT *slot = &aSlots[drive];
    if (slot->bAttached && slot->pImg && !strcmp(path, slot->szDisplayPath)) {
        size = ImgFileSectors(slot->pImg) * LIF_SECTOR;
        if (out) {
            if (capacity == size) memcpy(out, ImgFileData(slot->pImg), size);
            else size = 0;
        }
    }
    LeaveCriticalSection(&csDisk);
    EMUWEB_RET(size);
}
