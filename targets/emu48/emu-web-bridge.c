// emu-web bridge for the Emu42 target — WebAssembly replacement for the
// Android emu-jni.c UI bridge (dgis/emu42android, Régis Cosnier, GPL).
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
#include "emu.h"
#include "core/io.h"
#include "core/kml.h"
#include "emu-web-cards.h"
#include "emu-web-flash.h"
#include "win32-layer.h"
#include <emscripten.h>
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

EM_JS(int, js_choose_kml_for_type, (int chipsetType, int is48G, int bufPtr, int bufLen), {
	// Synchronous catalog lookup; returns 1 and writes the KML filename.
	if (!globalThis.emuBridge || !globalThis.emuBridge.chooseKmlForType)
		return 0;
	var name = globalThis.emuBridge.chooseKmlForType(chipsetType, is48G);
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

extern void emuInvalidateFaceKey(void);

void mainViewResizeCallback(int x, int y) {
    emuInvalidateFaceKey();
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
	if (!lastKMLFilename[0] && !WebFlashRomMismatch() &&
		js_choose_kml_for_type(chipsetType, Is48G(), (int) (intptr_t) lastKMLFilename, MAX_PATH)) {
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
#if EMUXX == 28
	InitializeCriticalSection(&csTLock);
#else
	InitializeCriticalSection(&csIOLock);
	InitializeCriticalSection(&csT1Lock);
	InitializeCriticalSection(&csT2Lock);
#endif
#if EMUXX == 48
	InitializeCriticalSection(&csTxdLock);
	InitializeCriticalSection(&csRecvLock);
#endif
	InitializeCriticalSection(&csSlowLock);
	InitializeCriticalSection(&csDbgLock);

	GetCurrentDirectory(ARRAYSIZEOF(szCurrentDirectory), szCurrentDirectory);
	_tcscpy(szCurrentDirectory, _T(""));
	_tcscpy(szEmuDirectory, _T("assets/calculators/"));

	QueryPerformanceFrequency(&lFreq);

	hWnd = CreateWindow();
	hWindowDC = GetDC(hWnd);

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

	idDdeInst = 0;							// DDE server is a no-op shim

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
extern BOOL buttonDown(int x, int y);
extern void buttonUp(int x, int y);
extern void keyDown(int virtKey);
extern void keyUp(int virtKey);

EMSCRIPTEN_KEEPALIVE void drawScreen(void) { emuComposeScreen(); }
EMSCRIPTEN_KEEPALIVE int  emuButtonDown(int x, int y) { return buttonDown(x, y) ? 1 : 0; }
EMSCRIPTEN_KEEPALIVE void emuButtonUp(int x, int y) { buttonUp(x, y); }
EMSCRIPTEN_KEEPALIVE void emuKeyDown(int virtKey) { keyDown(virtKey); }


EMSCRIPTEN_KEEPALIVE void emuKeyUp(int virtKey) { keyUp(virtKey); }

// ---- state accessors (from the NativeLib getters) ----------------------

EMSCRIPTEN_KEEPALIVE int   isDocumentAvailable(void) { return bDocumentAvail ? 1 : 0; }
EMSCRIPTEN_KEEPALIVE int   getState(void) { return nState; }
EMSCRIPTEN_KEEPALIVE int   getCurrentModel(void) { return cCurrentRomType; }
EMSCRIPTEN_KEEPALIVE int   getGlobalColor(void) { return (int) dwTColor; }
EMSCRIPTEN_KEEPALIVE int   getMacroState(void) { return nMacroState; }
EMSCRIPTEN_KEEPALIVE int   getScreenPositionX(void) { return nLcdX - nBackgroundX; }
EMSCRIPTEN_KEEPALIVE int   getScreenPositionY(void) { return nLcdY - nBackgroundY; }
// emu48: no display.c GetSizeLcdBitmap; derive from the LCD geometry globals.
EMSCRIPTEN_KEEPALIVE int   getScreenWidth(void) { return (int) (131 * nLcdZoom * nGdiXZoom); }
EMSCRIPTEN_KEEPALIVE int   getScreenHeight(void) { return (int) (SCREENHEIGHT * nLcdZoom * nGdiYZoom); }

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
	if (bDocumentAvail) {
		PauseForCards();
		if (!FlushCards()) { SwitchToState(SM_RUN); return FALSE; }
		if (bAutoSave) WebFlashSave(szCurrentFilename, FALSE);
	}

	if (!WebFlashBegin(NULL)) {
		if (bDocumentAvail && pbyRom) SwitchToState(SM_RUN);
		return FALSE;
	}

	TCHAR previousKml[MAX_PATH], previousDirectory[MAX_PATH];
	_tcscpy(previousKml, szCurrentKml);
	_tcscpy(previousDirectory, szEmuDirectory);
	if (bDocumentAvail && _tcsncmp(szCurrentKml, _T("document:"), 9) != 0) {
		// Core SaveBackup must retain the old dependency directory, too.
		char qualified[MAX_PATH];
		int len = snprintf(qualified, sizeof qualified, "document:%s%s|%s",
		                   previousDirectory[0] == '/' ? "" : "/", previousDirectory, previousKml);
		if (len < 0 || len >= sizeof qualified) { WebFlashEnd(); SwitchToState(SM_RUN); return FALSE; }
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
	char previousCard[MAX_PATH], previousCard1[MAX_PATH];
	lstrcpyn(previousCard, szPort2Filename, ARRAYSIZEOF(previousCard));
	lstrcpyn(previousCard1, Card1File(), ARRAYSIZEOF(previousCard1));
	BOOL previousWrite = settingsPort2wr;
	ConfigureCard2("", FALSE);
	ConfigureCard1("");
	BOOL result = NewDocument();
	WebFlashEnd();
	if (!result && bDocumentAvail) {
		ConfigureCard2(previousCard, previousWrite);
		ConfigureCard1(previousCard1);
		MountCard2();
		if (Port2) bPort2Writeable = TRUE;
	}
	TRACE("emuFileNew: NewDocument -> %d", (int) result);

	chooseCurrentKmlMode = ChooseKmlMode_UNKNOWN;
	if (!result && bDocumentAvail) {
		_tcscpy(szCurrentKml, previousKml);
		_tcscpy(szEmuDirectory, previousDirectory);
	}


	if (result) {
		mainViewResizeCallback(nBackgroundW, nBackgroundH);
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

// Resolve an embedded port 2 image against the freshly flushed library.
EM_JS(int, js_restore_card_image, (char *path, int capacity), {
	if (!globalThis.emuBridge || !globalThis.emuBridge.restoreCardImage) return 0;
	try {
		var name = globalThis.emuBridge.restoreCardImage();
		if (lengthBytesUTF8(name) >= capacity) return -1;
		stringToUTF8(name, path, capacity);
		return 1;
	} catch (err) {
		console.warn("could not restore state card", err);
		return -1;
	}
});

EMSCRIPTEN_KEEPALIVE
int emuFileOpen(const char *stateFilename, const char *kmlFolder, const char *card, int writable) {
	if (bDocumentAvail) {
		PauseForCards();
		if (!FlushCards()) { SwitchToState(SM_RUN); return FALSE; }
		if (bAutoSave) WebFlashSave(szCurrentFilename, FALSE);
	}
	char restoredCard[MAX_PATH];
	int restored = js_restore_card_image(restoredCard, sizeof restoredCard);
	if (restored < 0) {
		if (bDocumentAvail && pbyRom) SwitchToState(SM_RUN);
		return FALSE;
	}
	if (restored) card = restoredCard;
	_tcscpy(szBufferFilename, stateFilename);

	if (!WebFlashBegin(stateFilename)) {
		if (bDocumentAvail && pbyRom) SwitchToState(SM_RUN);
		return FALSE;
	}

	TCHAR previousKml[MAX_PATH], previousDirectory[MAX_PATH];
	_tcscpy(previousKml, szCurrentKml);
	_tcscpy(previousDirectory, szEmuDirectory);
	if (bDocumentAvail && _tcsncmp(szCurrentKml, _T("document:"), 9) != 0) {
		// Core SaveBackup must retain the old dependency directory, too.
		char qualified[MAX_PATH];
		int len = snprintf(qualified, sizeof qualified, "document:%s%s|%s",
		                   previousDirectory[0] == '/' ? "" : "/", previousDirectory, previousKml);
		if (len < 0 || len >= sizeof qualified) { WebFlashEnd(); SwitchToState(SM_RUN); return FALSE; }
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
	char previousCard[MAX_PATH], previousCard1[MAX_PATH];
	lstrcpyn(previousCard, szPort2Filename, ARRAYSIZEOF(previousCard));
	lstrcpyn(previousCard1, Card1File(), ARRAYSIZEOF(previousCard1));
	BOOL previousWrite = settingsPort2wr;
	ConfigureCard2(card && strlen(card) < MAX_PATH ? card : "", writable);
	ConfigureCard1("");
	BOOL result = OpenDocument(szBufferFilename);
	BOOL flashMismatch = WebFlashRomMismatch();
	WebFlashEnd();
	if (!result && bDocumentAvail) {
		UnmapPort2();
		ConfigureCard2(previousCard, previousWrite);
		ConfigureCard1(previousCard1);
		MountCard2();
		// ResetDocument clears the flag that RestoreBackup relies on when
		// the engine restores the status bits for internal Port 2 RAM.
		if (Port2) bPort2Writeable = TRUE;
	} else if (!pbyPort2 || !ValidCard2(szPort2Filename, cCurrentRomType)) {
		// The native mapper accepts all image sizes regardless of model.
		if (cCurrentRomType == 'S' || cCurrentRomType == 'G') UnmapPort2();
		ConfigureCard2("", FALSE);
	}
	chooseCurrentKmlMode = ChooseKmlMode_UNKNOWN;
	if (!result && bDocumentAvail) {
		_tcscpy(szCurrentKml, previousKml);
		_tcscpy(szEmuDirectory, previousDirectory);
	}

	mainViewResizeCallback(nBackgroundW, nBackgroundH);
	if (result && pbyRom) {
		// A browser key-up cannot reach a key held by the document that
		// wrote the state. Release host input before resuming the Saturn.
		ZeroMemory(Chipset.Keyboard_Row, sizeof Chipset.Keyboard_Row);
		Chipset.IR15X = 0;
		ScanKeyboard(TRUE, FALSE);
		ReloadButtons(Chipset.Keyboard_Row, ARRAYSIZEOF(Chipset.Keyboard_Row));
		SwitchToState(SM_RUN);
	}
	draw();
	if (kmlFileNotFound) {
		kmlFileNotFound = FALSE;
		result = -3;
	}
	if (result != 1 && bDocumentAvail && pbyRom) {
		RomSwitch(Chipset.Bank_FF);
		SwitchToState(SM_RUN);
	}
	return flashMismatch ? -4 : result;
}

EMSCRIPTEN_KEEPALIVE
int emuFileSave(void) {
	// szBufferFilename must be set before calling this (open or saveAs).
	BOOL result = FALSE;
	if (bDocumentAvail) {
		PauseForCards();
		result = FlushCards() && WebFlashSave(szCurrentFilename, FALSE);
		SwitchToState(SM_RUN);
	}
	return result;
}

EMSCRIPTEN_KEEPALIVE
int emuFileSaveAs(const char *newStateFilename) {
	BOOL result = FALSE;
	if (bDocumentAvail) {
		PauseForCards();
		_tcscpy(szBufferFilename, newStateFilename);
		result = FlushCards() && WebFlashSave(szBufferFilename, TRUE);
		SwitchToState(SM_RUN);
	}
	return result;
}

EMSCRIPTEN_KEEPALIVE
int emuFileClose(void) {
	if (bDocumentAvail) {
		PauseForCards();
		if (!FlushCards()) { SwitchToState(SM_RUN); return FALSE; }
		if (bAutoSave) WebFlashSave(szCurrentFilename, FALSE);
		ResetDocument();
		ConfigureCard2("", FALSE);
		ConfigureCard1("");
		SetWindowTitle(NULL);
		szKmlTitle[0] = _T('\0');
		mainViewResizeCallback(nBackgroundW, nBackgroundH);
		draw();
		return TRUE;
	}
	return FALSE;
}

EMSCRIPTEN_KEEPALIVE void emuStackCopy(void) { OnStackCopy(); }
// On the 38G, 39G/40G and 39g+/39gs/40gs the core's paste enters garbage or
// nothing: their history is not the RPL stack it writes to. The page types a
// 39G or 40G family paste on the keys instead.
EMSCRIPTEN_KEEPALIVE void emuStackPaste(void) { if (!strchr("6AEP", cCurrentRomType)) OnStackPaste(); }
