// SPDX-License-Identifier: GPL-2.0-or-later
// The cooperative page can service events several milliseconds late. Keep
// the HP-71B's 512 Hz timer on wall time even while its CPU is in SHUTDN.
static DWORD webTimerLast;
static DWORD webTimerFraction;
static DWORD webTimerPending;

static void WebTimerStart(void)
{
    webTimerLast = timeGetTime();
    webTimerFraction = 0;
    webTimerPending = 0;
}

static BOOL WebTimerStep(BOOL sleeping, BOOL *service, BOOL *wake)
{
    DWORD now = timeGetTime();
    ULONGLONG elapsed = (ULONGLONG)(DWORD)(now - webTimerLast) * 512 + webTimerFraction;
    webTimerLast = now;
    webTimerFraction = (DWORD)(elapsed % 1000);
    webTimerPending += (DWORD)(elapsed / 1000);
    if (!webTimerPending) return FALSE;
    // When awake, the ROM counts individual changes of the low timer nibble
    // in its keyboard debounce loop. Give it instructions between ticks.
    DWORD ticks = sleeping ? webTimerPending : 1;
    webTimerPending -= ticks;
    *service = *wake = FALSE;
    for (UINT i = 0; i < ARRAYSIZEOF(Chipset.dd); ++i)
    {
        LPBYTE io = Chipset.dd[i].IORam;
        EnterCriticalSection(&csTLock);
        DWORD previous = Npack(io + (TIMER1 & 0xFF), 6);
        DWORD current = (previous - ticks) & 0xFFFFFF;
        Nunpack(io + (TIMER1 & 0xFF), current, 6);
        // The counter counts down. Its next rising sign edge is at the
        // underflow from zero. A long suspension can cross the edge even
        // when the counter is positive again by the time we service it.
        BOOL crossed = ticks > previous;
        BOOL enabled = ticks && (previous > 0x800000 || (current & 0x800000));
        if (crossed || (Chipset.dd[i].bWkeEn && enabled))
        {
            Chipset.dd[i].bWkeEn = FALSE;
            *wake = TRUE;
        }
        *service |= (current & 0x800000) && (io[DD1CTL & 0xFF] & WKE);
        LeaveCriticalSection(&csTLock);
    }
    return TRUE;
}

// Both in one section, as TimeProc() does it: not between the parts of a SHUTDN.
static void WebTimerService(BOOL service, BOOL wake)
{
    EnterCriticalSection(&csTLock);
    ChangeBit(&Chipset.SREQ, 0x01, service);
    if (wake) bRanOut = TRUE;
    LeaveCriticalSection(&csTLock);
}

void emu71CoopTimerPoll(void)
{
    BOOL service, wake;
    if (bStarted && !Chipset.Shutdn && WebTimerStep(FALSE, &service, &wake)) WebTimerService(service, wake);
}

// The web beeper is waiting on its duration with no ROM instructions
// running. The hardware timer still advances, including across a late task.
void emu71CoopTimerTone(void)
{
    BOOL service, wake;
    if (bStarted && WebTimerStep(TRUE, &service, &wake)) WebTimerService(service, wake);
}
