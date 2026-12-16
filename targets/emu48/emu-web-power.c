// Emu48 battery detection for the web (GPL-2.0-or-later).
#include "core/pch.h"
#include "core/Emu48.h"
#include "core/io.h"

BOOL bLowBatDisable = FALSE; // Retain the core's settings interface.

VOID GetBatteryState(BOOL *low, BOOL *critical)
{
	// The web power-status shim always reports AC power.
	*low = FALSE;
	*critical = FALSE;
}

VOID StartBatMeasure(VOID)
{
	// Apply the same update as lowbat.c on entry to RUN. Polling cannot
	// change these bits on the web. Spawning and joining a battery worker
	// on each transition can wait for a browser task while the UI is
	// synchronously waiting for the CPU to finish pausing.
	IOBit(LPD, VLBI, FALSE);
	IOBit(SRQ1, VSRQ, FALSE);
}

VOID StopBatMeasure(VOID)
{
}

#include <emscripten.h>
#include "emscripten/web-cache.h"

// Guarded patches identify the expanded ROM at the moment the core applies them.
EM_JS(void, computeRomDigest, (const BYTE *rom, DWORD length, BYTE *digest), {
    const bytes = HEAPU8.subarray(rom, rom + length);
    const known = globalThis.emuBridge?.romDigest?.(bytes);
    if (known) {
        HEAPU8.set(known, digest);
        return;
    }
    const hex = sha256HexSync(bytes);
    for (let i = 0; i < 32; ++i)
        HEAPU8[digest + i] = parseInt(hex.slice(i * 2, i * 2 + 2), 16);
});

BOOL emuRomDigest(const BYTE *rom, DWORD length, BYTE *digest)
{
    if (!emuLoadRomDigest(rom, length, digest)) {
        computeRomDigest(rom, length, digest);
        emuRememberRomDigest(rom, length, digest);
    }
    return TRUE;
}
