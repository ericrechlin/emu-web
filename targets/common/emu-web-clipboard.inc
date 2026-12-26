// Clipboard for the byte-oriented calculator stacks. GPL-2.0-or-later.
#include "hp-symbols.h"

static unsigned clipboardModel(void) {
#if EMUXX == 42
	return cCurrentRomType == 'O' ? 28 : 42; // HP-28S uses the HP-28C alphabet
#else
	return EMUXX;
#endif
}

EMSCRIPTEN_KEEPALIVE unsigned emuCopyPoint(unsigned value) {
	return HpCopyPoint(clipboardModel(), (unsigned char) value);
}

EM_JS(void, js_copy, (int ptr), {
	if (!globalThis.emuBridge || !globalThis.emuBridge.onClipboardCopy) return;
	var s = "";
	while (HEAPU8[ptr]) s += String.fromCodePoint(Module["_emuCopyPoint"](HEAPU8[ptr++]));
	globalThis.emuBridge.onClipboardCopy(s);
});

void clipboardCopyText(const TCHAR *text) {
	js_copy((int) (intptr_t) text);
}

// The shim returns this buffer to the core without freeing it.
static TCHAR *pasteText;
static BOOL pasteAsString;

const TCHAR *clipboardPasteText(void) {
	return pasteText && pasteText[0] ? pasteText : NULL;
}

EMSCRIPTEN_KEEPALIVE unsigned emuPasteByte(unsigned point) {
	// Some HP-42S symbols have the codes of spaces stripped by number detection.
	if (point > 255 && point != 0x2212) pasteAsString = TRUE;
	return HpPasteByte(clipboardModel(), point);
}

// The bridge receives UTF-8. Replace it in place with one byte per scalar.
EM_JS(void, js_paste, (int ptr), {
	for (var ch of UTF8ToString(ptr))
		HEAPU8[ptr++] = Module["_emuPasteByte"](ch.codePointAt(0));
	HEAPU8[ptr] = 0;
});

EMSCRIPTEN_KEEPALIVE void emuSetPasteText(const char *text) {
	free(pasteText);
	pasteAsString = FALSE;
	pasteText = text ? strdup(text) : NULL;
	if (pasteText) js_paste((int) (intptr_t) pasteText);
}

static void pasteToStack(void) {
	BOOL detect = bDetectClpObject;
	if (HeldByDebugger()) return;
	if (pasteAsString) bDetectClpObject = FALSE;
	OnStackPaste();
	bDetectClpObject = detect;
}
