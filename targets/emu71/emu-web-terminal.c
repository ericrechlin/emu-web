// The Large Screen of Emu71+ on the page: the face with a Terminal command
// shows the screen of the built-in HP-IL video device in its glass. This is
// the part of SCALEWIN.C that serves such a face, over the same FACE.C frame
// (the face, the glass, the annunciators and the keys); the page owns the
// window, the menus and the zoom, and shows the frame as its canvas. Skins
// without a Terminal command keep the fixed picture and never come here.
//
// This program is free software; you can redistribute it and/or modify it
// under the terms of the GNU General Public License as published by the
// Free Software Foundation; either version 2 of the License, or (at your
// option) any later version. See COPYING.GPL-2-PLUS.TXT.
#include "core/pch.h"
#include "core/resource.h"
#include "core/scaleemu.h"
#include "core/kml.h"
#include "core/SCALE.H"
#include "core/FACEWIN.H"
#include "core/scalewin.h"
#include "core/annunc.h"
#include "core/FACE.H"
#include "core/hpilvid.h"
#include "core/hpil.h"
#include "core/face/face_raster.h"
#include "emscripten/android/bitmap.h"
#include <emscripten.h>
#include <stdio.h>
#include <string.h>

#define MAXBUTTONS 256
#define MAXANNUNCIATORS 60
#define MAXDOTS SCALE_MAXDOTS

extern jobject bitmapMainScreen;
extern AndroidBitmapInfo androidBitmapInfo;
extern TCHAR szEmuDirectory[];
extern void mainViewResizeCallback(int x, int y);
extern VOID KmlTerminalKey(UINT nId, BOOL bDown);
extern LPCTSTR KmlAsset(LPCTSTR szName, LPTSTR szPath);

BOOL bAllowScreenPixelStretching = FALSE;
BOOL bLockOrientation = FALSE;
BOOL bLockProportions = TRUE;
BOOL bScaleScreenSmoothly = TRUE;
BOOL bSnapToInteger = TRUE;

static BOOL bActive = FALSE;					// a face with a Terminal command is shown
static BOOL bDirty = FALSE;					// something changed since the page last took the frame
static ScaleFrame sFrame;
static ScaleSurface sWindow;					// the client area, top down, pixels as the frame composes them
static ScaleAnnunciator sAnnunciator[MAXANNUNCIATORS];
static ScaleRect sAnnPos[MAXANNUNCIATORS];
static INT sAnnMode[MAXANNUNCIATORS];
static ScaleButton sButton[MAXBUTTONS];
static unsigned char pbyDot[MAXDOTS];
static unsigned char pbyAnnOn[MAXANNUNCIATORS];
static BOOL bAnyOpaque = FALSE;
static ScaleRatio sZoom = { 1, 1 };				// client pixels per pixel of the design
static int nClientW, nClientH;
static Terminal sVideo;						// the screen of the HP-IL video device, as the page last took it from HPILVID.C

static const struct { int cols, rows; const char *label; } terminalSizes[] = {
	{ 40, 25, "40 x 25" }, { 80, 25, "80 x 25" }, { 80, 43, "80 x 43" },
	{ 80, 50, "80 x 50" }, { 80, 60, "80 x 60" }
};
static const struct { int font; const char *label, *asset; } terminalFonts[] = {
	{ TERMINAL_SPLEEN, "Spleen", NULL },
	{ TERMINAL_TERMINUS, "Terminus", NULL },
	{ TERMINAL_INCONSOLATA, "Inconsolata", "Inconsolata-Regular.ttf" },
	{ TERMINAL_JETBRAINS_MONO, "JetBrains Mono", "JetBrainsMono-Terminal.ttf" },
	{ TERMINAL_CASCADIA_CODE, "Emu71 Terminal Code (from Cascadia Code)", "Emu71TerminalCode-Regular.ttf" },
	{ TERMINAL_CUSTOM, "Choose TTF/OTF file...", NULL }
};
static const TCHAR terminalSection[] = _T("Large Screen");
static int terminalKeyboard, terminalOrder, terminalCols, terminalRows;
static BOOL terminalInternal = TRUE;		// View, Show Internal Screen (InternalScreen): the last row of the screen is the calculator's display line
static BOOL terminalDos, terminalHints;
static BYTE *terminalFontData;
static DWORD dwBlinkTick;
static UINT terminalHeld[256];					// the page numbers its keys: the calculator button each holds
static UINT terminalHintButton;

static ScaleRect Rect(INT x, INT y, INT w, INT h) { ScaleRect r = { x, y, w, h }; return r; }
static INT MinInt(INT a, INT b) { return a < b ? a : b; }
static INT MaxInt(INT a, INT b) { return a > b ? a : b; }

//################
//#
//#    The frame
//#
//################

static VOID ImportButtons(void)
{
	INT i;

	sFrame.btn = sButton;
	sFrame.nBtn = GetKmlButtons(sButton, ARRAYSIZEOF(sButton));
	for (i = 0; i < sFrame.nBtn; ++i)
		sButton[i].onLcd = sFrame.lcd.kind == SCALE_LCD_DOTS && ScaleMostlyOnLcd(sButton[i].pos, sFrame.lcd.src);
	if (sFrame.face != NULL) FaceImportButtons(sButton, sFrame.nBtn, &sFrame);
}

static VOID ImportSkinGeometry(void)
{
	INT i;

	sFrame.nAnn = GetKmlAnnunciators(sAnnunciator, ARRAYSIZEOF(sAnnunciator));
	bAnyOpaque = FALSE;
	for (i = 0; i < sFrame.nAnn; ++i)
	{
		sAnnPos[i] = sAnnunciator[i].pos;
		sAnnMode[i] = sAnnunciator[i].mode;
		bAnyOpaque = bAnyOpaque || sAnnMode[i] != SCALE_MODE_TRANSPARENT;
	}
	sFrame.ann = sAnnunciator;
	GetScaledLcd(&sFrame.lcd);
}

// The frame for the current client size; csGDILock is held
static VOID Relayout(void)
{
	INT i;
	BOOL bInLcd;

	sFrame.stretchPixels = bAllowScreenPixelStretching;
	sFrame.map.rx = sFrame.map.ry = ScaleRatioMake(1, 1);	// the elements of a face are in client pixels
	sFrame.map.srcX = sFrame.map.srcY = 0;
	sFrame.map.clientX = sFrame.map.clientY = 0;
	sFrame.bgRect = Rect(0, 0, nClientW, nClientH);
	GetScaledLcd(&sFrame.lcd);
	sFrame.lcd.dots = pbyDot;
	sFrame.lcd.art = NULL;
	bInLcd = sFrame.lcd.annInLcd != 0;
	for (i = 0; i < sFrame.nAnn; ++i)
	{
		sAnnunciator[i].pos = Rect(sAnnPos[i].x + (bInLcd ? (INT) nLcdX : 0),
								   sAnnPos[i].y + (bInLcd ? (INT) nLcdY : 0), sAnnPos[i].w, sAnnPos[i].h);
		sAnnunciator[i].mode = bInLcd && bAnyOpaque && sAnnMode[i] == SCALE_MODE_TRANSPARENT ? SCALE_MODE_OPAQUE : sAnnMode[i];
	}
	FaceFrameLayout(&sFrame, bScaleScreenSmoothly);
	FaceImportAnnunciators(sAnnunciator, sFrame.nAnn, &sFrame);
	ImportButtons();
	bDirty = TRUE;
}

static BOOL SetClient(INT w, INT h)
{
	if (w == nClientW && h == nClientH && sWindow.pix != NULL) return TRUE;
	free(sWindow.pix);
	ZeroMemory(&sWindow, sizeof(sWindow));
	sWindow.pix = (ScalePixel *) calloc((size_t) w * h, sizeof(ScalePixel));
	if (sWindow.pix == NULL) { sFrame.out = NULL; return FALSE; }
	sWindow.w = nClientW = w;
	sWindow.h = nClientH = h;
	sWindow.pitch = w;
	sFrame.out = &sWindow;
	return TRUE;
}

// The client area for the zoom, and the frame made again for it
static BOOL ApplyZoom(BOOL notify)
{
	INT w = ScaleMulDiv(nBackgroundW, sZoom.mul, sZoom.div), h = ScaleMulDiv(nBackgroundH, sZoom.mul, sZoom.div);
	BOOL ok;

	if (!bActive || w <= 0 || h <= 0 || !FaceFrameSizeValid(w, h)) return FALSE;
	EnterCriticalSection(&csGDILock);
	ok = SetClient(w, h);
	if (ok) Relayout();
	LeaveCriticalSection(&csGDILock);
	if (ok && notify) mainViewResizeCallback(nClientW, nClientH);
	return ok;
}

//################
//#
//#    The terminal
//#
//################

static BOOL LoadTerminalFont(int font, LPCTSTR path)
{
	TCHAR asset[MAX_PATH];
	BYTE *data = NULL;
	DWORD length = 0;
	UINT i;

	for (i = 0; i < ARRAYSIZEOF(terminalFonts); ++i)
		if (terminalFonts[i].font == font && terminalFonts[i].asset)
			path = KmlAsset(terminalFonts[i].asset, asset);
	if (font != TERMINAL_SPLEEN && font != TERMINAL_TERMINUS)
	{
		HANDLE file;
		DWORD read = 0;
		BOOL ok = FALSE;

		file = CreateFile(path, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, 0, NULL);
		if (file == INVALID_HANDLE_VALUE) return FALSE;
		length = GetFileSize(file, NULL);
		if (length > 0 && length <= 32 * 1024 * 1024)
		{
			data = malloc(length);
			if (data && ReadFile(file, data, length, &read, NULL) && read == length)
			{
				np_raster_font candidate = { data, length };
				ok = np_raster_mono_atlas(&candidate, NULL, 0, 0, 0, NULL);
			}
		}
		CloseHandle(file);
		if (!ok) { free(data); return FALSE; }
	}
	EnterCriticalSection(&csGDILock);
	if (sFrame.face && sFrame.face->termInk)
	{
		free(sFrame.face->termInk);
		sFrame.face->termInk = NULL;
	}
	free(terminalFontData);
	terminalFontData = data;
	sFrame.termStyle.fontData = data;
	sFrame.termStyle.fontSize = length;
	sFrame.termStyle.font = font;
	LeaveCriticalSection(&csGDILock);
	return TRUE;
}

static BOOL StartTerminal(int cols, int rows)
{
	int size = ReadSettingsInt(terminalSection, _T("Size"), -1);
	int font = ReadSettingsInt(terminalSection, _T("Font"), TERMINAL_SPLEEN);
	TCHAR path[MAX_PATH];

	terminalKeyboard = ReadSettingsInt(terminalSection, _T("Keyboard"), TERMINAL_FULL);
	terminalOrder = ReadSettingsInt(terminalSection, _T("DisplayOrder"), HPIL_VIDEO_FIRST);
	terminalDos = ReadSettingsInt(terminalSection, _T("DosKeyboard"), FALSE) != 0;
	terminalInternal = ReadSettingsInt(terminalSection, _T("InternalScreen"), TRUE) != 0;
	if (size >= 0 && size < (int) ARRAYSIZEOF(terminalSizes))
	{
		cols = terminalSizes[size].cols;
		rows = terminalSizes[size].rows;
	}
	if (!FaceTerminalKeyboardAvailable(terminalKeyboard)) terminalKeyboard = TERMINAL_FULL;
	if (terminalOrder < HPIL_VIDEO_OFF || terminalOrder > HPIL_VIDEO_LAST) terminalOrder = HPIL_VIDEO_FIRST;
	sFrame.termStyle = *FaceTerminalStyle();
	terminalHints = ReadSettingsInt(terminalSection, _T("Hints"), FALSE) != 0;
	sFrame.termStyle.hints = sFrame.termStyle.hintHeight && terminalDos && terminalHints;
	if (!FaceTerminalFrame(&sFrame.face, cols, rows, terminalKeyboard, sFrame.termStyle.hints)) return FALSE;
	ReadSettingsString(terminalSection, _T("FontFile"), _T(""), path, ARRAYSIZEOF(path));
	if (font >= TERMINAL_SPLEEN && font < TERMINAL_FONT_COUNT && !LoadTerminalFont(font, path))
		LoadTerminalFont(TERMINAL_SPLEEN, _T(""));
	HpilVideoShowInternalScreen(terminalInternal);
	if (!HpilVideoSize(cols, rows)) return FALSE;
	terminalCols = cols;
	terminalRows = rows;
	HpilVideoSnapshot(&sVideo);
	sFrame.term = &sVideo;
	HpilVideoOrder(terminalOrder);
	dwBlinkTick = GetTickCount();
	return TRUE;
}

//################
//#
//#    What the core calls (SCALEWIN.H)
//#
//################

BOOL ScaleIsActive(void) { return bActive; }
BOOL ScaleLcdShown(void) { return !bActive || sFrame.term == NULL; }

VOID ScaleKmlStop(void)
{
	if (bActive || sFrame.face != NULL)
	{
		EnterCriticalSection(&csGDILock);
		if (sFrame.face != NULL) { FaceSkinStop(); sFrame.face = NULL; }
		free(terminalFontData);
		terminalFontData = NULL;
		free(sWindow.pix);
		ZeroMemory(&sWindow, sizeof(sWindow));
		ZeroMemory(sAnnunciator, sizeof(sAnnunciator));
		ZeroMemory(sButton, sizeof(sButton));
		ZeroMemory(&sFrame, sizeof(sFrame));
		bActive = FALSE;
		nClientW = nClientH = 0;
		ZeroMemory(terminalHeld, sizeof(terminalHeld));
		terminalHintButton = 0;
		LeaveCriticalSection(&csGDILock);
	}
}

BOOL ScaleKmlStart(LPCTSTR filename, INT nMul, INT nDiv)
{
	INT nCols, nRows;

	(void) filename; (void) nMul; (void) nDiv;
	ScaleKmlStop();
	if (hMainDC == NULL || !FaceTerminalSize(&nCols, &nRows) || !FaceSkinActive()) return FALSE;
	if (nBackgroundW <= 0 || nBackgroundH <= 0) return FALSE;
	if (!StartTerminal(nCols, nRows)) goto fail;
	sFrame.bg = NULL;
	sFrame.sprites = NULL;
	sFrame.out = NULL;
	ScaleMinSide(NP_FACE_MIN_SIZE);
	ImportSkinGeometry();
	sZoom = ScaleRatioMake(1, 1);
	bActive = TRUE;
	return TRUE;
fail:
	ScaleKmlStop();
	return FALSE;
}

// InitKML(), the window is sized: the page takes the client area from here
VOID ScaleResizeWindow(void)
{
	ApplyZoom(FALSE);
}

VOID ScaleUpdateWindowStyle(void) {}
BOOL ScaleRefreshMaximized(void) { return FALSE; }
VOID ScaleOnSize(int width, int height) { (void) width; (void) height; }
HCURSOR ScaleZoneCursor(INT x, INT y, HCURSOR arrow) { (void) x; (void) y; return arrow; }
VOID AdjustScaleWindowRect(LPRECT rect, DWORD style, BOOL menu) { (void) rect; (void) style; (void) menu; }

// The dots of the LCD and the annunciators as they are now
static BOOL SameLcd(const ScaleLcd *a, const ScaleLcd *b)
{
	return a->kind == b->kind && a->cols == b->cols && a->rows == b->rows
		&& a->zoomX == b->zoomX && a->zoomY == b->zoomY && a->cells == b->cells
		&& a->src.x == b->src.x && a->src.y == b->src.y && a->src.w == b->src.w && a->src.h == b->src.h;
}

static VOID GetLcdState(void)
{
	ScaleLcd old = sFrame.lcd;
	INT i;

	GetScaledLcd(&sFrame.lcd);
	if (!SameLcd(&old, &sFrame.lcd)) Relayout();
	else
	{
		sFrame.lcd.dots = pbyDot;
		sFrame.lcd.art = NULL;
	}
	if (sFrame.lcd.kind != SCALE_LCD_DOTS) return;
	GetScaledDots(pbyDot, pbyAnnOn);
	if (sFrame.lcd.cells > 1)
		for (i = 0; i < sFrame.nAnn && (UINT) i < ARRAYSIZEOF(pbyAnnOn); ++i)
		{
			sAnnunciator[i].on = pbyAnnOn[i] != 0;
			sAnnunciator[i].color = sFrame.lcd.on;
		}
}

VOID ScaleLcdChangedRect(const RECT *lprc)
{
	(void) lprc;
	HpilVideoLcdChanged();					// the video device follows the display of the ROM
	EnterCriticalSection(&csGDILock);
	if (bActive && sWindow.pix != NULL)
	{
		GetLcdState();
		bDirty = TRUE;
	}
	LeaveCriticalSection(&csGDILock);
}

VOID ScaleLcdChanged(void) { ScaleLcdChangedRect(NULL); }

VOID ScaleVideoScreen(const Terminal *t)
{
	EnterCriticalSection(&csGDILock);
	sVideo = *t;
	LeaveCriticalSection(&csGDILock);
}

VOID ScaleVideoMessage(void)
{
	EnterCriticalSection(&csGDILock);
	if (bActive && sFrame.term != NULL) bDirty = TRUE;
	LeaveCriticalSection(&csGDILock);
}

VOID ScaleDrawButton(UINT nId, BOOL bDown)
{
	EnterCriticalSection(&csGDILock);
	if (bActive && sWindow.pix != NULL && nId < (UINT) sFrame.nBtn)
	{
		sButton[nId].pressed = bDown;
		bDirty = TRUE;
	}
	LeaveCriticalSection(&csGDILock);
}

VOID ScaleDrawAnnunciator(UINT nId, BOOL bSet, BOOL bLit, DWORD dwColor)
{
	EnterCriticalSection(&csGDILock);
	if (bActive && sWindow.pix != NULL && nId < (UINT) sFrame.nAnn)
	{
		sAnnunciator[nId].on = ScaleAnnunciatorOn(sAnnunciator[nId].mode, bSet, bLit, dwColor) != 0;
		sAnnunciator[nId].color = dwColor;
		bDirty = TRUE;
	}
	LeaveCriticalSection(&csGDILock);
}

// Where the scaled face draws KML button nId: the rectangle
// ScaleHitKmlButton() tests, for the page's table of buttons.
BOOL ScaleKmlButtonRect(UINT nId, RECT *rc)
{
	BOOL bOk = FALSE;

	EnterCriticalSection(&csGDILock);
	if (bActive && nId < (UINT) sFrame.nBtn)
	{
		const ScaleButton *b = &sFrame.btn[nId];
		ScaleRect r = ScaleMapRect(b->onLcd ? &sFrame.lcdMap : &sFrame.map, b->pos);

		rc->left = r.x;
		rc->top = r.y;
		rc->right = r.x + r.w;
		rc->bottom = r.y + r.h;
		bOk = TRUE;
	}
	LeaveCriticalSection(&csGDILock);
	return bOk;
}

BOOL ScaleHitKmlButton(UINT nId, UINT x, UINT y)
{
	BOOL bHit;

	EnterCriticalSection(&csGDILock);
	bHit = bActive && ScaleHitButton(&sFrame, (INT) nId, (INT) x, (INT) y) != 0;
	LeaveCriticalSection(&csGDILock);
	return bHit;
}

//################
//#
//#    The page takes the frame
//#
//################

// Poll HP-IL and compose a frame only when its contents have changed.
int emuTerminalPaint(void)
{
	WebScreen *screen = (WebScreen *) bitmapMainScreen;
	DWORD now;

	if (!bActive || sFrame.term == NULL) return 0;
	now = GetTickCount();
	if (now - dwBlinkTick >= 500)			// the cursor blinks, and the display line the ROM gave up is followed
	{
		dwBlinkTick = now;
		HpilVideoTimer();
		if (sVideo.cursorOn)
		{
			sFrame.termStyle.blinkOff = !sFrame.termStyle.blinkOff;
			bDirty = TRUE;
		}
	}
	if (HpilVideoPending()) HpilVideoMessage();
	EnterCriticalSection(&csGDILock);
	if (bDirty && sWindow.pix != NULL && screen != NULL && screen->width == nClientW && screen->height == nClientH)
	{
		ScaleRect all = Rect(0, 0, nClientW, nClientH);
		const ScalePixel *src;
		uint32_t *dst = (uint32_t *) screen->pixels;
		const FaceFrame *face = sFrame.face;
		BOOL painted = face->pix != NULL && face->w == nClientW && face->h >= nClientH;	// as FaceFramePaint() has it
		INT x, y;

		bDirty = FALSE;
		ImportButtons();					// the buttons that are pressed
		FaceFramePaint(&sFrame, &all);
		src = sWindow.pix;
		// The face is composed in the order of a 32 bit DIB (ScalePixel: bytes B, G, R, as SCALE.H has it
		// and as the Windows window shows it), the page's screen is RGBA (bytes R, G, B, A): red and
		// blue change places. Without it every colour of the face is swapped (a blue f key, an orange g).
		// The alpha is that of the bare face: transparent outside the rounded case. The text, the glass and
		// the keys drawn over it carry none.
		for (y = 0; y < nClientH; ++y)
		{
			const ScalePixel *art = painted ? FaceArtworkRow(face, y) : NULL;

			for (x = 0; x < nClientW; ++x)
			{
				uint32_t p = (uint32_t) *src++;
				uint32_t alpha = art != NULL ? (uint32_t) art[x] & 0xFF000000u : 0xFF000000u;

				*dst++ = alpha | ((p & 0xFFu) << 16) | (p & 0xFF00u) | ((p >> 16) & 0xFFu);
			}
		}
		AndroidBitmap_notifyPixelsChanged(NULL, screen);
	}
	LeaveCriticalSection(&csGDILock);
	return 1;
}

EMSCRIPTEN_KEEPALIVE void emuTerminalPollFrame(void) { emuTerminalPaint(); }

// The size the page shows the screen at: the largest zoom that fits into
// maxW x maxH client pixels (the page passes its canvas in device pixels)
EMSCRIPTEN_KEEPALIVE int emuTerminalFit(int maxW, int maxH)
{
	ScaleRatio r;
	int minW, minH;

	if (!bActive || sFrame.face == NULL || maxW <= 0 || maxH <= 0) return 0;
	ScaleSizeLimit(nBackgroundW, nBackgroundH, &minW, &minH);
	{
		ScaleRatio native = sFrame.face->bitmapZoom, step = ScaleRatioMake(native.mul, 2 * native.div);
		int i, best = 0;

		if (!sFrame.termStyle.fontData)		// a bitmap font: whole steps of the glyphs
			for (i = 1; i < 64; ++i)
			{
				int w = ScaleMulDiv(nBackgroundW, i * step.mul, step.div);
				int h = ScaleMulDiv(nBackgroundH, i * step.mul, step.div);

				if (w > maxW || h > maxH) break;
				if (w >= minW && h >= minH) best = i;
			}
		if (best) r = ScaleRatioMake(best * step.mul, step.div);
		else									// a scalable font, or a window below the least whole step: any size
		{
			long long a = (long long) maxW * 1000 / nBackgroundW, c = (long long) maxH * 1000 / nBackgroundH;
			long long v = a < c ? a : c;

			if (v > 4000) v = 4000;
			if (v < 1) v = 1;
			r = ScaleRatioMake((int) v, 1000);
		}
	}
	if (r.mul == sZoom.mul && r.div == sZoom.div && sWindow.pix) return nClientW;
	sZoom = r;
	return ApplyZoom(TRUE) ? nClientW : 0;
}

// A zoom the page chose: a level of its zoom menu, Fit, or a drag of the
// resize handle; mul/div client pixels per pixel of the design. As in
// SCALEWIN.C, no side below a tenth of the design (ScaleSizeLimit) and
// no frame FaceFrameSizeValid() refuses. The width of the client area,
// or 0 when the zoom was refused and the face keeps its size.
EMSCRIPTEN_KEEPALIVE int emuTerminalZoom(int mul, int div)
{
	ScaleRatio r, old = sZoom;
	int minW, minH;

	if (!bActive || sFrame.face == NULL || mul <= 0 || div <= 0) return 0;
	r = ScaleRatioMake(mul, div);
	ScaleSizeLimit(nBackgroundW, nBackgroundH, &minW, &minH);
	if (ScaleMulDiv(nBackgroundW, r.mul, r.div) < minW || ScaleMulDiv(nBackgroundH, r.mul, r.div) < minH) return 0;
	if (r.mul == sZoom.mul && r.div == sZoom.div && sWindow.pix) return nClientW;
	sZoom = r;
	if (ApplyZoom(TRUE)) return nClientW;
	sZoom = old;								// ApplyZoom() changed nothing
	return 0;
}

// The terminal state for the page, as JSON
EMSCRIPTEN_KEEPALIVE const char *emuTerminalState(void)
{
	static char json[1024];
	int i, size = -1, at = 0;

	int minW, minH;

	if (!bActive || sFrame.term == NULL) { strcpy(json, "{\"active\":false}"); return json; }
	ScaleSizeLimit(nBackgroundW, nBackgroundH, &minW, &minH);
	for (i = 0; i < (int) ARRAYSIZEOF(terminalSizes); ++i)
		if (terminalSizes[i].cols == terminalCols && terminalSizes[i].rows == terminalRows) size = i;
	at += snprintf(json + at, sizeof(json) - at,
		"{\"active\":true,\"cols\":%d,\"rows\":%d,\"size\":%d,\"keyboard\":%d,\"kbdAvailable\":[%d,%d,%d],"
		"\"hints\":%d,\"hintsAvailable\":%d,\"dos\":%d,\"font\":%d,\"order\":%d,\"internal\":%d,\"width\":%d,\"height\":%d,"
		"\"zoomMul\":%d,\"zoomDiv\":%d,\"designW\":%d,\"designH\":%d,\"minW\":%d,\"minH\":%d,"
		"\"nativeMul\":%d,\"nativeDiv\":%d,\"scalable\":%d}",
		terminalCols, terminalRows, size, terminalKeyboard,
		FaceTerminalKeyboardAvailable(0) != 0, FaceTerminalKeyboardAvailable(1) != 0, FaceTerminalKeyboardAvailable(2) != 0,
		terminalHints, sFrame.termStyle.hintHeight != 0, terminalDos, sFrame.termStyle.font, terminalOrder,
		terminalInternal,
		nClientW, nClientH, sZoom.mul, sZoom.div, (int) nBackgroundW, (int) nBackgroundH, minW, minH,
		sFrame.face ? sFrame.face->bitmapZoom.mul : 1, sFrame.face ? sFrame.face->bitmapZoom.div : 1,
		sFrame.termStyle.fontData != NULL);
	return json;
}

// The Large Screen menu: kind 0 screen size (index), 1 keyboard, 2 key hints,
// 3 Emu71/DOS keyboard, 4 font (index; the file of a custom one), 5 HP-IL display order,
// 6 Show Internal Screen.
// 1 when it was done.
EMSCRIPTEN_KEEPALIVE int emuTerminalCommand(int kind, int value, const char *path)
{
	int cols = terminalCols, rows = terminalRows, keyboard = terminalKeyboard;
	BOOL dos = terminalDos, showHints = terminalHints;

	if (!bActive || sFrame.term == NULL) return 0;
	switch (kind)
	{
	case 0:
		if (value < 0 || value >= (int) ARRAYSIZEOF(terminalSizes)) return 0;
		cols = terminalSizes[value].cols;
		rows = terminalSizes[value].rows;
		break;
	case 1:
		if (value < 0 || value > 2 || !FaceTerminalKeyboardAvailable(value)) return 0;
		keyboard = value;
		break;
	case 2:
		if (!dos || !sFrame.termStyle.hintHeight) return 0;
		showHints = value != 0;
		break;
	case 3:
		dos = value != 0;
		break;
	case 4:
	{
		if (value < TERMINAL_SPLEEN || value >= TERMINAL_FONT_COUNT) return 0;
		if (value == TERMINAL_CUSTOM && (path == NULL || !path[0])) return 0;
		if (!LoadTerminalFont(value, path ? path : _T(""))) return 0;
		if (value == TERMINAL_CUSTOM) WriteSettingsString(terminalSection, _T("FontFile"), (LPTSTR) path);
		WriteSettingsInt(terminalSection, _T("Font"), value);
		bDirty = TRUE;
		return 1;
	}
	case 5:
		if (value < HPIL_VIDEO_OFF || value > HPIL_VIDEO_LAST) return 0;
		terminalOrder = value;
		HpilVideoOrder(terminalOrder);
		WriteSettingsInt(terminalSection, _T("DisplayOrder"), terminalOrder);
		return 1;
	case 6:
		// the loop display gives its last row up or takes it back, as the screen of the PC has it in
		// Emu71/DOS; the page shows the screen at once
		terminalInternal = value != 0;
		WriteSettingsInt(terminalSection, _T("InternalScreen"), terminalInternal);
		HpilVideoShowInternalScreen(terminalInternal);
		HpilVideoMessage();
		return 1;
	default:
		return 0;
	}
	{
		BOOL gridChanged = cols != terminalCols || rows != terminalRows;
		BOOL videoModeChanged = kind == 0 && (cols != sVideo.cols || rows - (terminalInternal && rows > 1) != sVideo.rows - sVideo.lcdRows);
		BOOL keyboardChanged = keyboard != terminalKeyboard;
		BOOL hints = dos && showHints && sFrame.termStyle.hintHeight;
		BOOL hintsChanged = hints != sFrame.termStyle.hints;

		if (gridChanged || videoModeChanged || keyboardChanged || hintsChanged)
		{
			BOOL changed;

			EnterCriticalSection(&csGDILock);
			changed = FaceTerminalFrame(&sFrame.face, cols, rows, keyboard, hints);
			if (changed)
			{
				terminalKeyboard = keyboard;
				sFrame.termStyle.hints = hints;
				if (gridChanged || videoModeChanged)
				{
					terminalCols = cols;
					terminalRows = rows;
					HpilVideoSize(cols, rows);
					HpilVideoSnapshot(&sVideo);
				}
			}
			LeaveCriticalSection(&csGDILock);
			if (!changed) return 0;
			if (gridChanged) WriteSettingsInt(terminalSection, _T("Size"), value);
			if (keyboardChanged) WriteSettingsInt(terminalSection, _T("Keyboard"), keyboard);
			sZoom = ScaleRatioMake(1, 1);
			ApplyZoom(TRUE);
		}
		if (dos != terminalDos) WriteSettingsInt(terminalSection, _T("DosKeyboard"), dos);
		if (showHints != terminalHints) WriteSettingsInt(terminalSection, _T("Hints"), showHints);
		terminalDos = dos;
		terminalHints = showHints;
		bDirty = TRUE;
	}
	return 1;
}

//################
//#
//#    The keys (EMU71.C): the Emu71/DOS keyboard and the hints
//#
//################

// A key of the page: the character, or a TERMINAL_KEY_ code, as the page's
// keyboard layout makes it; the calculator keys the Emu71/DOS table gives
// The KML buttons of a key of the DOS table: the f (402) or g (403) prefix
// key, 0 for none, and the key itself.
static UINT TerminalKeyButtons(int key, UINT *prefix)
{
	int base;

	*prefix = 0;
	if (!key) return 0;
	if (key == TERMINAL_DOS_F || key == TERMINAL_DOS_G) key = key == TERMINAL_DOS_F ? 44 : 45;
	base = (key - 1) % 56;
	if (key > 112) *prefix = 403;
	else if (key > 56) *prefix = 402;
	return (base / 14 + 1) * 100 + base % 14 + 1;
}

static UINT TerminalPressKey(int key)
{
	UINT prefix, button = TerminalKeyButtons(key, &prefix);

	if (!button) return 0;
	if (prefix)
	{
		KmlTerminalKey(prefix, TRUE);
		KmlTerminalKey(prefix, FALSE);
	}
	KmlTerminalKey(button, TRUE);
	return button;
}

// What a host key does with the Emu71/DOS keyboard, for the Keyboard tab:
// prefix * 1000 + button (prefix 402 f, 403 g, 0 none), 0 for nothing,
// -1 for the exit command, -2 for the ON-/ chord. Presses nothing.
EMSCRIPTEN_KEEPALIVE int emuTerminalDosMap(int key, int shift, int ctrl)
{
	UINT prefix, button;
	int mapped = TerminalDosKey(key, shift != 0, ctrl != 0);

	if (mapped == TERMINAL_DOS_EXIT) return -1;
	if (mapped == TERMINAL_DOS_RECOVER) return -2;
	button = TerminalKeyButtons(mapped, &prefix);
	return button ? (int) (prefix * 1000 + button) : 0;
}

EMSCRIPTEN_KEEPALIVE int emuTerminalDosKeyboard(void) { return bActive && sFrame.term != NULL && terminalDos; }

// id: a number the page gives the physical key (0..255), the same for its up
// event; key: the character, or TERMINAL_KEY_*; 0 when the layout has none.
// Returns 1 when the key was taken, 2 for the exit command (the page ignores it)
EMSCRIPTEN_KEEPALIVE int emuTerminalKeyDown(int id, int key, int shift, int ctrl)
{
	int mapped;

	if (!bActive || !terminalDos || nState != SM_RUN || (unsigned) id >= ARRAYSIZEOF(terminalHeld)) return 0;
	if (terminalHeld[id]) return 1;			// a repeat
	mapped = TerminalDosKey(key, shift != 0, ctrl != 0);
	if (mapped == TERMINAL_DOS_EXIT) return 2;
	if (mapped == TERMINAL_DOS_RECOVER)		// the real HP-71B ON-/ chord
	{
		KmlTerminalKey(114, TRUE);
		KmlTerminalKey(401, TRUE);
		KmlTerminalKey(401, FALSE);
		KmlTerminalKey(114, FALSE);
		return 1;
	}
	terminalHeld[id] = TerminalPressKey(mapped);
	return terminalHeld[id] != 0;
}

EMSCRIPTEN_KEEPALIVE int emuTerminalKeyUp(int id)
{
	if ((unsigned) id >= ARRAYSIZEOF(terminalHeld) || !terminalHeld[id]) return 0;
	KmlTerminalKey(terminalHeld[id], FALSE);
	terminalHeld[id] = 0;
	return 1;
}

EMSCRIPTEN_KEEPALIVE void emuTerminalReleaseKeys(void)
{
	UINT i;

	for (i = 0; i < ARRAYSIZEOF(terminalHeld); ++i)
		if (terminalHeld[i]) { KmlTerminalKey(terminalHeld[i], FALSE); terminalHeld[i] = 0; }
	if (terminalHintButton) { KmlTerminalKey(terminalHintButton, FALSE); terminalHintButton = 0; }
}

static int HintAt(int x, int y)
{
	int hit = 0, hint;

	EnterCriticalSection(&csGDILock);
	if (sFrame.term && sFrame.face)
		for (hint = 1; hint <= 12; ++hint)
		{
			ScaleRect r = FaceHintBounds(sFrame.face, hint);

			if (x >= r.x && x < r.x + r.w && y >= r.y && y < r.y + r.h) { hit = hint; break; }
		}
	LeaveCriticalSection(&csGDILock);
	return hit;
}

static void HintPress(int hint)
{
	EnterCriticalSection(&csGDILock);
	if (sFrame.term && sFrame.face)
	{
		sFrame.face->hintPressed = hint;
		bDirty = TRUE;
	}
	LeaveCriticalSection(&csGDILock);
}

// The mouse over a hint column (the hint strip under the glass): 1 when it was one
EMSCRIPTEN_KEEPALIVE int emuTerminalHintDown(int x, int y)
{
	int hint;

	if (!bActive || nState != SM_RUN || terminalHintButton) return 0;
	hint = HintAt(x, y);
	if (!hint) return 0;
	terminalHintButton = TerminalPressKey(TerminalDosKey(TERMINAL_KEY_F1 + hint - 1, FALSE, FALSE));
	HintPress(hint);
	return 1;
}

// The key hint under the pointer (1 to 12), 0 for none: the hand cursor, as
// ScaleTerminalHintAt() gives it in Emu71+.
EMSCRIPTEN_KEEPALIVE int emuTerminalHintAt(int x, int y)
{
	return bActive ? HintAt(x, y) : 0;
}

EMSCRIPTEN_KEEPALIVE int emuTerminalHintUp(void)
{
	UINT button = terminalHintButton;

	if (!button) return 0;
	terminalHintButton = 0;
	HintPress(0);
	KmlTerminalKey(button, FALSE);
	return 1;
}

// The glass of the Large Screen as text, for the page's copy and for checks
EMSCRIPTEN_KEEPALIVE const char *emuTerminalText(void)
{
	static char text[(TERMINAL_MAX_COLS + 1) * TERMINAL_MAX_ROWS + 1];
	int x, y, at = 0;
	const Terminal *t = &sVideo;			// the page's copy of the screen

	if (!bActive || sFrame.term == NULL || t->cols < 1 || t->cols > TERMINAL_MAX_COLS || t->rows < 1 || t->rows > TERMINAL_MAX_ROWS) { text[0] = 0; return text; }
	for (y = 0; y < t->rows; ++y)
	{
		const unsigned char *row;
		int last = -1;

		if (t->firstRow < 0 || (t->firstRow + y + 1) * t->cols > (int) sizeof(t->cells)) break;
		row = TerminalRow(t, y);
		for (x = 0; x < t->cols; ++x)
			if ((row[x] & 0x7F) > 32) last = x;
		for (x = 0; x <= last; ++x)
		{
			int c = row[x] & 0x7F;
			text[at++] = c >= 32 && c < 127 ? (char) c : ' ';
		}
		text[at++] = '\n';
	}
	text[at] = 0;
	return text;
}

// The client size, for the bridge when a document opens
void emuMainViewResize(void)
{
	if (bActive && nClientW > 0) mainViewResizeCallback(nClientW, nClientH);
	else mainViewResizeCallback(nBackgroundW, nBackgroundH);
}
