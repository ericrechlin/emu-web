// SPDX-License-Identifier: GPL-2.0-or-later
#ifndef EMU_WEB_FACE_ANNUNCIATOR_H
#define EMU_WEB_FACE_ANNUNCIATOR_H

// A vector face stores each annunciator as black coverage on a white tile.
// Photo skins instead use the color of the tile's upper-left pixel as a key.
// Blend into the browser's premultiplied RGBA surface after drawing the LCD.
static inline void emuBlendFaceAnnunciator(void *pixels, const AndroidBitmapInfo *screen,
                                          const BITMAP *atlas, const KmlAnnunciator *a,
                                          DWORD color, INT left, INT top, BOOL colorKey) {
    if (a->nDx >= (UINT)atlas->bmWidth || a->nDy >= (UINT)atlas->bmHeight) return;
    const BYTE *key = (const BYTE *)atlas->bmBits +
        (size_t)(atlas->bmHeight - 1 - a->nDy) * atlas->bmWidthBytes + (size_t)a->nDx * 4;
    for (UINT y = 0; y < a->nCy; ++y) {
        UINT dstY = a->nOy + y - top;
        UINT srcY = a->nDy + y;
        if (dstY >= screen->height || srcY >= (UINT)atlas->bmHeight) continue;
        const BYTE *src = (const BYTE *)atlas->bmBits +
            (size_t)(atlas->bmHeight - 1 - srcY) * atlas->bmWidthBytes;
        BYTE *dst = (BYTE *)pixels + (size_t)dstY * screen->stride;
        for (UINT x = 0; x < a->nCx; ++x) {
            UINT dstX = a->nOx + x - left;
            UINT srcX = a->nDx + x;
            if (dstX >= screen->width || srcX >= (UINT)atlas->bmWidth) continue;
            const BYTE *sample = src + 4 * srcX;
            unsigned coverage = colorKey ? (memcmp(sample,key,3) != 0) * 255 : 255 - sample[0];
            if (!coverage) continue;
            BYTE *pixel = dst + 4 * dstX;
            for (int channel = 0; channel < 3; ++channel) {
                unsigned ink = (color >> (16 - 8 * channel)) & 255;
                pixel[channel] = (pixel[channel] * (255 - coverage) + ink * coverage + 127) / 255;
            }
            pixel[3] = (pixel[3] * (255 - coverage) + 255 * coverage + 127) / 255;
        }
    }
}

#endif
