// Web document-owned flash storage (GPL-2.0-or-later).
#include "core/pch.h"
#include "core/Emu48.h"
#include "emu-web-flash.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

extern BOOL emuRomDigest(const BYTE *, DWORD, BYTE *);

// The flash core tracks 4K-nibble pages within the 2 MiB chip. The footer
// follows the native breakpoint list. Page numbers and count are little-endian.
enum {
	FLASH_PAGES = 4 * 1024 * 1024 / ROMPAGESIZE,
	PACKED_PAGE = ROMPAGESIZE / 2,
	RECORD_SIZE = sizeof(WORD) + PACKED_PAGE
};
static const char flashMagic[8] = "EWFLASH1";
typedef struct {
	BYTE digest[32];
	DWORD count;
	char magic[sizeof flashMagic];
} FlashFooter;
typedef struct {
	FlashFooter footer;
	BYTE *records;
} FlashSnapshot;

static BYTE romDigest[32];
static FlashSnapshot incoming, previous;
static CHAR romSource[MAX_PATH], previousSource[MAX_PATH];
static BOOL restorePreviousRom, romMismatch;

// A bundled ROM alias may now point at the model that failed to open.
static LPCTSTR ResolveRom(LPCTSTR filename)
{
	romSource[0] = 0;
	const char *slash = strrchr(filename, '/');
	const char *name = slash ? slash + 1 : filename;
	if (strcmp(name, "rom.49g")) return filename;

	const char *directory = slash ? filename : szRomDirectory[0] ? szRomDirectory : szEmuDirectory;
	size_t length = slash ? (size_t)(slash - filename) : strlen(directory);
	while (length && directory[length - 1] == '/') --length;
	if (length && directory[0] == '/') { ++directory; --length; }
	static const char assets[] = "assets/calculators";
	if (length != sizeof assets - 1 || strncmp(directory, assets, length)) return filename;
	if (restorePreviousRom && previousSource[0]) {
		strcpy(romSource, previousSource);
	} else {
		ssize_t length = readlink("/assets/calculators/rom.49g", romSource, sizeof romSource - 1);
		if (length <= 0) return filename;
		romSource[length] = 0;
	}
	return romSource;
}

VOID WebFlashSelectRom(BOOL rollback)
{
	restorePreviousRom = rollback;
}

static BOOL FlashModel(void)
{
	return cCurrentRomType == 'X' || cCurrentRomType == '2' || cCurrentRomType == 'Q';
}

BOOL WebMapRom(LPCTSTR filename)
{
	// Let the core load and unpack the ROM, with no writable backing handle.
	BOOL writable = bRomWriteable;
	bRomWriteable = FALSE;
	BOOL result = MapRom(ResolveRom(filename));
	bRomWriteable = writable;
	if (!result || !FlashModel() || dwRomSize != FLASH_PAGES * ROMPAGESIZE)
		return result;

	pbyRomDirtyPage = calloc(FLASH_PAGES, 1);
	if (!pbyRomDirtyPage || !emuRomDigest(pbyRom, dwRomSize, romDigest)) {
		WebUnmapRom();
		return FALSE;
	}
	dwRomDirtyPageSize = FLASH_PAGES;
	return TRUE;
}

VOID WebUnmapRom(VOID)
{
	// A face change may temporarily park the active ROM in pbyRomBackup.
	if (!pbyRom) return;
	free(pbyRomDirtyPage);
	pbyRomDirtyPage = NULL;
	dwRomDirtyPageSize = 0;
	UnmapRom();
}

// Take a snapshot while the core is paused. Strip transient KML patches before
// packing, so reopening with a different face can apply that face's patches.
static BOOL Capture(FlashSnapshot *snapshot)
{
	if (!pbyRomDirtyPage) return TRUE;
	DWORD count = 0;
	for (DWORD i = 0; i < FLASH_PAGES; ++i)
		count += pbyRomDirtyPage[i] != 0;
	if (!count) return TRUE;
	snapshot->records = malloc(count * RECORD_SIZE);
	if (!snapshot->records) return FALSE;
	memcpy(snapshot->footer.digest, romDigest, sizeof romDigest);
	memcpy(snapshot->footer.magic, flashMagic, sizeof flashMagic);
	snapshot->footer.count = count;

	if (bFlashRomArray) UpdatePatches(FALSE);
	BYTE *record = snapshot->records;
	for (WORD i = 0; i < FLASH_PAGES; ++i) {
		if (!pbyRomDirtyPage[i]) continue;
		memcpy(record, &i, sizeof i);
		const BYTE *page = pbyRom + i * ROMPAGESIZE;
		for (size_t j = 0; j < PACKED_PAGE; ++j)
			record[sizeof i + j] = page[2*j] | (page[2*j + 1] << 4);
		record += RECORD_SIZE;
	}
	if (bFlashRomArray) UpdatePatches(TRUE);
	return TRUE;
}

static BOOL ReadSnapshot(FILE *file)
{
	FlashFooter *footer = &incoming.footer;
	if (fseek(file, 0, SEEK_END)) return FALSE;
	long size = ftell(file);
	if (size < 0) return FALSE;
	if (size < (long)sizeof *footer) return TRUE;
	if (fseek(file, size - sizeof *footer, SEEK_SET) ||
		fread(footer, sizeof *footer, 1, file) != 1) return FALSE;
	if (memcmp(footer->magic, flashMagic, sizeof flashMagic)) return TRUE;
	if (!footer->count || footer->count > FLASH_PAGES) return FALSE;
	size_t length = footer->count * RECORD_SIZE;
	if ((size_t)size < 20 + sizeof *footer + length) return FALSE;

	incoming.records = malloc(length);
	if (!incoming.records || fseek(file, size - sizeof *footer - length, SEEK_SET) ||
		fread(incoming.records, length, 1, file) != 1) return FALSE;
	int last = -1;
	for (DWORD i = 0; i < footer->count; ++i) {
		WORD page;
		memcpy(&page, incoming.records + i * RECORD_SIZE, sizeof page);
		if (page >= FLASH_PAGES || page <= last) return FALSE;
		last = page;
	}
	return TRUE;
}

BOOL WebFlashBegin(const char *filename)
{
	if (filename) {
		FILE *file = fopen(filename, "rb");
		BOOL ok = file && ReadSnapshot(file);
		if (file) fclose(file);
		if (!ok) { WebFlashEnd(); return FALSE; }
	}
	if (Capture(&previous)) {
		if (pbyRomDirtyPage) strcpy(previousSource, romSource);
		return TRUE;
	}
	WebFlashEnd();
	return FALSE;
}

VOID WebFlashEnd(VOID)
{
	free(incoming.records);
	free(previous.records);
	incoming = (FlashSnapshot){0};
	previous = (FlashSnapshot){0};
	previousSource[0] = 0;
	romMismatch = FALSE;
}

BOOL WebFlashRomMismatch(VOID)
{
	return romMismatch;
}

static WORD PageOf(const FlashSnapshot *snapshot, DWORD i)
{
	WORD index;
	memcpy(&index, snapshot->records + i * RECORD_SIZE, sizeof index);
	return index;
}

// Write the snapshot's pages into the ROM. Without KML patches, see UpdatePatches().
static VOID PutPages(const FlashSnapshot *snapshot)
{
	for (DWORD i = 0; i < snapshot->footer.count; ++i) {
		const BYTE *packed = snapshot->records + i * RECORD_SIZE + sizeof(WORD);
		BYTE *page = pbyRom + PageOf(snapshot, i) * ROMPAGESIZE;
		for (size_t j = 0; j < PACKED_PAGE; ++j) {
			BYTE value = packed[j];
			page[2*j] = value & 15;
			page[2*j + 1] = value >> 4;
		}
	}
}

// While a state is opened, with a guarded patch applied: would the ROM have the
// state's fingerprint with the state's own flash pages, as OpenDocument compares
// it after WebFlashRestore()? The mapped pages are back in every case.
BOOL WebFlashFitsState(VOID)
{
	if (!incoming.records || cCurrentRomType != Chipset.type || !pbyRomDirtyPage ||
		memcmp(romDigest, incoming.footer.digest, sizeof romDigest)) return FALSE;
	BYTE *mapped = malloc(incoming.footer.count * ROMPAGESIZE);
	if (!mapped) return FALSE;

	WORD crc;
	UpdatePatches(FALSE);
	for (DWORD i = 0; i < incoming.footer.count; ++i)
		memcpy(mapped + i * ROMPAGESIZE, pbyRom + PageOf(&incoming, i) * ROMPAGESIZE, ROMPAGESIZE);
	PutPages(&incoming);
	UpdatePatches(TRUE);
	BOOL fits = CrcRom(&crc) && crc == Chipset.wRomCrc;
	UpdatePatches(FALSE);
	for (DWORD i = 0; i < incoming.footer.count; ++i)
		memcpy(pbyRom + PageOf(&incoming, i) * ROMPAGESIZE, mapped + i * ROMPAGESIZE, ROMPAGESIZE);
	UpdatePatches(TRUE);
	free(mapped);
	return fits;
}

// InitKML has just applied its patches. Restore raw flash before OpenDocument
// compares its fingerprint, then reapply the KML patches over the saved flash.
BOOL WebFlashRestore(BOOL rollback)
{
	const FlashSnapshot *snapshot = rollback ? &previous : &incoming;
	if (!snapshot->records || (!rollback && cCurrentRomType != Chipset.type)) return TRUE;
	if (!pbyRomDirtyPage || memcmp(romDigest, snapshot->footer.digest, sizeof romDigest)) {
		if (!rollback) romMismatch = TRUE;
		return FALSE;
	}

	UpdatePatches(FALSE);
	PutPages(snapshot);
	for (DWORD i = 0; i < snapshot->footer.count; ++i)
		pbyRomDirtyPage[PageOf(snapshot, i)] = TRUE;
	UpdatePatches(TRUE);
	return CrcRom(&wRomCrc);
}

VOID WebFlashFingerprint(VOID)
{
	if (!pbyRomDirtyPage) return;
	BOOL patch = !bFlashRomArray;
	if (patch) UpdatePatches(TRUE);
	CrcRom(&Chipset.wRomCrc);
	if (patch) UpdatePatches(FALSE);
}

BOOL WebFlashSave(const char *filename, BOOL saveAs)
{
	FlashSnapshot snapshot = {0};
	if (!Capture(&snapshot)) return FALSE;
	// Save the fingerprint of the read-array view that OpenDocument restores,
	// even when the CPU was paused during a flash status command.
	BOOL patch = pbyRomDirtyPage && !bFlashRomArray;
	if (patch) UpdatePatches(TRUE);
	BOOL ok = saveAs ? SaveDocumentAs(filename) : SaveDocument();
	if (patch) UpdatePatches(FALSE);
	if (ok && snapshot.records) {
		FILE *file = fopen(filename, "ab");
		ok = file && fwrite(snapshot.records, snapshot.footer.count * RECORD_SIZE, 1, file) == 1 &&
			 fwrite(&snapshot.footer, sizeof snapshot.footer, 1, file) == 1;
		if (file && fclose(file)) ok = FALSE;
	}
	free(snapshot.records);
	return ok;
}
