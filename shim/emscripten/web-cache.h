// SPDX-License-Identifier: GPL-2.0-or-later
#ifndef EMU_WEB_CACHE_H
#define EMU_WEB_CACHE_H

#include <stddef.h>
#include <stdbool.h>

bool emuLoadFacePixels(const char *script, int alternate, int width, int height, void *pixels);
void emuRememberFacePixels(const char *script, int alternate, int width, int height, const void *pixels);
void emuUnpackRom(unsigned char *data, size_t packedSize);
bool emuLoadRomDigest(const void *data, size_t size, unsigned char digest[32]);
void emuRememberRomDigest(const void *data, size_t size, const unsigned char digest[32]);

#endif
