// WebAssembly compat for Android NDK <android/bitmap.h> + the JNI types the
// shared win32-layer references.
//
// This program is free software; you can redistribute it and/or modify it
// under the terms of the GNU General Public License as published by the
// Free Software Foundation; either version 2 of the License, or (at your
// option) any later version. See COPYING.GPL-2-PLUS.TXT.
//
// The "bitmap object" is a WebScreen: an RGBA8888 buffer in the WASM heap.
// The JS front-end calls draw() on the main thread (requestAnimationFrame)
// and blits the buffer to a <canvas>, mirroring the Android UI-thread model.
#ifndef EMUWEB_ANDROID_BITMAP_H
#define EMUWEB_ANDROID_BITMAP_H

#include <stdint.h>
#include <stddef.h>

typedef void JNIEnv;      // opaque; never dereferenced under __EMSCRIPTEN__
typedef void *jobject;    // compat: points at a WebScreen
typedef void JavaVM;      // opaque placeholder
typedef int32_t jint;

typedef struct WebScreen {
	int width;
	int height;
	int stride;           // bytes per row (width * 4)
	uint8_t *pixels;      // RGBA8888, stride * height bytes, WASM heap
} WebScreen;

typedef struct {
	uint32_t width;
	uint32_t height;
	uint32_t stride;
	int32_t format;
} AndroidBitmapInfo;

enum { ANDROID_BITMAP_FORMAT_RGBA_8888 = 1 };

int AndroidBitmap_getInfo(JNIEnv *env, jobject bitmap, AndroidBitmapInfo *info);
int AndroidBitmap_lockPixels(JNIEnv *env, jobject bitmap, void **addrPixels);
int AndroidBitmap_unlockPixels(JNIEnv *env, jobject bitmap);
int AndroidBitmap_notifyPixelsChanged(JNIEnv *env, jobject bitmap);

void emuComposeScreen(void);
int emuScreenCompareRows(void);
// Ask for a new frame when something it shows changed without being drawn.
void emuInvalidateScreen(void);
WebScreen *emuweb_screen_create(int width, int height);
void emuweb_screen_destroy(WebScreen *screen);
// For the JS side: pointer/size accessors (kept C-callable for cwrap tests).
uint8_t *emuweb_screen_pixels(WebScreen *screen);
int emuweb_screen_stride(WebScreen *screen);

#endif // EMUWEB_ANDROID_BITMAP_H
