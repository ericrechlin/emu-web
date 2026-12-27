// Run-time settings exports shared by every target (GPL-2.0-or-later).
//
// The web page has no settings dialog; its top bar sets these, as the
// Android ports do through NativeLib_setConfiguration (emu-jni.c):
//   emuSetSpeed(1)    authentic calculator speed (2, 4: faster), 0 maximum
//   emuSetLcdDelay(n) Emu48's "virtual LCD delay" (grayscale display mode)
//   emuSetSound(n)    open or close the core's sound device
//   emuCycles()       the CPU's oscillator cycle counter (speed measurement)
#include "core/pch.h"
#include "core/scaleemu.h"
#include "core/scalewin.h"
#include "core/kml.h"
#include <emscripten.h>
#include "emscripten/coop.h"   // EMUWEB_RET

extern BOOL soundAvailable;
extern BOOL soundEnabled;

// A speed of 2 or 4 runs the CPU that many times as fast in real time, so the
// calculator's clock stays right: it multiplies the CPU cycles per 1/16384 s,
// the settings Emu28/42/48/71 for Windows read from their .ini files.
#if EMUXX == 48
extern DWORD dwSXCycles, dwGXCycles, dwGPCycles, dwG2Cycles, dwT2Cycles;
#elif EMUXX == 42
extern DWORD dwSacaCycles, dwLewisCycles, dwCyclesRate;
#else
extern DWORD dwSaturnCycles;
#endif

static int speedFactor = 1;

static void scaleCycles(DWORD *cycles, int factor) {
	if (*cycles != 0xFFFFFFFF)			// not set yet
		*cycles = *cycles / speedFactor * factor;
}

// 0: maximum speed; 1: authentic; 2 or 4: that many times authentic.
EMSCRIPTEN_KEEPALIVE void emuSetSpeed(int speed) {
	const int factor = speed > 1 ? speed : 1;
	if (factor != speedFactor) {
#if EMUXX == 48
		scaleCycles(&dwSXCycles, factor);
		scaleCycles(&dwGXCycles, factor);
		scaleCycles(&dwGPCycles, factor);
		scaleCycles(&dwG2Cycles, factor);
		scaleCycles(&dwT2Cycles, factor);
#elif EMUXX == 42
		scaleCycles(&dwSacaCycles, factor);
		scaleCycles(&dwLewisCycles, factor);
		scaleCycles(&dwCyclesRate, factor);
#else
		scaleCycles(&dwSaturnCycles, factor);
#endif
		speedFactor = factor;
	}
	bRealSpeed = speed ? TRUE : FALSE;
	SetSpeed(bRealSpeed);
}

EMSCRIPTEN_KEEPALIVE int emuGetSpeed(void) { return bRealSpeed ? speedFactor : 0; }

#if EMUXX != 71
// Emu's View > Reset Calculator: the reset button, memory kept. The HP-71B's
// is in its bridge, which has more to clear.
EMSCRIPTEN_KEEPALIVE void emuViewReset(void) {
	if (nState != SM_RUN) return;
	SwitchToState(SM_SLEEP);
	CpuReset();							// register setting after Cpu Reset
	SwitchToState(SM_RUN);
}
#endif

// 1 when the core has the virtual LCD delay setting (only Emu48 does).
EMSCRIPTEN_KEEPALIVE int emuHasLcdDelay(void) {
#if EMUXX == 48
	return 1;
#else
	return 0;
#endif
}

EMSCRIPTEN_KEEPALIVE void emuSetLcdDelay(int on) {
#if EMUXX == 48
	if (bGrayscale != (on ? TRUE : FALSE)) {
		UINT nOldState = SwitchToState(SM_INVALID);
		SetLcdMode(!bGrayscale);			// as emu-jni.c settings_grayscale
		SwitchToState(nOldState);
	}
#else
	(void) on;
#endif
}

EMSCRIPTEN_KEEPALIVE int emuGetLcdDelay(void) {
#if EMUXX == 48
	return bGrayscale ? 1 : 0;
#else
	return 0;
#endif
}

// As emu-jni.c settings_sound_volume: closing the device also stops the
// core from pacing itself on sound buffers.
EMSCRIPTEN_KEEPALIVE int emuSetSound(int on) {
	if (on && !soundEnabled) {
		soundEnabled = soundAvailable = SoundOpen(uWaveDevId);
	} else if (!on && soundEnabled) {
		SoundClose();
		soundEnabled = FALSE;
	}
	EMUWEB_RET(soundEnabled ? 1 : 0);
}

EMSCRIPTEN_KEEPALIVE double emuCycles(void) { return (double) Chipset.cycles; }

// 1 while the CPU sleeps in SHUTDN (an idle or switched-off calculator: the
// cycle counter stands still and that is healthy). The page's start-up guard
// uses it with emuCycles() to tell a running calculator from a stuck one.
EMSCRIPTEN_KEEPALIVE int emuIsAsleep(void) { return Chipset.Shutdn ? 1 : 0; }

// ---- change the face without a reset ----------------------------------------
// NativeLib_onViewScript of the Android ports (emu-jni.c), for KML scripts
// of the same model with the same memory configuration (the page checks the
// catalog's "ram" value first; a different one needs File New instead).
// Returns 1 on success, 2 when the new script failed and the previous face
// was restored, 0 when even that failed and the document was closed (as
// upstream does).
extern void draw(void);
extern void mainViewResizeCallback(int x, int y);
#if EMUXX != 71
void emuMainViewResize(void) { mainViewResizeCallback(nBackgroundW, nBackgroundH); }
#else
extern void emuMainViewResize(void);		// the Large Screen's size when it is shown (emu-web-terminal.c)
#endif
#ifndef EMUWEB_LITE
extern TCHAR szKmlLog[];          // the bridges own the KML log buffers
extern TCHAR szKmlLogBackup[];
#endif

#if EMUXX == 48
#include "../../targets/emu48/emu-web-flash.h"
#endif

EMSCRIPTEN_KEEPALIVE int emuChangeKml(const char *kmlFilename, const char *kmlFolder) {
	if (!bDocumentAvail || !kmlFilename || !kmlFilename[0]) EMUWEB_RET(0);
	TCHAR szKmlFile[MAX_PATH];
	SwitchToState(SM_INVALID);
#if EMUXX == 48
	if (!WebFlashBegin(NULL)) {
		SwitchToState(SM_RUN);
		EMUWEB_RET(0);
	}
	WebFlashFingerprint();
#endif
	lstrcpyn(szKmlFile, szCurrentKml, ARRAYSIZEOF(szKmlFile));
	lstrcpyn(szCurrentKml, kmlFilename, ARRAYSIZEOF(szCurrentKml));
	const char *folder = (kmlFolder && kmlFolder[0]) ? kmlFolder : "assets/calculators/";
	_tcscpy(szEmuDirectory, folder);
#if EMUXX == 48
	_tcscpy(szRomDirectory, folder);
#endif
	chooseCurrentKmlMode = ChooseKmlMode_CHANGE_KML;
#if EMUXX == 48
	// KillKML() would unmap the ROM; GetKeyboardLayoutName() puts it back
	// before the new InitKML() (the Android port's trick).
	if (pbyRom) {
		pbyRomBackup = pbyRom;
		pbyRom = NULL;
	}
#endif
	BOOL bSucc = InitKML(szCurrentKml, FALSE);
#if EMUXX == 48
	if (pbyRomBackup) pbyRomBackup = NULL;
#endif
	if (!bSucc) {
		lstrcpyn(szCurrentKml, szKmlFile, ARRAYSIZEOF(szCurrentKml));
#ifndef EMUWEB_LITE
		_tcsncpy(szKmlLogBackup, szKmlLog, 10240);
#endif
		bSucc = InitKML(szCurrentKml, FALSE);
#if EMUXX == 48
		if (bSucc && WebFlashRestore(TRUE))
			RomSwitch(Chipset.Bank_FF);
		else
			bSucc = FALSE;
#endif
#ifndef EMUWEB_LITE
		_tcsncpy(szKmlLog, szKmlLogBackup, 10240);
#endif
		bSucc = bSucc ? -1 : FALSE;			// restored the previous face
	}
	chooseCurrentKmlMode = ChooseKmlMode_UNKNOWN;
#if EMUXX == 48
	WebFlashEnd();
#endif
#if EMUXX == 71
	// a Large Screen face is the display of an HP-IL loop: the calculator gets
	// the HP-IL interface if it has none (FILES.C), as File New gives it
	if (bSucc == TRUE) EnsureTerminalHpil();
#endif
	if (bSucc) {
		emuMainViewResize();
		draw();
		if (Chipset.wRomCrc != wRomCrc) {	// ROM changed
#if EMUXX == 71
			CalcWarmstart();
#else
			CpuReset();
			Chipset.Shutdn = FALSE;			// automatic restart
#endif
			Chipset.wRomCrc = wRomCrc;
		}
		if (pbyRom) SwitchToState(SM_RUN);
	} else {
		ResetDocument();
		SetWindowTitle(NULL);
	}
	EMUWEB_RET(bSucc == TRUE ? 1 : bSucc ? 2 : 0);
}

// ---- holding keys with the mouse ---------------------------------------------
// Emu48 for Windows presses a key on WM_RBUTTONDOWN like a left click but has
// no WM_RBUTTONUP handler: the key stays down until the next left button
// release, which releases every held key (MouseButtonUpAt). These exports
// give the page the same right-button press (MK_RBUTTON, so NoHold and
// Virtual buttons ignore it as upstream) and the core's own hit test for
// "released off any key", which the page treats as a hold too.
EMSCRIPTEN_KEEPALIVE int emuRightButtonDown(int x, int y) {
	if (nMacroState == MACRO_PLAY || nState != SM_RUN) EMUWEB_RET(0);
	MouseButtonDownAt(MK_RBUTTON, (DWORD) x, (DWORD) y);   // may wait (key hold time)
	EMUWEB_RET(MouseIsButton((DWORD) x, (DWORD) y) ? 1 : 0);
}

EMSCRIPTEN_KEEPALIVE int emuIsButton(int x, int y) {
	return MouseIsButton((DWORD) x, (DWORD) y) ? 1 : 0;
}

#include "core/FACE.H"

EMSCRIPTEN_KEEPALIVE int emuCanRotate(void) {
    return bDocumentAvail && FaceAlternateSize(NULL, NULL);
}

EMSCRIPTEN_KEEPALIVE int emuRotate(void) {
    if (!emuCanRotate()) EMUWEB_RET(0);
    FaceFrame *frame = NULL; // the web view uses the fixed KML surface
    EnterCriticalSection(&csGDILock);
    BOOL rotated = FaceSwitchOrientation(&frame);
#if EMUXX == 28 || EMUXX == 42
    // The switch restores the annunciator positions on the face, so the strip
    // of tiles copied from the previous face is rebuilt.
    if (rotated && hAnnunDC != NULL) {
        DestroyAnnunBitmap();
        CreateAnnunBitmapFromMain();
    }
#endif
    if (rotated) emuMainViewResize();
    LeaveCriticalSection(&csGDILock);
    if (rotated) draw();
    EMUWEB_RET(rotated);
}

EMSCRIPTEN_KEEPALIVE int emuFaceActive(void) {
    return FaceSkinActive();
}

// Zero for segment artwork; dot-matrix faces report their unscaled matrix.
EMSCRIPTEN_KEEPALIVE unsigned emuLcdMatrix(void) {
    ScaleLcd lcd;
    GetScaledLcd(&lcd);
    return lcd.kind == SCALE_LCD_DOTS ? (unsigned) lcd.cols | ((unsigned) lcd.rows << 16) : 0;
}

EMSCRIPTEN_KEEPALIVE unsigned emuLcdPitch(void) {
    ScaleLcd lcd;
    GetScaledLcd(&lcd);
    return lcd.kind == SCALE_LCD_DOTS ? (unsigned) lcd.zoomX | ((unsigned) lcd.zoomY << 16) : 0;
}

// Geometry of each separate dot matrix, in the face bitmap. On a
// Sacajawea LCD the gaps between digits and the annunciators are artwork.
EMSCRIPTEN_KEEPALIVE const int *emuLcdGrid(void) {
#if EMUXX == 71
    static int geometry[8 + 132];
#elif EMUXX == 28
    static int geometry[8 + 32];
#else
    static int geometry[9];
#endif
    ScaleLcd lcd;
    GetScaledLcd(&lcd);
    if (lcd.kind != SCALE_LCD_DOTS || !lcd.zoomX || !lcd.zoomY) return NULL;
    geometry[0] = lcd.cells > 1 ? lcd.cells : 1;
    geometry[1] = lcd.cells > 1 ? lcd.cellCols : lcd.cols;
    geometry[2] = lcd.rows;
    geometry[3] = lcd.zoomX;
    geometry[4] = lcd.zoomY;
    geometry[5] = lcd.cellX;
    geometry[6] = lcd.cellY;
    geometry[7] = lcd.cellPitch;
    // After the bounds, return the current background of the unlit dots.
    // Only driven rows change color on a 28C. The 71B glass varies by column.
    const int count = EMUXX == 71 ? lcd.cols : EMUXX == 28 ? lcd.rows : 1;
    if (count > (int) (sizeof geometry / sizeof *geometry) - 8) return NULL;
    for (int i = 0; i < count; ++i) {
        int row = EMUXX == 28 ? i : 0, col = EMUXX == 71 ? i : 0;
        int x = nLcdX + lcd.cellX + col * lcd.zoomX + lcd.zoomX / 2;
        int y = nLcdY + lcd.cellY + row * lcd.zoomY + lcd.zoomY / 2;
        int opaque = lcd.cells > 1 ? lcd.opaqueCells : lcd.hasOff && (!lcd.rowOn || lcd.rowOn[row]);
        COLORREF glass = !opaque && hMainDC && hMainDC->selectedBitmap ? GetPixel(hMainDC, x, y) : CLR_INVALID;
        // The web bitmap is RGBA. GetPixel reads it as BGR, so its low
        // 24 bits already have the same order as KML (0xRRGGBB).
        geometry[8 + i] = (glass == CLR_INVALID ? lcd.off : glass) & 0xffffff;
    }
    return geometry;
}
