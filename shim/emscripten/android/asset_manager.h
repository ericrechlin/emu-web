// WebAssembly compat for Android NDK <android/asset_manager.h>.
// "Assets" are plain files in the Emscripten virtual filesystem (MEMFS,
// preloaded by the JS front-end from the web server), so each AAsset is a
// FILE* wrapper. GPL-2.0-or-later — see COPYING.GPL-2-PLUS.TXT.
#ifndef EMUWEB_ANDROID_ASSET_MANAGER_H
#define EMUWEB_ANDROID_ASSET_MANAGER_H

#include <stdio.h>
#include <stddef.h>

typedef struct AAssetManager AAssetManager;   // opaque dummy

typedef struct AAsset {
	FILE *file;
	long long size;
	void *buffer;     // filled lazily by AAsset_getBuffer
} AAsset;

enum {
	AASSET_MODE_UNKNOWN = 0,
	AASSET_MODE_RANDOM = 1,
	AASSET_MODE_STREAMING = 2,
	AASSET_MODE_BUFFER = 3
};

AAsset *AAssetManager_open(AAssetManager *mgr, const char *filename, int mode);
int AAsset_read(AAsset *asset, void *buf, size_t count);
long long AAsset_seek64(AAsset *asset, long long offset, int whence);
long long AAsset_getLength64(AAsset *asset);
const void *AAsset_getBuffer(AAsset *asset);
void AAsset_close(AAsset *asset);

// Defined in win32-layer.c (kept NULL; compat ignores the manager pointer).
extern AAssetManager *assetManager;

#endif // EMUWEB_ANDROID_ASSET_MANAGER_H
