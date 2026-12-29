#!/usr/bin/env python3
"""The HP-71B's 512 Hz timer keeps its pace when waits are coarse.

Compiles the timer code of the shim as it is, with the calculation of the next
delay from the HP-71B's core, and lets every wait end only at a multiple of 1, 4,
8 or 15.625 ms, as browsers do on some systems. Without the catch-up (the code of
the other cores) the same callback must come out too slow, or the test is no good.
While the ROM measures the speed of its CPU, it waits for one certain value of the
timer's low byte. Then no value may be jumped over, so there is one tick in a turn.
"""
import pathlib
import subprocess
import tempfile

root = pathlib.Path(__file__).resolve().parents[1]
shim = (root / 'shim/win32-layer.c').read_text()
body = shim[shim.index('struct timerEvent {'):shim.index('MMRESULT timeGetDevCaps(')]

header = r'''
#include <assert.h>
#include <errno.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
typedef unsigned UINT, MMRESULT, DWORD;
typedef unsigned short WORD;
#define ARRAYSIZEOF(a) (sizeof(a)/sizeof((a)[0]))
typedef uintptr_t DWORD_PTR;
typedef uint64_t ULONGLONG;
typedef int BOOL;
typedef void (*LPTIMECALLBACK)(UINT,UINT,DWORD,DWORD,DWORD);
#define TRUE 1
#define FALSE 0
#define TIME_ONESHOT 0
#define TIME_PERIODIC 1
#define TIMER_LOGD(...) ((void)0)
static struct { volatile BOOL Shutdn, bShutdnWake; volatile DWORD pc; } Chipset;
static double step;							/* ms */
static volatile int turn, longest, afterWake, screens, screenTurn, screenBurst;
static volatile ULONGLONG still;		/* still: ms in which the thread stood */
static double nowMs(void) {
 struct timespec t; clock_gettime(CLOCK_MONOTONIC,&t);
 return t.tv_sec*1000.0+t.tv_nsec/1e6;
}
static ULONGLONG GetTickCount64(void) { return (ULONGLONG)nowMs()+still; }
static void pause_until(double end) {
 struct timespec t={(time_t)(end/1000),0};
 t.tv_nsec=(long)((end-t.tv_sec*1000.0)*1e6);
 while (clock_nanosleep(CLOCK_MONOTONIC,TIMER_ABSTIME,&t,NULL)==EINTR) {}
}
static void Sleep(int ms) {
 double end=nowMs()+ms;
 pause_until(((ULONGLONG)(end/step)+1)*step);
 turn=screenTurn=0;
}
static void jniDetachCurrentThread(void) {}
'''
tail = r'''
static volatile int ticks, running, wakeAt;
static WORD wCnt; static DWORD dwRefTime;
static void TimeProc(UINT id,UINT msg,DWORD user,DWORD a,DWORD b) {
 UINT uDelay; DWORD dwTime;
 (void)id;(void)msg;(void)a;(void)b;
 if (!running) return;
 if (Chipset.bShutdnWake) ++afterWake;		/* a tick before the program had its turn */
 ++ticks;
 if (++turn>longest) longest=turn;
 if (wakeAt && ticks==wakeAt) Chipset.bShutdnWake=TRUE;
 dwTime=(DWORD)GetTickCount64();			/* as in the core's timer.c */
 if (wCnt++==0) { dwRefTime=dwTime; uDelay=1; }
 else {
  uDelay=(wCnt*1000)/512; dwTime-=dwRefTime;
  if (uDelay>dwTime) uDelay-=dwTime; else uDelay=1;
 }
 assert(timeSetEvent(uDelay,0,TimeProc,user,TIME_ONESHOT));
}
static void LcdProc(UINT id,UINT msg,DWORD user,DWORD a,DWORD b) {
 (void)id;(void)msg;(void)user;(void)a;(void)b; ++screens;
 if (++screenTurn>screenBurst) screenBurst=screenTurn;
}
static void start(void) {
 static DWORD run; wCnt=0; ticks=turn=longest=0; running=1;
 assert(timeSetEvent(1,0,TimeProc,++run,TIME_ONESHOT));
}
int main(int argc,char **argv) {
 (void)argc; step=atof(argv[1]); alarm(60);
 initTimer(); pthread_mutex_init(&timerEventsLock,NULL);
 Chipset.Shutdn=TRUE;
 assert(timeSetEvent(32,0,LcdProc,0,TIME_PERIODIC));
 double from=nowMs(); int s=screens; start(); pause_until(from+4000);
 double rate=ticks/((nowMs()-from)/1000), screen=(screens-s)/((nowMs()-from)/1000);
 int normal=longest;
 /* a save holds the callbacks for less than a second: every tick comes, none in a long turn */
 emuwebTimersHold(); pause_until(nowMs()+800); emuwebTimersRelease();
 pause_until(nowMs()+2000);
 double held=ticks/((nowMs()-from)/1000); int most=longest;
 /* the thread stands still for 130 s: nothing is made up, nothing repeated */
 screenBurst=longest=0; int stood=ticks; still=130000; pause_until(nowMs()+500);
 stood=ticks-stood; int gapTurn=longest;
 int shortScreens=0;
 for (int gap=300;gap<=1300;gap+=100) {		/* the display's calls after shorter gaps */
  still+=gap; pause_until(nowMs()+150);
 }
 shortScreens=screenBurst; longest=0;
 int gapScreens=shortScreens;
 /* a running program, and a save during it: a turn is never the 16 ticks that look like none */
 Chipset.Shutdn=FALSE; pause_until(nowMs()+100); longest=0; int t=ticks; double at=nowMs();
 emuwebTimersHold(); pause_until(nowMs()+500); emuwebTimersRelease(); pause_until(nowMs()+2500);
 double awake=(ticks-t)/((nowMs()-at)/1000); int awakeTurn=longest;
 /* the ROM measures: from its first instruction to its last each value of the timer shows */
 int measured=0; static const DWORD pcs[]={0xE9F1,0xEA13,0xEA20,0xEA26,0xEA33,0xEA5C};
 for (UINT i=0;i<ARRAYSIZEOF(pcs);++i) {
  Chipset.pc=pcs[i]; pause_until(nowMs()+50); longest=0; t=ticks;
  emuwebTimersHold(); pause_until(nowMs()+100); emuwebTimersRelease(); pause_until(nowMs()+300);
  if (ticks==t) longest=99;
  if (longest>measured) measured=longest;
 }
 Chipset.pc=0xEB00; Chipset.Shutdn=TRUE; pause_until(nowMs()+500);
 /* the timer stops and starts: a new count, nothing made up for the pause */
 running=0; pause_until(nowMs()+500);
 from=nowMs(); start(); pause_until(from+1000);
 double again=ticks/((nowMs()-from)/1000);
 /* a tick wakes the calculator in the middle of a late turn; its thread takes 5 ms */
 wakeAt=ticks+20; int limit=0;
 while (!Chipset.bShutdnWake && ++limit<4000) pause_until(nowMs()+0.1);
 int woken=Chipset.bShutdnWake;
 pause_until(nowMs()+5);
 int early=afterWake;
 Chipset.Shutdn=FALSE; Chipset.bShutdnWake=FALSE;
 printf("%.1f %.1f %d %.1f %d %d %d %d %.1f %d %d %.1f %d %d\n",rate,screen,normal,held,most,
  stood,gapTurn,gapScreens,again,woken,early,awake,awakeTurn,measured);
 return 0;
}
'''

faults = 0
with tempfile.TemporaryDirectory(prefix='emu71-timer-') as tmp:
    tmp = pathlib.Path(tmp)
    (tmp / 'timer.c').write_text(header.replace('#include <time.h>', '#include <time.h>\n#include <unistd.h>')
                                 + body + tail)
    for name, define in (('hp71', '71'), ('without', '0')):
        subprocess.run(['cc', '-D_GNU_SOURCE', '-DEMUXX=' + define, '-pthread', '-g', '-O1',
                        '-fsanitize=address,undefined', str(tmp / 'timer.c'), '-o', str(tmp / name)],
                       check=True)
    for step in ('1', '4', '8', '15.625'):
        out = subprocess.run([str(tmp / 'hp71'), step], capture_output=True, text=True, timeout=70)
        assert out.returncode == 0, out.stderr
        rate, screen, normal, held, most, stood, turn, lcd, again, woken, after, awake, most_awake, measured = map(float, out.stdout.split())
        good = (abs(rate - 512) < 8 and abs(held - 512) < 10 and abs(again - 512) < 20
                and abs(screen - 31.25) < 2 and most <= 32
                and 230 < stood < 290 and turn <= 10 and lcd <= 4 and woken == 1 and after == 0
                and abs(awake - 512) < 10 and most_awake <= 15 and measured == 1)
        faults += not good
        print(f"{'PASS' if good else 'FAIL'} waits of {step} ms: {rate:.0f} ticks a second, at most "
              f"{normal:.0f} in a turn; {held:.0f} with a save of 0.8 s, at most {most:.0f}; {stood:.0f} in the half second "
              f"after 130 s in which the thread stood, at most {turn:.0f}, display at most {lcd:.0f} at once after gaps of 0.3 to 130 s; {again:.0f} after a "
              f"new start; woken {woken:.0f}, {after:.0f} ticks before the wake was served; "
              f"{awake:.0f} with a program running, at most {most_awake:.0f} in a turn, "
              f"{measured:.0f} while the ROM measures its speed")
    out = subprocess.run([str(tmp / 'without'), '15.625'], capture_output=True, text=True, timeout=70)
    slow = float(out.stdout.split()[0])
    good = slow < 200
    faults += not good
    print(f"{'PASS' if good else 'FAIL'} without the catch-up, waits of 15.625 ms: {slow:.0f} ticks a second")
raise SystemExit(1 if faults else 0)
