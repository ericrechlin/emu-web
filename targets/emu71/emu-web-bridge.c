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
#include "../../shim/emscripten/snapshot.h"
#include "../../shim/emscripten/run-state.h"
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


// The page asks before Paste. The core presses ON when no cursor blinks, and ON
// breaks off a running command, a COPY to a disk for example. So Paste may go
// ahead with a calculator that is off, that has the cursor in a line, or that
// shows a text until a key is pressed while no program runs. The mark for that
// text also stays through the statements after DISP, so the ROM must rest where
// it waits for the key and not in a WAIT or a COPY.
EMSCRIPTEN_KEEPALIVE int emuPasteReady(void)
{
	const BYTE control = Chipset.dd[MASTER].IORam[DD1CTL & 0xFF];
	const DWORD status = 0x2F475;				// DSPSTA

	if (!(control & DON)) return 1;
	if (control & WKE) return !(Read2(status + 4) & 0x04);	// CurOff
	return !(Chipset.ST[3] & 0x2) && (Read2(status + 5) & 0x04) &&	// PgmRun, KeyWait
		Chipset.Shutdn && Chipset.rstk[(Chipset.rstkp - 1) & 7] == 0x0214C;
}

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
// (keyboard.c, bSyntheticKeyTap). The browser does it for every edge, wherever
// it comes from: the linker sends each call of KeyboardEvent from the rest of
// the program (KML buttons, the Emu71/DOS keyboard and key hints of the Large
// Screen, Load Program, Paste) to __wrap_KeyboardEvent below. Inside it, the
// core's hold Sleep comes to holdKeyEdge (emuwebKeyHoldHook in the shim) and
// lasts until KEYSAV shows the edge and the calculator has lived dwKeyMinDelay
// of its own time since it. Calculator time is cycles run (at its authentic
// rate) while the CPU runs, real time while it sleeps with nothing pending, and
// nothing while it is starved (a wake-up is pending but it has not run).
// ON is the ON line and, as ATTN, the first key of row 0. The line alone wakes
// the CPU, but only a scanned ATTN clears a message or a command line, so ON is
// held until KEYSAV shows that key. The ON line without the key (Load Program
// and Paste, when the calculator is off) is not in KEYSAV: it is held until the
// ROM has read the input register with it (__wrap_ScanKeyboard).
// This applies only while the calculator runs and, for all keys but ON, is on.
// If the ROM does not follow, a press is held up to 2 s of calculator time (the
// ROM has to scan a key while it is down, and it can be busy for a few hundred
// ms, e.g. right after a module change); a release only 250 ms (ENDLINE may
// start a long command). Calculator time alone would end at once at maximum
// speed, but the ROM waits for 8 steps of its 512 Hz timer before it scans, and
// that runs on real time: so the timer must have made TIMER_STEPS as well.
// 5 s of real time is the last resort.
extern VOID Npeek(BYTE *a, DWORD d, UINT s);
extern DWORD dwSaturnCycles;                // CPU cycles per 1/16384 s at authentic speed
extern DWORD dwKeyMinDelay;                 // keyboard.c: minimum key hold in ms
extern BOOL (*emuwebKeyHoldHook)(int ms);
static unsigned keyWaitStats[8];            // seen, rom busy, real-time cap, edges, max ms, last ms,
                                            // edges that met a scan, and those it did not end for
#define TIMER_STEPS 64                      // 125 ms when the timer is on time
static int inputDepth;                      // > 0 while an input export runs
// The edges now inside the core's KeyboardEvent, each on the stack of its
// caller. The list is one per thread; the threads of the cooperative build are
// fibers that share it, so an edge also knows its owner.
typedef struct KeyEdge {
	struct KeyEdge *next;
	pthread_t owner;
	BOOL on, attn, press, held;             // attn: ON with its key in the matrix; held: its hold has begun
	unsigned reads, scans;                  // onReads[press] and rowReads before the change
	double limit;                           // calculator ms to wait for the ROM
} KeyEdge;
static __thread KeyEdge *edges;
static volatile unsigned onReads[2];        // the ROM read the input register with ON up, down
static volatile unsigned rowReads;          // KEYSCN read a row of keys
// The first part of KEYSCN reads the rows and stores them at KEYSAV. While ON is
// down the ROM stays in the rest of it, so KeyscnBusy() is no measure for ON.
#define ROWS_FIRST 0x00D4D
#define ROWS_END   0x00DC6
static BOOL rowsBusy(void) {
	const DWORD pc = Chipset.pc;
	return pc >= ROWS_FIRST && pc < ROWS_END && KeyscnRom();
}
// Trace of the last key edges (diagnostics; emuKeyTrace() returns JSON).
typedef struct {
	DWORD t, waited;                        // real ms: when the wait ended, how long it took
	float lived;                            // calculator ms lived since the edge
	char src, outcome;                      // src d/u = key down/up, b/B = button down/up, k/K = any other;
	int key;                                // outcome S seen, B ROM busy, C cap, X stopped,
	                                        // s/b the release before the same key: seen, not seen,
	                                        // E export entered (lived = nState), N hold declined,
	                                        // F first ON of a new calculator, before it goes down
	BYTE shutdn, wake;                      // CPU asleep / wake pending when the wait ended
	unsigned steps;                         // steps of the 512 Hz timer during the wait
	BYTE hst;                               // Chipset.HST (bit 3 MP: module pulled)
	WORD rows[4];                           // live key matrix (Keyboard_Row)
	BYTE keysav[14];                        // KEYSAV nibbles after the wait
} KeyTraceEntry;
static KeyTraceEntry keyTrace[128];
static unsigned keyTraceCount;
static char traceSrc = '?';
static int traceKey;

static void traceEntry(char outcome, float lived, DWORD waited, unsigned steps) {
	KeyTraceEntry *e = &keyTrace[keyTraceCount++ % ARRAYSIZEOF(keyTrace)];
	e->t = timeGetTime();
	e->waited = waited;
	e->lived = lived;
	e->steps = steps;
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

// ATTN alone: with ON down the ROM also saves a bit of the ON line in this nibble.
static BOOL attnMatchesMatrix(void) {
	BYTE saved;
	Npeek(&saved, 0x2F46F, 1);
	return (saved & 1) == (Chipset.Keyboard_Row[0] & 1);
}

static BOOL calculatorRunning(BOOL on) {
	return nState == SM_RUN && bDocumentAvail
	       && (on || (Chipset.dd[MASTER].IORam[DD1CTL & 0xFF] & DON) != 0);   // ON also switches it on
}

// Asleep with nothing pending: the ROM scans no key before the next one goes down.
static BOOL cpuRests(void) { return Chipset.Shutdn && !Chipset.bShutdnWake && !Chipset.SoftInt; }

static BYTE timerNibble(void) { BYTE n; Npeek(&n, TIMER1, 1); return n & 0xF; }

// Wait until the ROM has taken the keyboard as it is (ON: has read it), and
// then until `ms` have passed. The edge's limit is calculator time, and the
// timer has to make its steps too. Returns the calculator time of the wait.
static double waitForRom(const KeyEdge *edge, int ms, char seenMark, char unseenMark) {
	const BOOL on = edge->on;
	// A press counts only after a key scan that began after it: KEYSAV can still
	// show the key from before (ON after the key that switched the calculator off).
	const BOOL scan = ms != 0 && edge->press && (!on || edge->attn) && KeyscnRom();
	const double cyclesPerMs = dwSaturnCycles * 16.384;
	DWORD started = timeGetTime(), last = started;
	QWORD lastCycles = (QWORD) Chipset.cycles;
	BYTE nibble = timerNibble();
	unsigned steps = 0;
	BOOL seen = FALSE;
	char outcome = 0;
	double lived = 0, before = 0;           // calculator ms since the edge or since it was seen, and until then
	while (!outcome) {
		Sleep(1);
		DWORD now = timeGetTime();
		QWORD cycles = (QWORD) Chipset.cycles;
		BYTE next = timerNibble();
		steps += (nibble - next) & 0xF;     // it counts down
		nibble = next;
		if (cycles != lastCycles) lived += (double) (cycles - lastCycles) / cyclesPerMs;
		else if (Chipset.Shutdn && !Chipset.bShutdnWake) lived += (double) (now - last);
		lastCycles = cycles;
		last = now;
		// Leave time for ROM debounce after the scan acknowledges this edge.
		// Time spent waiting for the scan does not count towards the hold.
		// While ON is down the ROM reads the keys itself (ON and / is INIT) and starts
		// no other scan: a key beside ON is never stored, and is held `ms` only.
		if (!seen && ((!on && Chipset.IR15X) || (!rowsBusy() && (!scan || rowReads != edge->scans)
		    && (edge->attn ? attnMatchesMatrix() : on ? onReads[edge->press] != edge->reads : keysavMatchesMatrix())))) {
			seen = TRUE;
			before = lived;
			lived = 0;
		}
		if (!calculatorRunning(on)) outcome = 'X';
		else if (seen && lived >= ms && now - started >= (DWORD) ms) outcome = seenMark;
		else if (!seen && ms == 0 && cpuRests()) outcome = unseenMark;
		else if (!seen && lived >= edge->limit && steps >= TIMER_STEPS) outcome = unseenMark;
		else if (now - started >= 5000) outcome = 'C';
	}
	DWORD took = timeGetTime() - started;
	++keyWaitStats[3];
	if (outcome == seenMark) ++keyWaitStats[0];
	else if (outcome == unseenMark) ++keyWaitStats[1];
	else if (outcome == 'C') ++keyWaitStats[2];
	keyWaitStats[5] = took;
	if (took > keyWaitStats[4]) keyWaitStats[4] = took;
	traceEntry(outcome, (float) lived, took, steps);
	return before + lived;
}

static BOOL holdKeyEdge(int ms) {
	KeyEdge *edge = edges;
	while (edge && !pthread_equal(edge->owner, pthread_self())) edge = edge->next;
	if (!edge || edge->held || ms != (int) dwKeyMinDelay)
		return FALSE;                       // any other Sleep: the shim's own
	edge->held = TRUE;                      // the Sleep(1) of the wait is a plain one
	if (!calculatorRunning(edge->on)) {
		traceEntry('N', (float) nState, 0, 0);
		return FALSE;
	}
	waitForRom(edge, ms, 'S', 'B');
	return TRUE;
}

// Does KEYSAV still show this key, although it is up?
static BOOL releaseUnseen(UINT out, UINT in) {
	if (out >= ARRAYSIZEOF(Chipset.Keyboard_Row) || (Chipset.Keyboard_Row[out] & in)) return FALSE;
	for (UINT col = 0; col < 14; ++col) {
		BYTE saved;
		Npeek(&saved, 0x2F46F - col, 1);
		if ((in & (1u << col)) && (saved & (1u << out))) return TRUE;
	}
	return FALSE;
}

// A new calculator starts by itself, for up to a second, and then its CPU
// sleeps. After an ON pressed before that, letters typed right behind it were
// lost. So the first ON of a new calculator waits until the CPU sleeps, at most
// 5 s. The page gets no event while a call is running: the keys that follow
// come after it, in order.
static BOOL firstStart;                     // no ON yet since File New

static void waitForFirstStart(void) {
	const DWORD started = timeGetTime();
	firstStart = FALSE;
	while (nState == SM_RUN && !cpuRests() && timeGetTime() - started < 5000) Sleep(1);
	traceEntry('F', 0, timeGetTime() - started, 0);
}

// Every key edge of the program passes here (linked with --wrap=KeyboardEvent).
extern VOID __real_KeyboardEvent(BOOL bPress, UINT out, UINT in);
VOID __wrap_KeyboardEvent(BOOL bPress, UINT out, UINT in) {
	const BOOL on = (in & 0x8000) != 0, press = bPress != 0;
	if (firstStart && on && press) waitForFirstStart();
	KeyEdge edge = { NULL, pthread_self(), on, on && out == 0 && (in & 1), press, FALSE, 0, 0, press ? 2000 : 250 };
	if (!inputDepth) {                      // not from an input export
		traceSrc = bPress ? 'k' : 'K';
		traceKey = (int) (out << 16 | in);
	}
	// The same key again, and the ROM has not seen it let go: KEYSAV would show
	// this press at once, and the ROM would never know that there were two. The
	// release gets its time first, out of the time this press has, unless the
	// CPU sleeps or ON is down: it would not look (ON after the key that switched
	// it off).
	if (press && calculatorRunning(on) && !cpuRests() && !Chipset.IR15X && releaseUnseen(out, in)) {
		edge.limit = 1000;
		const double left = 2000 - waitForRom(&edge, 0, 's', 'b');
		edge.limit = left > 1000 ? left : 1000;
	}
	if (nState == SM_RUN && rowsBusy()) {   // the scan reads row by row: no key changes in the middle, up or down
		++keyWaitStats[6];
		for (int i = 0; i < 40 && nState == SM_RUN && rowsBusy(); ++i) Sleep(1);
		if (rowsBusy()) ++keyWaitStats[7];
	}
	edge.reads = onReads[press];            // before the change: any read that follows sees it
	edge.scans = rowReads;
	emuwebKeyHoldHook = holdKeyEdge;
	edge.next = edges;
	edges = &edge;
	__real_KeyboardEvent(bPress, out, in);
	KeyEdge **link = &edges;
	while (*link != &edge) link = &(*link)->next;
	*link = edge.next;
}

// The CPU reads the input register (A=IN, C=IN; linked with --wrap=ScanKeyboard).
extern VOID __real_ScanKeyboard(BOOL bActive, BOOL bReset);
VOID __wrap_ScanKeyboard(BOOL bActive, BOOL bReset) {
	__real_ScanKeyboard(bActive, bReset);
	if (bActive && !bReset && Chipset.out != 0) ++onReads[(Chipset.in & 0x8000) != 0];
	if (bActive && !bReset && rowsBusy()) ++rowReads;
}

EMSCRIPTEN_KEEPALIVE unsigned emuKeyWaitStat(int i) { return i >= 0 && i < (int) ARRAYSIZEOF(keyWaitStats) ? keyWaitStats[i] : 0; }

EMSCRIPTEN_KEEPALIVE const char *emuKeyTrace(void) {
	static char buf[128 * 180 + 16];
	char *p = buf, *end = buf + sizeof buf;
	unsigned n = keyTraceCount < ARRAYSIZEOF(keyTrace) ? keyTraceCount : ARRAYSIZEOF(keyTrace);
	p += snprintf(p, end - p, "[");
	for (unsigned i = 0; i < n; ++i) {
		const KeyTraceEntry *e = &keyTrace[(keyTraceCount - n + i) % ARRAYSIZEOF(keyTrace)];
		char ks[15];
		for (UINT col = 0; col < 14; ++col) ks[col] = "0123456789ABCDEF"[e->keysav[col]];
		ks[14] = 0;
		p += snprintf(p, end - p, "%s{\"t\":%u,\"src\":\"%c\",\"key\":%d,\"out\":\"%c\",\"lived\":%.1f,"
		              "\"waited\":%u,\"steps\":%u,\"sd\":%u,\"wk\":%u,\"hst\":%u,\"rows\":\"%04X %04X %04X %04X\",\"keysav\":\"%s\"}",
		              i ? "," : "", e->t, e->src, e->key, e->outcome, e->lived, e->waited, e->steps, e->shutdn, e->wake, e->hst,
		              e->rows[0], e->rows[1], e->rows[2], e->rows[3], ks);
		if (end - p < 200) break;
	}
	snprintf(p, end - p, "]");
	return buf;
}

#define INPUT(src, key, stmt) do { \
	traceSrc = (src); traceKey = (key); traceEntry('E', (float) nState, 0, 0); \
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
			firstStart = TRUE;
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
		firstStart = FALSE;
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
		const int live = SnapshotBegin();
		if (live == SNAPSHOT_REFUSED) return FALSE;
		if (!live) SwitchToState(SM_INVALID);
		result = SaveDocument();
		if (live) SnapshotEnd(); else SwitchToState(SM_RUN);
	}
	return result;
}

EMSCRIPTEN_KEEPALIVE
int emuFileSaveAs(const char *newStateFilename) {
	BOOL result = FALSE;
	if (bDocumentAvail) {
		const int live = SnapshotBegin();
		if (live == SNAPSHOT_REFUSED) return FALSE;
		if (!live) SwitchToState(SM_INVALID);
		_tcscpy(szBufferFilename, newStateFilename);
		result = SaveDocumentAs(szBufferFilename);
		if (live) SnapshotEnd(); else SwitchToState(SM_RUN);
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

EMSCRIPTEN_KEEPALIVE void emuStackCopy(void) { if (!HeldByDebugger()) OnStackCopy(); }
EMSCRIPTEN_KEEPALIVE void emuStackPaste(void) { if (!HeldByDebugger()) OnStackPaste(); }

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
