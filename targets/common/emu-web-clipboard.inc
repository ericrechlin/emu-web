// Clipboard for the byte-oriented calculator stacks. GPL-2.0-or-later.
#include "hp-symbols.h"
#include <ctype.h>
#include <string.h>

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

// The core's number detection passes over the other decimal mark wherever it
// stands and over the upper digits of a long exponent: (1.5;2.5) became (15,25).
// One number, with dec as its decimal mark and the other mark between groups of
// three digits, and an exponent of at most three digits.
static BOOL plainNumber(const TCHAR *p, const TCHAR *end, TCHAR dec) {
	const TCHAR group = dec == '.' ? ',' : '.';
	int run = 0, digits = 0;
	BOOL grouped = FALSE;
	while (p < end && strchr(" \t\r\n", *p)) ++p;
	while (p < end && strchr(" \t\r\n", end[-1])) --end;
	if (p < end && (*p == '+' || *p == '-')) ++p;
	for (; p < end && (isdigit((BYTE) *p) || *p == group); ++p) {
		if (*p != group) { ++run; ++digits; continue; }
		if (grouped ? run != 3 : run < 1 || run > 3) return FALSE;
		grouped = TRUE;
		run = 0;
	}
	if (grouped && run != 3) return FALSE;
	if (p < end && *p == dec)
		for (++p; p < end && isdigit((BYTE) *p); ++p) ++digits;
	if (!digits) return FALSE;
	if (p < end && (*p == 'E' || *p == 'e')) {
		if (++p < end && (*p == '+' || *p == '-')) ++p;
		if (p == end) return FALSE;
		while (p < end - 1 && *p == '0') ++p;
		for (run = 0; p < end && isdigit((BYTE) *p); ++p) ++run;
		if (run < 1 || run > 3) return FALSE;
	}
	return p == end;
}

// Text that the core would misread stays text.
static BOOL readsAsNumber(const TCHAR *p) {
	const TCHAR *end = p + strlen(p), *mark;
	while (p < end && strchr(" \t\r\n", *p)) ++p;
	while (p < end && strchr(" \t\r\n", end[-1])) --end;
	if (p == end || *p != '(') return plainNumber(p, end, '.') || plainNumber(p, end, ',');
	if (end[-1] != ')') return FALSE;
	++p; --end;
	// As in the core: with ; between the two the decimal mark is the comma, else the point.
	if ((mark = memchr(p, ';', end - p))) return plainNumber(p, mark, ',') && plainNumber(mark + 1, end, ',');
	return (mark = memchr(p, ',', end - p)) && !memchr(mark + 1, ',', end - mark - 1)
		&& plainNumber(p, mark, '.') && plainNumber(mark + 1, end, '.');
}

static void pasteToStack(void) {
	BOOL detect = bDetectClpObject;
	if (HeldByDebugger()) return;
	if (pasteAsString || !pasteText || !readsAsNumber(pasteText)) bDetectClpObject = FALSE;
	OnStackPaste();
	bDetectClpObject = detect;
}
