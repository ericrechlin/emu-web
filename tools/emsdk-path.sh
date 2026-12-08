#!/bin/sh
# Print the Emscripten SDK directory emu-web builds with (docs/UPSTREAM.md
# pins the version). First match wins:
#   1. $EMU_WEB_EMSDK, an activated SDK chosen explicitly;
#   2. emsdk/ in the repository root (gitignored), a private install;
#   3. /tmp/np-emsdk, an SDK shared with other local projects (read only);
#   4. /tmp/emu-emsdk, the default private install location.
root=$(cd "$(dirname "$0")/.." && pwd)
if [ -n "$EMU_WEB_EMSDK" ]; then
	echo "$EMU_WEB_EMSDK"
elif [ -x "$root/emsdk/upstream/emscripten/emcc" ]; then
	echo "$root/emsdk"
elif [ -x /tmp/np-emsdk/upstream/emscripten/emcc ]; then
	echo "/tmp/np-emsdk"
else
	echo "/tmp/emu-emsdk"
fi
