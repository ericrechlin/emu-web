// Implementations for the WebAssembly NDK-compat headers used by the shared
// win32-layer shim (forked from dgis Emu42ForAndroid_2.8 win32-layer.c).
//
// This program is free software; you can redistribute it and/or modify it
// under the terms of the GNU General Public License as published by the
// Free Software Foundation; either version 2 of the License, or (at your
// option) any later version. See COPYING.GPL-2-PLUS.TXT.
#include "emscripten/android/bitmap.h"
#include "emscripten/android/asset_manager.h"
#include <emscripten.h>
#include <stdatomic.h>
#include <stdlib.h>
#include <string.h>

// ---- android/bitmap.h -------------------------------------------------

static atomic_int screenDirty = 1;
static _Thread_local int composingScreen;

EMSCRIPTEN_KEEPALIVE int emuTakeScreenDirty(void) {
	return atomic_exchange(&screenDirty, 0);
}

int emuScreenCompareRows(void) {
	return !composingScreen && !atomic_load(&screenDirty);
}

void emuInvalidateScreen(void) {
	if (!composingScreen) atomic_store(&screenDirty, 1);
}

void emuComposeScreen(void) {
	extern void draw(void);
	composingScreen = 1;
	draw();
	composingScreen = 0;
}

WebScreen *emuweb_screen_create(int width, int height) {
	WebScreen *s = (WebScreen *) calloc(1, sizeof(WebScreen));
	if (!s) return NULL;
	s->width = width;
	s->height = height;
	s->stride = width * 4;
	s->pixels = (uint8_t *) calloc((size_t) s->stride, (size_t) height);
	if (!s->pixels) { free(s); return NULL; }
	atomic_store(&screenDirty, 1);
	return s;
}

void emuweb_screen_destroy(WebScreen *screen) {
	if (screen) { free(screen->pixels); free(screen); }
}

uint8_t *emuweb_screen_pixels(WebScreen *screen) { return screen ? screen->pixels : NULL; }
int emuweb_screen_stride(WebScreen *screen) { return screen ? screen->stride : 0; }

int AndroidBitmap_getInfo(JNIEnv *env, jobject bitmap, AndroidBitmapInfo *info) {
	(void) env;
	if (!bitmap || !info) return -1;
	WebScreen *s = (WebScreen *) bitmap;
	info->width = (uint32_t) s->width;
	info->height = (uint32_t) s->height;
	info->stride = (uint32_t) s->stride;
	info->format = ANDROID_BITMAP_FORMAT_RGBA_8888;
	return 0;
}

int AndroidBitmap_lockPixels(JNIEnv *env, jobject bitmap, void **addrPixels) {
	(void) env;
	if (!bitmap || !addrPixels) return -1;
	*addrPixels = ((WebScreen *) bitmap)->pixels;
	return 0;
}

int AndroidBitmap_unlockPixels(JNIEnv *env, jobject bitmap) {
	(void) env; (void) bitmap;
	if (!composingScreen) atomic_store(&screenDirty, 1);
	return 0;
}

int AndroidBitmap_notifyPixelsChanged(JNIEnv *env, jobject bitmap) {
	return AndroidBitmap_unlockPixels(env, bitmap);
}

// ---- android/asset_manager.h ------------------------------------------
// Assets are regular files on the Emscripten VFS (MEMFS). The manager
// pointer is ignored; a NULL/missing file behaves like a missing asset.

AAsset *AAssetManager_open(AAssetManager *mgr, const char *filename, int mode) {
	(void) mgr; (void) mode;
	if (!filename) return NULL;
	// The shared shim strips the "assets/" prefix before calling here
	// (Android APK-relative asset paths). Our MEMFS tree keeps the assets
	// under /assets/, so resolve candidates instead.
	FILE *f = NULL;
	if (filename[0] != '/') {
		char path[1024];
		snprintf(path, sizeof path, "/%s", filename);
		f = fopen(path, "rb");
		if (!f) {
			snprintf(path, sizeof path, "/assets/%s", filename);
			f = fopen(path, "rb");
		}
	} else {
		f = fopen(filename, "rb");
	}
	if (!f) f = fopen(filename, "rb");
	if (!f) return NULL;
	AAsset *a = (AAsset *) calloc(1, sizeof(AAsset));
	if (!a) { fclose(f); return NULL; }
	a->file = f;
	fseek(f, 0, SEEK_END);
	a->size = ftell(f);
	fseek(f, 0, SEEK_SET);
	return a;
}

int AAsset_read(AAsset *asset, void *buf, size_t count) {
	if (!asset || !asset->file) return 0;
	return (int) fread(buf, 1, count, asset->file);
}

long long AAsset_seek64(AAsset *asset, long long offset, int whence) {
	if (!asset || !asset->file) return -1;
	// FILE_BEGIN/FILE_CURRENT/FILE_END (0/1/2) coincide with SEEK_SET/CUR/END.
	if (fseek(asset->file, (long) offset, whence) != 0) return -1;
	return ftell(asset->file);
}

long long AAsset_getLength64(AAsset *asset) {
	return asset ? asset->size : 0;
}

const void *AAsset_getBuffer(AAsset *asset) {
	if (!asset || !asset->file) return NULL;
	if (!asset->buffer) {
		asset->buffer = malloc((size_t) asset->size ? (size_t) asset->size : 1);
		if (!asset->buffer) return NULL;
		long cur = ftell(asset->file);
		fseek(asset->file, 0, SEEK_SET);
		size_t got = fread(asset->buffer, 1, (size_t) asset->size, asset->file);
		(void) got;
		fseek(asset->file, cur, SEEK_SET);
	}
	return asset->buffer;
}

void AAsset_close(AAsset *asset) {
	if (!asset) return;
	if (asset->file) fclose(asset->file);
	free(asset->buffer);
	free(asset);
}
