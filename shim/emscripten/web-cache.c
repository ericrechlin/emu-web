// SPDX-License-Identifier: GPL-2.0-or-later
#include "web-cache.h"
#include <emscripten.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CACHE_SLOTS 8

typedef struct {
    unsigned char *data;
    size_t size;
    unsigned used;
    char key[320];
} Entry;

typedef struct {
    Entry entries[CACHE_SLOTS];
    size_t size, limit;
    unsigned clock;
} Cache;

static Cache faces = { .limit = 80 * 1024 * 1024 };
static Cache roms = { .limit = 16 * 1024 * 1024 };
static Cache romDigests = { .limit = 12 * 1024 * 1024 };

static Entry *reserve(Cache *cache, size_t size)
{
    if (size > cache->limit) return NULL;
    for (;;) {
        Entry *freeSlot = NULL, *oldest = NULL;
        for (int i = 0; i < CACHE_SLOTS; ++i) {
            Entry *entry = &cache->entries[i];
            if (!entry->data) freeSlot = entry;
            else if (!oldest || entry->used < oldest->used) oldest = entry;
        }
        if (freeSlot && cache->size + size <= cache->limit) {
            freeSlot->data = malloc(size);
            if (!freeSlot->data) return NULL;
            freeSlot->size = size;
            freeSlot->used = ++cache->clock;
            cache->size += size;
            return freeSlot;
        }
        cache->size -= oldest->size;
        free(oldest->data);
        *oldest = (Entry){0};
    }
}

// Guarded patches can hash the same expanded ROM several times. Compare
// all bytes, including flash writes and prior patches, before reusing a hash.
bool emuLoadRomDigest(const void *data, size_t size, unsigned char digest[32])
{
    for (int i = 0; i < CACHE_SLOTS; ++i) {
        Entry *entry = &romDigests.entries[i];
        if (entry->data && entry->size == size + 32 && !memcmp(data, entry->data, size)) {
            memcpy(digest, entry->data + size, 32);
            entry->used = ++romDigests.clock;
            return true;
        }
    }
    return false;
}

void emuRememberRomDigest(const void *data, size_t size, const unsigned char digest[32])
{
    if (size > romDigests.limit - 32) return;
    Entry *entry = reserve(&romDigests, size + 32);
    if (!entry) return;
    memcpy(entry->data, data, size);
    memcpy(entry->data + size, digest, 32);
}

static bool faceKey(char key[320], const char *script, int alternate, int width, int height)
{
    const char prefix[] = "/assets/calculators/";
    // Uploaded KML bundles have their own writable folders.
    if (strncmp(script, prefix, sizeof prefix - 1)) return false;
    int length = snprintf(key, 320, "%s:%d:%dx%d", script, alternate, width, height);
    return length > 0 && length < 320;
}

#ifdef EMUWEB_LITE
EM_JS(int, loadLiteFace, (const char *key, void *pixels, size_t size), {
    return globalThis.emuWebLite.loadFacePixels(UTF8ToString(key), HEAPU8.subarray(pixels, pixels + size));
});
EM_JS(void, storeLiteFace, (const char *key, const void *pixels, size_t size), {
    globalThis.emuWebLite.storeFacePixels(UTF8ToString(key), HEAPU8.subarray(pixels, pixels + size));
});
#endif

bool emuLoadFacePixels(const char *script, int alternate, int width, int height, void *pixels)
{
    char key[320];
    if (!faceKey(key, script, alternate, width, height)) return false;
    for (int i = 0; i < CACHE_SLOTS; ++i) {
        Entry *entry = &faces.entries[i];
        if (entry->data && !strcmp(entry->key, key)) {
            memcpy(pixels, entry->data, entry->size);
            entry->used = ++faces.clock;
            return true;
        }
    }
#ifdef EMUWEB_LITE
    size_t size = (size_t)width * height * sizeof(uint32_t);
    if (loadLiteFace(key, pixels, size)) {
        Entry *entry = reserve(&faces, size);
        if (entry) {
            strcpy(entry->key, key);
            memcpy(entry->data, pixels, size);
        }
        return true;
    }
#endif
    return false;
}

void emuRememberFacePixels(const char *script, int alternate, int width, int height, const void *pixels)
{
    char key[320];
    if (!faceKey(key, script, alternate, width, height)) return;
    size_t size = (size_t)width * height * sizeof(uint32_t);
#ifdef EMUWEB_LITE
    storeLiteFace(key, pixels, size);
#endif
    Entry *entry = reserve(&faces, size);
    if (!entry) return;
    strcpy(entry->key, key);
    memcpy(entry->data, pixels, entry->size);
}

// A byte-for-byte key also handles writable flash ROMs, replaced uploads and
// models that share a filename. Only the original, unpatched image is cached.
void emuUnpackRom(unsigned char *data, size_t packedSize)
{
    for (int i = 0; i < CACHE_SLOTS; ++i) {
        Entry *entry = &roms.entries[i];
        if (entry->data && entry->size == packedSize * 3 && !memcmp(data, entry->data, packedSize)) {
            memcpy(data, entry->data + packedSize, packedSize * 2);
            entry->used = ++roms.clock;
            return;
        }
    }
    Entry *entry = reserve(&roms, packedSize * 3);
    if (entry) memcpy(entry->data, data, packedSize);
    for (size_t i = packedSize; i > 0; --i) {
        unsigned char byte = data[i - 1];
        data[i * 2 - 2] = byte & 15;
        data[i * 2 - 1] = byte >> 4;
    }
    if (entry) memcpy(entry->data + packedSize, data, packedSize * 2);
}
