// WebAssembly compat for Android NDK <android/log.h>.
// printf() from any pthread reaches the browser console (worker consoles are
// surfaced by devtools). GPL-2.0-or-later — see COPYING.GPL-2-PLUS.TXT.
#ifndef EMUWEB_ANDROID_LOG_H
#define EMUWEB_ANDROID_LOG_H

#include <stdio.h>

#define LOG_TAG "emu-web"
#define LOGD(...) do { fprintf(stdout, "[D] " __VA_ARGS__); fprintf(stdout, "\n"); } while (0)
#define LOGE(...) do { fprintf(stderr, "[E] " __VA_ARGS__); fprintf(stderr, "\n"); } while (0)

#endif // EMUWEB_ANDROID_LOG_H
