// emu-web bridge for the Emu71 target — WebAssembly replacement for the
// Android emu-jni.c UI bridge (dgis/emu71android, Régis Cosnier, GPL, as
// continued in the pinned development fork; see docs/UPSTREAM.md).
//
// This program is free software; you can redistribute it and/or modify it
// under the terms of the GNU General Public License as published by the
// Free Software Foundation; either version 2 of the License, or (at your
// option) any later version. See COPYING.GPL-2-PLUS.TXT.
//
// Model: identical to the Android port. The browser main thread plays the
// role of the Android UI thread; Emscripten pthreads play the roles of the
// emulation worker thread, the timer thread, and (later) the sound message
// thread. The JS front-end calls the EMSCRIPTEN_KEEPALIVE exports below
// (ccall/cwrap); the emulator "invalidates" by rendering into the shared
// WebScreen RGBA buffer that JS blits each animation frame.

#include "emscripten/android/bitmap.h"
#include "core/pch.h"
#include "emu-web-beep.h"
#include "emu.h"
#include "core/io.h"
#include "core/kml.h"
#include "core/hpil.h"
#include "core/debugger.h"
#include "win32-layer.h"
#include <emscripten.h>
#include <pthread.h>
#include <stdlib.h>
#include <string.h>

#define TRACE(...) do { char __b[256]; snprintf(__b, sizeof __b, __VA_ARGS__); fprintf(stdout, "[emu-web] %s\n", __b); fflush(stdout); EM_ASM({ var m = typeof document != 'undefined' ? document.querySelector('meta[name=emu-web-build]') : null; if (m ? !m.content : !/[?&]v=/.test(self.location.search)) fetch('/trace?stage=' + encodeURIComponent(UTF8ToString($0)), {mode:'no-cors'}).catch(function(){}); }, __b); } while (0)
// ---- globals the shim / app glue reference (from emu-jni.c) -----------

JavaVM *java_machine = NULL;                 // compat placeholder, unused
jobject bitmapMainScreen = NULL;             // WebScreen*
AndroidBitmapInfo androidBitmapInfo;
enum DialogBoxMode currentDialogBoxMode;
LPBYTE pbyRomBackup = NULL;
enum ChooseKmlMode chooseCurrentKmlMode;
TCHAR szChosenCurrentKml[MAX_PATH];
#ifndef EMUWEB_LITE
TCHAR szKmlLog[10240];
TCHAR szKmlLogBackup[10240];
#endif
TCHAR szKmlTitle[10240];
BOOL securityExceptionOccured;
BOOL kmlFileNotFound = FALSE;
BOOL settingsPort2en;
BOOL settingsPort2wr;
BOOL soundAvailable = FALSE;
BOOL soundEnabled = FALSE;
BOOL serialPortSlowDown = FALSE;
TCHAR lastKMLFilename[MAX_PATH];

// ---- UI callbacks (C -> JS). EM_JS bodies run in whatever thread calls
// them; JS must only touch the shared screen buffer from the main thread.

EM_JS(void, js_notify_update, (int width, int height), {
	if (globalThis.emuBridge && globalThis.emuBridge.onUpdate)
		globalThis.emuBridge.onUpdate(width, height);
});

EM_JS(int, js_choose_kml_for_type, (int chipsetType, int bufPtr, int bufLen), {
	// Synchronous catalog lookup; returns 1 and writes the KML filename.
	if (!globalThis.emuBridge || !globalThis.emuBridge.chooseKmlForType)
		return 0;
	var name = globalThis.emuBridge.chooseKmlForType(chipsetType);
	if (!name) return 0;
	var s = String(name);
	if (s.length + 1 > bufLen) return 0;
	stringToUTF8(s, bufPtr, bufLen);
	return 1;
});

void mainViewUpdateCallback(void) {
	// Full repaint model (matches Android): the buffer geometry is stable
	// between resizes, JS blits the whole screen each frame.
	js_notify_update((int) androidBitmapInfo.width, (int) androidBitmapInfo.height);
}

void mainViewResizeCallback(int x, int y) {
	// A new KML background changed the window size: reallocate the shared
	// screen buffer to the new geometry, then let JS re-layout the canvas.
	if (bitmapMainScreen) {
		WebScreen *old = (WebScreen *) bitmapMainScreen;
		if (old->width == x && old->height == y) {
			js_notify_update(x, y);
			return;
		}
		emuweb_screen_destroy(old);
	}
	bitmapMainScreen = (jobject) emuweb_screen_create(x, y);
	if (!bitmapMainScreen) return;
	AndroidBitmap_getInfo(NULL, bitmapMainScreen, &androidBitmapInfo);
	js_notify_update(x, y);
}

void setKMLIcon(int imageWidth, int imageHeight, LPBYTE buffer, int bufferSize) {
	// KML "Icon" — front-end can render it in the model picker. No-op for now.
	(void) imageWidth; (void) imageHeight; (void) buffer; (void) bufferSize;
}

int openFileFromContentResolver(const TCHAR *fileURL, int writeAccess) {
	// No content:// scheme on the web; plain VFS paths go through CreateFile.
	(void) fileURL; (void) writeAccess;
	return -1;
}

int openFileInFolderFromContentResolver(const TCHAR *filename, const TCHAR *folderURL, int writeAccess) {
	(void) filename; (void) folderURL; (void) writeAccess;
	return -1;
}

int closeFileFromContentResolver(int fd) { (void) fd; return -1; }

EM_JS(void, js_alert, (int ptr), {
	var s = UTF8ToString(ptr);
	if (globalThis.emuBridge && globalThis.emuBridge.onAlert)
		globalThis.emuBridge.onAlert(s);
	else console.warn("[emu-web]", s);
});

int showAlert(const TCHAR *messageText, int flags) {
	js_alert((int) (intptr_t) messageText);
	return IDOK;
	(void) flags;
}

void sendMenuItemCommand(int menuItem) {
	// The web UI owns its own menu; the core never drives ours.
	(void) menuItem;
}

BOOL getFirstKMLFilenameForType(BYTE chipsetType) {
	if (js_choose_kml_for_type((int) chipsetType, (int) (intptr_t) lastKMLFilename, MAX_PATH)) {
		return TRUE;
	}
	return FALSE;
}

EM_JS(void, js_copy, (int ptr), {
	var s = UTF8ToString(ptr);
	if (globalThis.emuBridge && globalThis.emuBridge.onClipboardCopy)
		globalThis.emuBridge.onClipboardCopy(s);
});

void clipboardCopyText(const TCHAR *text) {
	js_copy((int) (intptr_t) text);
}

// Paste must be synchronous; JS stages clipboard text before key/menu
// actions via emuSetPasteText. The text is kept whole, however long, and
// stays this file's: the clipboard functions of the shim do not free it.
static TCHAR *pasteText;

const TCHAR *clipboardPasteText(void) {
	return pasteText && pasteText[0] ? pasteText : NULL;
}

EMSCRIPTEN_KEEPALIVE
void emuSetPasteText(const char *text) {
	free(pasteText);
	pasteText = text ? strdup(text) : NULL;
}

EM_JS(void, js_haptic, (), {
	if (globalThis.emuBridge && globalThis.emuBridge.onHaptic)
		globalThis.emuBridge.onHaptic();
});

void performHapticFeedback(void) {
	js_haptic();
}

// ---- UDP byte tap ----------------------------------------------------------
// The HP-71B has no IR printer port; the Emu71 core never calls this. The
// ring is kept so the shared front-end printer surface stays uniform.
#include "../common/emu-web-output.inc"

// Serial: no serial hardware on the web (matching Android with no USB serial).
int openSerialPort(const TCHAR *serialPort) { (void) serialPort; return -1; }
int closeSerialPort(int serialPortId) { (void) serialPortId; return -1; }
int setSerialPortParameters(int serialPortId, int baudRate) { (void) serialPortId; (void) baudRate; return -1; }
int jniDetachCurrentThread(void) { return 0; }  /* no JVM on WASM */
int readSerialPort(int serialPortId, LPBYTE buffer, int nNumberOfBytesToRead) { (void) serialPortId; (void) buffer; (void) nNumberOfBytesToRead; return 0; }
int writeSerialPort(int serialPortId, LPBYTE buffer, int bufferSize) { (void) serialPortId; (void) buffer; (void) bufferSize; return 0; }
int serialPortPurgeComm(int serialPortId, int dwFlags) { (void) serialPortId; (void) dwFlags; return 0; }
int serialPortSetBreak(int serialPortId) { (void) serialPortId; return 0; }
int serialPortClearBreak(int serialPortId) { (void) serialPortId; return 0; }


// ---- lifecycle (from NativeLib_start / NativeLib_stop) -----------------

static DWORD dwThreadId;

extern void win32Init(void);
extern void lif71_clear_snapshot(void);

EMSCRIPTEN_KEEPALIVE
void start(void) {
	win32Init();							// shim init (prefix lengths, timers)
	chooseCurrentKmlMode = ChooseKmlMode_UNKNOWN;
	szChosenCurrentKml[0] = _T('\0');
	if (!bitmapMainScreen) {
		bitmapMainScreen = (jobject) emuweb_screen_create(1, 1);
		AndroidBitmap_getInfo(NULL, bitmapMainScreen, &androidBitmapInfo);
	}

	InitializeCriticalSection(&csGDILock);
	InitializeCriticalSection(&csLcdLock);
	InitializeCriticalSection(&csKeyLock);
	InitializeCriticalSection(&csTLock);
	InitializeCriticalSection(&csBitLock);
	InitializeCriticalSection(&csSlowLock);
	InitializeCriticalSection(&csDbgLock);

	GetCurrentDirectory(ARRAYSIZEOF(szCurrentDirectory), szCurrentDirectory);
	_tcscpy(szCurrentDirectory, _T(""));
	_tcscpy(szEmuDirectory, _T("assets/calculators/"));

	QueryPerformanceFrequency(&lFreq);

	hWnd = CreateWindow();
	hWindowDC = GetDC(hWnd);

	ZeroMemory(psExtPortData, sizeof(psExtPortData)); // port data
	szCurrentKml[0] = 0;					// no KML file selected
	SetSpeed(bRealSpeed);					// set speed

	hEventShutdn = CreateEvent(NULL, FALSE, FALSE, NULL);
	if (hEventShutdn == NULL) {
		AbortMessage(_T("Event creation failed."));
		return;
	}

	nState     = SM_RUN;					// init state must be <> nNextState
	nNextState = SM_INVALID;				// go into invalid state
	hThread = CreateThread(NULL, 0, (LPTHREAD_START_ROUTINE) &WorkerThread, NULL,
	                       CREATE_SUSPENDED, &dwThreadId);
	if (hThread == NULL) {
		CloseHandle(hEventShutdn);
		AbortMessage(_T("Thread creation failed."));
		return;
	}

	soundEnabled = soundAvailable = SoundOpen(uWaveDevId);

	ResumeThread(hThread);					// start thread
	while (nState != nNextState) Sleep(0);	// wait for thread initialized
}

EMSCRIPTEN_KEEPALIVE
void stop(void) {
	SwitchToState(SM_RETURN);				// exit emulation thread

	ReleaseDC(hWnd, hWindowDC);
	DestroyWindow(hWnd);
	hWindowDC = NULL;
	hWnd = NULL;

	SoundClose();
	soundEnabled = FALSE;
}

// ---- input & rendering (from NativeLib_draw/buttonDown/... ) -----------

extern void draw();
extern void emuMainViewResize(void);
extern BOOL buttonDown(int x, int y);
extern void buttonUp(int x, int y);
extern void keyDown(int virtKey);
extern void keyUp(int virtKey);

EMSCRIPTEN_KEEPALIVE void drawScreen(void) { emuComposeScreen(); }
// ---- key edges the ROM has really seen --------------------------------------
// The HP-71B ROM debounces the keyboard: KEYSCN stores the scanned matrix at
// KEYSAV (nibble 0x2F46F - column, one bit per row) and confirms it on later
// scans. The core holds each key edge with Sleep(dwKeyMinDelay) (50 ms) of
// real time in KeyboardEvent. When the host starves the emulator that is not
// 50 ms for the calculator: its timers follow real time while its CPU did not
// run, so it sees the press and the release almost together and rejects the
// press as a bounce ("GAMA" for "GAMMA", a missing parenthesis, an ENDLINE
// that never arrives). emu71android waits for KEYSAV for Android IME taps
// (keyboard.c, bSyntheticKeyTap). The browser does it for every edge the core
// makes on its behalf, from the keyboard, the mouse or a key sequence a KMI
// mapping or KML macro produces: while an input export runs, the core's
// hold Sleep comes here (emuwebKeyHoldHook in the shim) and lasts until
// KEYSAV shows the edge and the calculator has lived dwKeyMinDelay of its
// own time since it. Calculator time is cycles run (at its authentic rate)
// while the CPU runs, real time while it sleeps with nothing pending, and
// nothing while it is starved (a wake-up is pending but it has not run).
// This applies only while the calculator is on and running. If KEYSAV does
// not follow, a press is held up to 2 s of calculator time (the ROM has to
// scan a key while it is down, and it can be busy for a few hundred ms, e.g.
// right after a module change); a release only 250 ms (a release the ROM
// has not scanned yet is still read correctly later, and ENDLINE may start a
// long command). 5 s of real time is the last resort.
extern VOID Npeek(BYTE *a, DWORD d, UINT s);
extern DWORD dwSaturnCycles;                // CPU cycles per 1/16384 s at authentic speed
extern DWORD dwKeyMinDelay;                 // keyboard.c: minimum key hold in ms
extern BOOL (*emuwebKeyHoldHook)(int ms);
static unsigned keyWaitStats[6];            // seen, rom busy, real-time cap, edges, max ms, last ms
static int inputDepth;                      // > 0 while an input export runs
static WORD heldRows[4];                    // key matrix after the previous hold
// Trace of the last key edges (diagnostics; emuKeyTrace() returns JSON).
typedef struct {
	DWORD t, waited;                        // real ms: when the wait ended, how long it took
	float lived;                            // calculator ms lived since the edge
	char src, outcome;                      // src d/u = key down/up, b/B = button down/up;
	int key;                                // outcome S seen, B ROM busy, C cap, X stopped,
	                                        // E export entered (lived = nState), N hold declined
	BYTE shutdn, wake;                      // CPU asleep / wake pending when the wait ended
	BYTE hst;                               // Chipset.HST (bit 3 MP: module pulled)
	WORD rows[4];                           // live key matrix (Keyboard_Row)
	BYTE keysav[14];                        // KEYSAV nibbles after the wait
} KeyTraceEntry;
static KeyTraceEntry keyTrace[128];
static unsigned keyTraceCount;
static char traceSrc = '?';
static int traceKey;

static void traceEntry(char outcome, float lived, DWORD waited) {
	KeyTraceEntry *e = &keyTrace[keyTraceCount++ % ARRAYSIZEOF(keyTrace)];
	e->t = timeGetTime();
	e->waited = waited;
	e->lived = lived;
	e->src = traceSrc;
	e->key = traceKey;
	e->outcome = outcome;
	e->shutdn = Chipset.Shutdn ? 1 : 0;
	e->wake = (BYTE) (((Chipset.bShutdnWake ? 1 : 0))
	                  | ((Chipset.dd[MASTER].IORam[DD1CTL & 0xFF] & DON) ? 2 : 0));   // bit 1: display on
	e->hst = Chipset.HST;
	for (UINT out = 0; out < 4; ++out) e->rows[out] = (WORD) Chipset.Keyboard_Row[out];
	for (UINT col = 0; col < 14; ++col) { BYTE n; Npeek(&n, 0x2F46F - col, 1); e->keysav[col] = n & 0xF; }
}
static pthread_t inputThread;               // ... on this thread (the page's)

static BOOL keysavMatchesMatrix(void) {
	for (UINT col = 0; col < 14; ++col) {
		BYTE saved;
		Npeek(&saved, 0x2F46F - col, 1);
		BYTE live = 0;
		for (UINT out = 0; out < 4; ++out)
			if (Chipset.Keyboard_Row[out] & (1u << col)) live |= (BYTE) (1u << out);
		if ((saved & 0xF) != live) return FALSE;
	}
	return TRUE;
}

static BOOL calculatorRunning(void) {
	return nState == SM_RUN && bDocumentAvail
	       && (Chipset.dd[MASTER].IORam[DD1CTL & 0xFF] & DON) != 0;
}

static BOOL holdKeyEdge(int ms) {
	if (inputDepth <= 0 || !pthread_equal(pthread_self(), inputThread) || ms != (int) dwKeyMinDelay)
		return FALSE;                       // any other Sleep: the shim's own
	BOOL press = FALSE;                     // a key went down in this edge
	BOOL on = FALSE;
	for (UINT out = 0; out < 4; ++out) {
		WORD row = (WORD) Chipset.Keyboard_Row[out];
		if (row & ~heldRows[out]) press = TRUE;
		if ((row ^ heldRows[out]) & 0x8000) on = TRUE;
		heldRows[out] = (WORD) Chipset.Keyboard_Row[out];
	}
	if (on || !calculatorRunning()) {       // ON is handled outside the ROM scan
		traceEntry('N', (float) nState, 0);
		return FALSE;
	}
	BOOL (*hook)(int) = emuwebKeyHoldHook;
	emuwebKeyHoldHook = NULL;               // our own Sleep(1) below is a plain one
	const double cyclesPerMs = dwSaturnCycles * 16.384;
	const double unseenLimit = press ? 2000 : 250;
	DWORD started = timeGetTime(), last = started;
	QWORD lastCycles = (QWORD) Chipset.cycles;
	double lived = 0;                       // calculator ms since the edge
	BOOL seen = FALSE;
	++keyWaitStats[3];
	for (;;) {
		Sleep(1);
		DWORD now = timeGetTime();
		QWORD cycles = (QWORD) Chipset.cycles;
		if (cycles != lastCycles) lived += (double) (cycles - lastCycles) / cyclesPerMs;
		else if (Chipset.Shutdn && !Chipset.bShutdnWake) lived += (double) (now - last);
		lastCycles = cycles;
		last = now;
		if (!calculatorRunning()) break;
		// Leave time for ROM debounce after the scan acknowledges this edge.
		// Time spent waiting for the scan does not count towards the hold.
		if (!seen && keysavMatchesMatrix()) {
			seen = TRUE;
			lived = 0;
		}
		if (seen && lived >= ms && now - started >= (DWORD) ms) { ++keyWaitStats[0]; break; }
		if (!seen && lived >= unseenLimit) { ++keyWaitStats[1]; break; }
		if (now - started >= 5000) { ++keyWaitStats[2]; break; }
	}
	keyWaitStats[5] = timeGetTime() - started;
	if (keyWaitStats[5] > keyWaitStats[4]) keyWaitStats[4] = keyWaitStats[5];
	traceEntry(!calculatorRunning() ? 'X' : (seen && lived >= ms && timeGetTime() - started >= (DWORD) ms) ? 'S' : !seen && lived >= unseenLimit ? 'B' : 'C',
	           (float) lived, keyWaitStats[5]);
	emuwebKeyHoldHook = hook;
	return TRUE;
}

EMSCRIPTEN_KEEPALIVE unsigned emuKeyWaitStat(int i) { return i >= 0 && i < 6 ? keyWaitStats[i] : 0; }

EMSCRIPTEN_KEEPALIVE const char *emuKeyTrace(void) {
	static char buf[128 * 160 + 16];
	char *p = buf, *end = buf + sizeof buf;
	unsigned n = keyTraceCount < ARRAYSIZEOF(keyTrace) ? keyTraceCount : ARRAYSIZEOF(keyTrace);
	p += snprintf(p, end - p, "[");
	for (unsigned i = 0; i < n; ++i) {
		const KeyTraceEntry *e = &keyTrace[(keyTraceCount - n + i) % ARRAYSIZEOF(keyTrace)];
		char ks[15];
		for (UINT col = 0; col < 14; ++col) ks[col] = "0123456789ABCDEF"[e->keysav[col]];
		ks[14] = 0;
		p += snprintf(p, end - p, "%s{\"t\":%u,\"src\":\"%c\",\"key\":%d,\"out\":\"%c\",\"lived\":%.1f,"
		              "\"waited\":%u,\"sd\":%u,\"wk\":%u,\"hst\":%u,\"rows\":\"%04X %04X %04X %04X\",\"keysav\":\"%s\"}",
		              i ? "," : "", e->t, e->src, e->key, e->outcome, e->lived, e->waited, e->shutdn, e->wake, e->hst,
		              e->rows[0], e->rows[1], e->rows[2], e->rows[3], ks);
		if (end - p < 200) break;
	}
	snprintf(p, end - p, "]");
	return buf;
}

#define INPUT(src, key, stmt) do { emuwebKeyHoldHook = holdKeyEdge; inputThread = pthread_self(); \
	traceSrc = (src); traceKey = (key); traceEntry('E', (float) nState, 0); \
	++inputDepth; stmt; --inputDepth; } while (0)

EMSCRIPTEN_KEEPALIVE int  emuButtonDown(int x, int y) { BOOL hit = FALSE; INPUT('b', x * 10000 + y, hit = buttonDown(x, y)); return hit ? 1 : 0; }
EMSCRIPTEN_KEEPALIVE void emuButtonUp(int x, int y) { INPUT('B', x * 10000 + y, buttonUp(x, y)); }
EMSCRIPTEN_KEEPALIVE void emuKeyDown(int virtKey) { INPUT('d', virtKey, keyDown(virtKey)); }
EMSCRIPTEN_KEEPALIVE void emuKeyUp(int virtKey) { INPUT('u', virtKey, keyUp(virtKey)); }

// ---- state accessors (from the NativeLib getters) ----------------------

EMSCRIPTEN_KEEPALIVE int   isDocumentAvailable(void) { return bDocumentAvail ? 1 : 0; }
EMSCRIPTEN_KEEPALIVE int   getState(void) { return nState; }
EMSCRIPTEN_KEEPALIVE int   getCurrentModel(void) { return cCurrentRomType; }
EMSCRIPTEN_KEEPALIVE int   getGlobalColor(void) { return (int) dwTColor; }
EMSCRIPTEN_KEEPALIVE int   getMacroState(void) { return nMacroState; }
EMSCRIPTEN_KEEPALIVE int   getScreenPositionX(void) { return nLcdX - nBackgroundX; }
EMSCRIPTEN_KEEPALIVE int   getScreenPositionY(void) { return nLcdY - nBackgroundY; }
EMSCRIPTEN_KEEPALIVE int   getScreenWidth(void) { INT w, h; GetSizeLcdBitmap(&w, &h); return w; }
EMSCRIPTEN_KEEPALIVE int   getScreenHeight(void) { INT w, h; GetSizeLcdBitmap(&w, &h); return h; }

#ifndef EMUWEB_LITE
EMSCRIPTEN_KEEPALIVE const char *getKMLLog(void) { return szKmlLog; }
#endif
EMSCRIPTEN_KEEPALIVE const char *getKMLTitle(void) { return szKmlTitle; }
EMSCRIPTEN_KEEPALIVE const char *getCurrentFilename(void) { return szCurrentFilename; }
EMSCRIPTEN_KEEPALIVE const char *getCurrentKml(void) { return szCurrentKml; }
EMSCRIPTEN_KEEPALIVE void setCurrentKml(const char *kml) { _tcscpy(szCurrentKml, kml); }
EMSCRIPTEN_KEEPALIVE const char *getEmuDirectory(void) { return szEmuDirectory; }
EMSCRIPTEN_KEEPALIVE void setEmuDirectory(const char *dir) {
	_tcscpy(szEmuDirectory, dir);
}

// Shared screen buffer access for the JS blitter.
EMSCRIPTEN_KEEPALIVE void *screenBuffer(void) {
	return bitmapMainScreen ? ((WebScreen *) bitmapMainScreen)->pixels : NULL;
}
EMSCRIPTEN_KEEPALIVE int screenStride(void) {
	return bitmapMainScreen ? ((WebScreen *) bitmapMainScreen)->stride : 0;
}

// ---- document lifecycle (from NativeLib_onFileNew/Open/Save/Close) -----

EMSCRIPTEN_KEEPALIVE
int emuFileNew(const char *kmlFilename, const char *kmlFolder) {
	lif71_clear_snapshot();
	if (bDocumentAvail) {
		SwitchToState(SM_INVALID);
		if (bAutoSave) SaveDocument();
	}

	TCHAR previousKml[MAX_PATH], previousDirectory[MAX_PATH];
	_tcscpy(previousKml, szCurrentKml);
	_tcscpy(previousDirectory, szEmuDirectory);
	if (bDocumentAvail && _tcsncmp(szCurrentKml, _T("document:"), 9) != 0) {
		// Core SaveBackup must retain the old dependency directory, too.
		char qualified[MAX_PATH];
		int len = snprintf(qualified, sizeof qualified, "document:%s%s|%s",
		                   previousDirectory[0] == '/' ? "" : "/", previousDirectory, previousKml);
		if (len < 0 || len >= sizeof qualified) { SwitchToState(SM_RUN); return FALSE; }
		_tcscpy(szCurrentKml, qualified);
	}

	chooseCurrentKmlMode = ChooseKmlMode_FILE_NEW;
	_tcscpy(szChosenCurrentKml, kmlFilename ? kmlFilename : _T(""));

	if (kmlFolder && kmlFolder[0]) {
		_tcscpy(szEmuDirectory, kmlFolder);
	} else {
		_tcscpy(szEmuDirectory, _T("assets/calculators/"));
	}

	TRACE("emuFileNew: NewDocument enter");
	BOOL result = NewDocument();
	TRACE("emuFileNew: NewDocument -> %d", (int) result);

	chooseCurrentKmlMode = ChooseKmlMode_UNKNOWN;
	if (!result && bDocumentAvail) {
		_tcscpy(szCurrentKml, previousKml);
		_tcscpy(szEmuDirectory, previousDirectory);
	}


	if (result) {
		emu71WebCalibrateSound();
		emuMainViewResize();
		TRACE("emuFileNew: resize %dx%d", nBackgroundW, nBackgroundH);
		draw();
		if (bStartupBackup) SaveBackup();	// make a RAM backup at startup
		if (pbyRom) {
			TRACE("emuFileNew: SwitchToState(SM_RUN)");
			SwitchToState(SM_RUN);
			TRACE("emuFileNew: running");
		}
	}
	if (!result && bDocumentAvail && pbyRom)
		SwitchToState(SM_RUN);				// failed New: resume old document
	return result;
}

EMSCRIPTEN_KEEPALIVE
int emuFileOpen(const char *stateFilename, const char *kmlFolder) {
	lif71_clear_snapshot();
	TRACE("emuFileOpen: pause");
	if (bDocumentAvail) {
		SwitchToState(SM_INVALID);
		if (bAutoSave) SaveDocument();
	}
	_tcscpy(szBufferFilename, stateFilename);

	TCHAR previousKml[MAX_PATH], previousDirectory[MAX_PATH];
	_tcscpy(previousKml, szCurrentKml);
	_tcscpy(previousDirectory, szEmuDirectory);
	if (bDocumentAvail && _tcsncmp(szCurrentKml, _T("document:"), 9) != 0) {
		// Core SaveBackup must retain the old dependency directory, too.
		char qualified[MAX_PATH];
		int len = snprintf(qualified, sizeof qualified, "document:%s%s|%s",
		                   previousDirectory[0] == '/' ? "" : "/", previousDirectory, previousKml);
		if (len < 0 || len >= sizeof qualified) { SwitchToState(SM_RUN); return FALSE; }
		_tcscpy(szCurrentKml, qualified);
	}

	chooseCurrentKmlMode = ChooseKmlMode_FILE_OPEN;
	if (kmlFolder && kmlFolder[0]) {
		_tcscpy(szEmuDirectory, kmlFolder);
		chooseCurrentKmlMode = ChooseKmlMode_FILE_OPEN_WITH_FOLDER;
	} else {
		// Embedded asset folder.
		_tcscpy(szEmuDirectory, _T("assets/calculators/"));
	}

	kmlFileNotFound = FALSE;
	lastKMLFilename[0] = _T('\0');
	TRACE("emuFileOpen: OpenDocument enter");
	BOOL result = OpenDocument(szBufferFilename);
	TRACE("emuFileOpen: OpenDocument -> %d", result);
	chooseCurrentKmlMode = ChooseKmlMode_UNKNOWN;
	if (!result && bDocumentAvail) {
		_tcscpy(szCurrentKml, previousKml);
		_tcscpy(szEmuDirectory, previousDirectory);
	}

	emuMainViewResize();
	TRACE("emuFileOpen: resume");
	if (result) emu71WebCalibrateSound();
	if (result && pbyRom) {
		// A saved key press has no matching host key-up after reopening.
		ZeroMemory(Chipset.Keyboard_Row, sizeof Chipset.Keyboard_Row);
		Chipset.IR15X = 0;
		ScanKeyboard(TRUE, FALSE);
		ReloadButtons(Chipset.Keyboard_Row, ARRAYSIZEOF(Chipset.Keyboard_Row));
		SwitchToState(SM_RUN);
	}
	draw();
	if (securityExceptionOccured) {
		securityExceptionOccured = FALSE;
		result = -2;
	}
	if (kmlFileNotFound) {
		kmlFileNotFound = FALSE;
		result = -3;
	}
	if (result != 1 && bDocumentAvail && pbyRom)
		SwitchToState(SM_RUN);				// failed Open: resume old document
	return result;
}

EMSCRIPTEN_KEEPALIVE
int emuFileSave(void) {
	// szBufferFilename must be set before calling this (open or saveAs).
	BOOL result = FALSE;
	if (bDocumentAvail) {
		SwitchToState(SM_INVALID);
		result = SaveDocument();
		SwitchToState(SM_RUN);
	}
	return result;
}

EMSCRIPTEN_KEEPALIVE
int emuFileSaveAs(const char *newStateFilename) {
	BOOL result = FALSE;
	if (bDocumentAvail) {
		SwitchToState(SM_INVALID);
		_tcscpy(szBufferFilename, newStateFilename);
		result = SaveDocumentAs(szBufferFilename);
		SwitchToState(SM_RUN);
	}
	return result;
}

EMSCRIPTEN_KEEPALIVE
int emuFileClose(void) {
	lif71_clear_snapshot();
	if (bDocumentAvail) {
		SwitchToState(SM_INVALID);
		if (bAutoSave) SaveDocument();
		ResetDocument();
		SetWindowTitle(NULL);
		szKmlTitle[0] = _T('\0');
		emuMainViewResize();
		draw();
		return TRUE;
	}
	return FALSE;
}

EMSCRIPTEN_KEEPALIVE void emuStackCopy(void) { OnStackCopy(); }
EMSCRIPTEN_KEEPALIVE void emuStackPaste(void) { OnStackPaste(); }

// ---- engine debugger hooks ----------------------------------------------
// CheckBreakpoint / NotifyDebugger / DisableDebugger now come real from the
// shared shim/emscripten/emu-debug.c (the side pane's Debugger tab).

// ---- Emu71 extras (from emu-jni.c onViewReset / setConfiguration) -------

EMSCRIPTEN_KEEPALIVE
void emuSyncClock(void) {
	if (nState != SM_RUN)
		return;
	SwitchToState(SM_SLEEP);
	SetHPTime();
	SwitchToState(SM_RUN);
}

EMSCRIPTEN_KEEPALIVE
void emuViewReset(void) {
	lif71_clear_snapshot();
	if (nState != SM_RUN)
		return;
	SwitchToState(SM_SLEEP);
	CpuReset();								// register setting after Cpu Reset
	SwitchToState(SM_RUN);
}

// Same keys as NativeLib_setConfiguration; the web UI has no HP-IL transport
// (no TCP sockets in the browser), so only CPU speed is exposed.
EMSCRIPTEN_KEEPALIVE
void emuSetRealSpeed(int realSpeed) {
	bAutoSave = FALSE;
	bAutoSaveOnExit = FALSE;
	bAlwaysDisplayLog = TRUE;
	bRealSpeed = (BOOL) realSpeed;
	SetSpeed(bRealSpeed);
}
