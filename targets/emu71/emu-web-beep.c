// SPDX-License-Identifier: GPL-2.0-or-later
#include "pch.h"
#include "Emu71.h"
#include "emu-web-beep.h"
#include "ops.h"
#include <math.h>
#include <emscripten.h>

#define CSPEED 0x2F977       // firmware clock calibration in Hz / 16
#define CALIBRATE 0x0EA5F    // CLKSPD: DAT0=A A
#define BEEP 0x0EB40         // BP+C: D[A] frequency (Hz), C[A] duration (ms)

extern BOOL soundEnabled;
extern DWORD dwWaveVol;
extern void emuweb_audio_tone(unsigned hz, unsigned ms, unsigned level);
#ifdef EMUWEB_COOP
extern void emu71CoopTimerTone(void);
#endif

static BOOL knownRom(void)
{
    // Identify the CLKSPD store and the BP+C entry of the bundled ROM.
    // A different ROM or a KML patch at either site can use its own code.
    static const BYTE calibrate[] = {1, 11, 7, 7, 9, 15, 2, 1, 4, 0, 0, 3};
    static const BYTE beep[] = {8, 10, 11, 0, 0};
    return pbyRom && dwRomSize >= BEEP + sizeof(beep)
        && memcmp(pbyRom + CALIBRATE - 7, calibrate, sizeof(calibrate)) == 0
        && memcmp(pbyRom + BEEP, beep, sizeof(beep)) == 0;
}

void emu71WebCalibrateSound(void)
{
    if (knownRom()) Nunpack(IRAM(CSPEED), T2CYCLES * 1024, 5);
}

static BOOL systemFlag(unsigned flag)
{
    // The negative system flags are stored in a separate bank, starting
    // at 2F6D9. The numbering starts at -1.
    unsigned bit = flag - 1;
    return (*IRAM(0x2F6D9 + bit / 4) & (1 << (bit % 4))) != 0;
}

BOOL emu71WebBeepOpcode(LPBYTE opcode)
{
    if (Chipset.pc != CALIBRATE && Chipset.pc != BEEP) return FALSE;
    if (!knownRom() || opcode != pbyRom + Chipset.pc) return FALSE;

    if (Chipset.pc == CALIBRATE) {
        // The ROM measures instructions between hardware timer edges.
        // Browser scheduling and Maximum speed distort that measurement.
        Nunpack(Chipset.A, T2CYCLES * 1024, 5);
        return FALSE;
    }

    // BP+C calling convention and return state follow Emu71's original
    // External1 beeper. Schedule the whole tone, then pace the CPU to the
    // same deadline independently of the audio callback or mute setting.
    unsigned hz = Npack(Chipset.D, 5), ms = Npack(Chipset.C, 5);
    Chipset.P = 0;
    Chipset.carry = !hz || systemFlag(2);
    if (!Chipset.carry) {
        if (soundEnabled && ms) {
            unsigned level = systemFlag(25) ? dwWaveVol : dwWaveVol / 6;
            emuweb_audio_tone(min(hz, 4900), ms, level);
        }
        if (bRealSpeed || soundEnabled) {
            double remaining, end = emscripten_get_now() + ms;
            while (nNextState == SM_RUN && !Chipset.IR15X &&
                   (remaining = end - emscripten_get_now()) > 0) {
                Sleep((int) min(4.0, ceil(remaining)));
#ifdef EMUWEB_COOP
                emu71CoopTimerTone();
#endif
            }
            if (nNextState != SM_RUN || Chipset.IR15X) emuweb_audio_tone(0, 0, 0);
        }
        Nunpack(Chipset.C, 0x00F, 3);
        Chipset.out = 0x00F;
        ScanKeyboard(FALSE, FALSE);
    }
    Chipset.pc = rstkpop();
    return TRUE;
}
