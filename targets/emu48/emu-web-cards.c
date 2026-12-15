// Memory cards for the HP 48SX and 48GX (GPL-2.0-or-later).
#include "core/pch.h"
#include "core/Emu48.h"
#include "core/io.h"
#include "emu-web-cards.h"
#include <emscripten.h>
#include <stdatomic.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include "emscripten/coop.h"

extern BOOL settingsPort2wr; // CreateFile uses this for szPort2Filename.

static BOOL isCardModel(void) { return cCurrentRomType == 'S' || (cCurrentRomType == 'G' && !Is48G()); }

// Emu48 stores one Saturn nibble per byte. SP68 MOPS.C mirrors port 1
// and SX port 2, and bank-switches GX port 2 in units of 128 KB.
static BOOL validSize(char model, int port, size_t bytes)
{
	if (model != 'S' && model != 'G') return FALSE;
	if (port == 1 || model == 'S') return bytes == 32 * 2048 || bytes == 128 * 2048;
	return bytes >= 128 * 2048 && bytes <= 4096 * 2048 && !(bytes & (bytes - 1));
}

static size_t imageSize(const char *file)
{
	struct stat info;
	return stat(file, &info) == 0 && S_ISREG(info.st_mode) ? info.st_size : 0;
}

static void copyName(char *name, const char *file)
{
	if (file) lstrcpyn(name, file, MAX_PATH);
}

BOOL ValidCard2(const char *file, char model)
{
	return strlen(file) < MAX_PATH && validSize(model, 2, imageSize(file));
}

void ConfigureCard2(const char *file, BOOL writable)
{
	lstrcpyn(szPort2Filename, file, ARRAYSIZEOF(szPort2Filename));
	settingsPort2wr = writable;
}

BOOL MountCard2(void)
{
	return !szPort2Filename[0] || (isCardModel() && MapPort2(szPort2Filename));
}

static BOOL FlushCard2(void)
{
	return !pbyPort2 || !bPort2Writeable || SaveMapViewToFile(pbyPort2);
}

// Port 2 maps its image file. Port 1's card is part of the document, so
// the document notes the library image the card came from and every flush
// writes the card back to it: removing or replacing the card leaves it in
// the library, with its data, for either port.
static TCHAR szPort1Filename[MAX_PATH];

const char *Card1File(void) { return szPort1Filename; }

void ConfigureCard1(const char *file)
{
	copyName(szPort1Filename, file);
}

UINT PauseForCards(void)
{
	UINT oldState = nState;
	// SM_SLEEP always signals the shutdown event. A card interrupt can leave
	// the CPU entering shutdown as the next document operation begins.
	if (isCardModel() && oldState == SM_RUN) SwitchToState(SM_SLEEP);
	SwitchToState(SM_INVALID);
	return oldState;
}

static void restoreState(UINT oldState)
{
	SwitchToState(oldState);
	DWORD start = timeGetTime();
	while (nState != nNextState && timeGetTime() - start < 3000) Sleep(0);
}

static void moduleChanged(void)
{
	if ((Chipset.IORam[CARDCTL] & ECDT) != 0 && (Chipset.IORam[TIMER2_CTRL] & RUN) != 0)
	{
		Chipset.HST |= MP;
		IOBit(SRQ2, NINT, FALSE);
		Chipset.SoftInt = TRUE;
		bInterrupt = TRUE;
	}
}

static BOOL sameFile(const char *file, const char *other)
{
	return *file && strcmp(file, other) == 0;
}

// The caller has already suspended the emulator.
static BOOL writeCard1(const char *path)
{
	size_t bytes = Chipset.Port1Size * 2048;
	FILE *file = fopen(path, "wb");
	BOOL ok = FALSE;
	if (file)
	{
		ok = fwrite(Port1, 1, bytes, file) == bytes;
		if (fclose(file) != 0) ok = FALSE;
	}
	return ok;
}

static BOOL FlushCard1(void)
{
	return !szPort1Filename[0] || !Port1 || writeCard1(szPort1Filename);
}

BOOL FlushCards(void)
{
	BOOL card1 = FlushCard1();
	BOOL card2 = FlushCard2();
	return card1 && card2;
}

EMSCRIPTEN_KEEPALIVE int emuCardsFlush(void)
{
	UINT oldState = PauseForCards();
	BOOL ok = FlushCards();
	restoreState(oldState);
	EMUWEB_RET(ok);
}

static char describeBuf[2 * MAX_PATH + 256];

// Port 1's size is in KB (legacy API). Port 2's size is in bytes. Each
// port's "file" is its library image; port 1's is "" while its card has none.
EMSCRIPTEN_KEEPALIVE const char *emuCardsDescribe(void)
{
	snprintf(describeBuf, sizeof describeBuf,
		"{\"model\":\"%c\",\"cards\":%d,\"port1\":{\"size\":%u,\"plugged\":%d,\"write\":%d,\"file\":\"%s\"},"
		"\"port2\":{\"file\":\"%s\",\"size\":%u,\"write\":%d}}",
		cCurrentRomType ? cCurrentRomType : '?', isCardModel() ? 1 : 0,
		(unsigned) Chipset.Port1Size,
		bDocumentAvail && (Chipset.cards_status & PORT1_PRESENT) ? 1 : 0,
		bDocumentAvail && (Chipset.cards_status & PORT1_WRITE) ? 1 : 0,
		Chipset.cards_status & PORT1_PRESENT ? szPort1Filename : "",
		pbyPort2 ? szPort2Filename : "", pbyPort2 ? (unsigned) (dwPort2Size * 1024) : 0u,
		pbyPort2 && bPort2Writeable ? 1 : 0);
	return describeBuf;
}

static LPBYTE readCard(const char *file, size_t bytes)
{
	LPBYTE data = malloc(bytes);
	if (!data) return NULL;
	FILE *image = fopen(file, "rb");
	BOOL ok = image && fread(data, 1, bytes, image) == bytes;
	if (image) fclose(image);
	for (size_t i = 0; ok && i < bytes; i++)
		if (data[i] > 15) ok = FALSE;
	if (ok) return data;
	free(data);
	return NULL;
}

// With a file the slot takes that library image. Without one the card in
// the slot is unplugged, or plugged back unchanged.
EMSCRIPTEN_KEEPALIVE int emuSetPort1(int plugged, int writable, const char *file)
{
	if (!bDocumentAvail || !isCardModel()) EMUWEB_RET(0);
	LPBYTE replacement = NULL;
	size_t bytes = 0;
	if (file && *file)
	{
		// A library image is in one slot at a time.
		if (sameFile(file, szPort2Filename)) EMUWEB_RET(0);
		bytes = imageSize(file);
		if (!validSize(cCurrentRomType, 1, bytes)) EMUWEB_RET(0);
		replacement = readCard(file, bytes);
		if (!replacement) EMUWEB_RET(0);
	}
	else if (!Port1) EMUWEB_RET(0);

	UINT oldState = PauseForCards();
	// The card being unplugged or replaced returns to its image first.
	if (!FlushCard1())
	{
		restoreState(oldState);
		EMUWEB_RET(0);
	}
	if (replacement)
	{
		free(Port1);
		Port1 = replacement;
		Chipset.Port1Size = bytes / 2048;
	}
	BYTE oldStatus = Chipset.cards_status;
	Chipset.cards_status &= ~(PORT1_PRESENT | PORT1_WRITE);
	if (plugged)
	{
		Chipset.cards_status |= PORT1_PRESENT;
		if (writable) Chipset.cards_status |= PORT1_WRITE;
	}
	if (!plugged) ConfigureCard1("");
	else if (replacement) ConfigureCard1(file);
	if (replacement || oldStatus != Chipset.cards_status) moduleChanged();
	restoreState(oldState);
	EMUWEB_RET(1);
}

// The card in port 1 is this library image from now on (a state that names
// it, or a rename). Nothing is copied; the image is the card's size and is
// in no other slot.
EMSCRIPTEN_KEEPALIVE int emuPort1Attach(const char *file)
{
	if (!bDocumentAvail || !isCardModel() || !Port1 || !file || !*file) EMUWEB_RET(0);
	if (!(Chipset.cards_status & PORT1_PRESENT) || sameFile(file, szPort2Filename)) EMUWEB_RET(0);
	if (imageSize(file) != Chipset.Port1Size * 2048) EMUWEB_RET(0);
	ConfigureCard1(file);
	EMUWEB_RET(1);
}

EMSCRIPTEN_KEEPALIVE int emuPort1Export(const char *path)
{
	if (!bDocumentAvail || !isCardModel() || !Port1) EMUWEB_RET(0);
	UINT oldState = PauseForCards();
	BOOL ok = writeCard1(path);
	restoreState(oldState);
	EMUWEB_RET(ok);
}

EMSCRIPTEN_KEEPALIVE int emuSetPort2(const char *file, int writable)
{
	if (!bDocumentAvail || !isCardModel() || (*file && !ValidCard2(file, cCurrentRomType))
		|| sameFile(file, szPort1Filename))
		EMUWEB_RET(0);

	UINT oldState = PauseForCards();
	if (!FlushCard2())
	{
		restoreState(oldState);
		EMUWEB_RET(0);
	}

	char previous[MAX_PATH];
	lstrcpyn(previous, szPort2Filename, ARRAYSIZEOF(previous));
	BOOL previousWrite = bPort2Writeable;
	UnmapPort2();
	ConfigureCard2(file, writable);
	BOOL ok = MountCard2();
	if (!ok)
	{
		ConfigureCard2(previous, previousWrite);
		MountCard2();
	}
	else if (strcmp(previous, file) != 0 || (*file && previousWrite != bPort2Writeable))
	{
		moduleChanged();
		Chipset.wPort2Crc = wPort2Crc;
	}
	restoreState(oldState);
	EMUWEB_RET(ok);
}

// A card keeps its data while its name changes, and stays in the port it
// is in: port 2's mapping follows the renamed file.
EMSCRIPTEN_KEEPALIVE int emuCardsRename(const char *from, const char *to)
{
	if (!bDocumentAvail || !isCardModel() || imageSize(to) != 0) EMUWEB_RET(0);
	UINT oldState = PauseForCards();
	BOOL ok = FlushCards() && rename(from, to) == 0;
	if (ok)
	{
		if (sameFile(from, szPort1Filename)) copyName(szPort1Filename, to);
		if (sameFile(from, szPort2Filename)) copyName(szPort2Filename, to);
	}
	restoreState(oldState);
	EMUWEB_RET(ok);
}

// FAT16 SD images are shared by the 49g+ and 50g. The calculator's state
// names the image in the browser library, as the Windows document does.

#define SD_IMAGE_DIR "/persist/sd/"
#define SD_MIN_MB 16
#define SD_MAX_MB 64
#define MEBIBYTE (1024U * 1024U)

static _Atomic unsigned sdWrites;

BOOL WebSdCardPathAllowed(const char *path)
{
	const size_t prefix = sizeof(SD_IMAGE_DIR) - 1;
	const char *name;
	if (strncmp(path, SD_IMAGE_DIR, prefix) != 0) return FALSE;
	name = path + prefix;
	size_t length = strspn(name, "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_.");
	return length > 4 && length <= 64 && name[0] != '.' && !name[length] &&
	       strcmp(name + length - 4, ".img") == 0;
}

void WebSdCardWritten(void) { atomic_fetch_add_explicit(&sdWrites, 1, memory_order_relaxed); }

EMSCRIPTEN_KEEPALIVE unsigned emuSdCardWrites(void)
{
	return atomic_load_explicit(&sdWrites, memory_order_relaxed);
}

EMSCRIPTEN_KEEPALIVE const char *emuSdCardImage(void)
{
	return bDocumentAvail && cCurrentRomType == 'Q' ? szSdFilename : "";
}

EMSCRIPTEN_KEEPALIVE int emuSdCardCreate(const char *path, unsigned mb)
{
	if (!bDocumentAvail || cCurrentRomType != 'Q' || !WebSdCardPathAllowed(path) ||
	    (mb != 16 && mb != 32 && mb != SD_MAX_MB)) EMUWEB_RET(0);
	UINT old = PauseForCards();
	BOOL created = SdCardCreate(path, mb);
	SdCardOpen();
	restoreState(old);
	EMUWEB_RET(created);
}

EMSCRIPTEN_KEEPALIVE int emuSdCardSelect(const char *path, int apply)
{
	if (!bDocumentAvail || cCurrentRomType != 'Q' ||
	    (*path && !WebSdCardPathAllowed(path))) EMUWEB_RET(0);
	if (*path) {
		size_t size = imageSize(path);
		if (size < SD_MIN_MB * MEBIBYTE || size > SD_MAX_MB * MEBIBYTE ||
		    size % MEBIBYTE) EMUWEB_RET(0);
	}
	if (apply && strcmp(path, szSdFilename) == 0) EMUWEB_RET(1);
	char previous[MAX_PATH];
	UINT old = PauseForCards();
	copyName(previous, szSdFilename);
	copyName(szSdFilename, path);
	BOOL opened = SdCardOpen();
	if (!opened || !apply) {
		copyName(szSdFilename, previous);
		SdCardOpen();
	} else {
		moduleChanged();
	}
	restoreState(old);
	EMUWEB_RET(opened);
}
