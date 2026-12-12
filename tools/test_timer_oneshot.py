#!/usr/bin/env python3
"""ASAN the actual shim timer code, forcing a one-shot free before return."""
import pathlib
import subprocess
import tempfile

root = pathlib.Path(__file__).resolve().parents[1]
s = (root / 'shim/win32-layer.c').read_text()
body = s[s.index('struct timerEvent {'):s.index('MMRESULT timeGetDevCaps(')]
# After a failed first creation, creator unlock waits for the worker's
# actual exit counter, after the production callback/free path has run.
body = body.replace('pthread_mutex_unlock(', 'test_unlock(')
header = r'''
#include <assert.h>
#include <errno.h>
#include <pthread.h>
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include <unistd.h>
typedef unsigned UINT, MMRESULT, DWORD;
typedef uintptr_t DWORD_PTR;
typedef uint64_t ULONGLONG;
typedef int BOOL;
typedef void (*LPTIMECALLBACK)(UINT,UINT,DWORD,DWORD,DWORD);
#define TRUE 1
#define FALSE 0
#define TIME_ONESHOT 0
#define TIME_PERIODIC 1
#define TIMER_LOGD(...) ((void)0)
static ULONGLONG GetTickCount64(void) {
 struct timespec t; clock_gettime(CLOCK_MONOTONIC,&t);
 return (uint64_t)t.tv_sec*1000+t.tv_nsec/1000000;
}
static void Sleep(unsigned ms) {usleep(ms*1000);}
static void jniDetachCurrentThread(void) {}
static pthread_t creator;
static unsigned target, callback_id;
static int test_unlock(pthread_mutex_t *mutex);
static int test_create(pthread_t *thread, const pthread_attr_t *attr, void *(*fn)(void *), void *arg) {
 if (!target) return EAGAIN;
 return pthread_create(thread,attr,fn,arg);
}
#define pthread_create test_create
'''
tail = r'''
static int test_unlock(pthread_mutex_t *mutex) {
 int result = pthread_mutex_unlock(mutex);
 if (pthread_equal(pthread_self(),creator)) {
   while (emuTimerMetric(1) < target) sched_yield();
 }
 return result;
}
static void callback(UINT id,UINT msg,DWORD user,DWORD a,DWORD b) {
 (void)msg;(void)user;(void)a;(void)b;
 __atomic_store_n(&callback_id,id,__ATOMIC_RELEASE);
}
int main(void) {
 alarm(30); creator=pthread_self(); initTimer();
 pthread_mutex_init(&timerEventsLock,NULL);
 // A failed worker start must not leave a timer for the next worker.
 assert(timeSetEvent(0,0,callback,0,TIME_ONESHOT)==0);
 assert(timersList.next==&timersList && timersList.prev==&timersList);
 assert(!timerThreadId && !callback_id);
 initTimer();
 for (target=1;target<=1000;target++) {
   MMRESULT id=timeSetEvent(0,0,callback,0,TIME_ONESHOT);
   assert(id==target);
   assert(id==__atomic_load_n(&callback_id,__ATOMIC_ACQUIRE));
 }
 assert(emuTimerMetric(0)==1000 && emuTimerMetric(1)==1000);
 assert(emuTimerMetric(2)==1000 && emuTimerMetric(3)==0);
 usleep(10000);
 puts("actual timer: 1000 immediate one-shots freed before return; IDs and lifecycle balanced PASS");
}
'''
with tempfile.TemporaryDirectory(prefix='emu-web-timer-') as tmp:
    tmp = pathlib.Path(tmp)
    def run(name, source):
        c = tmp / (name + '.c'); exe = tmp / name
        c.write_text(header + source + tail)
        subprocess.run(['cc','-pthread','-g','-O1','-fsanitize=address,undefined',
                        str(c),'-o',str(exe)], check=True, capture_output=True)
        return subprocess.run([str(exe)], capture_output=True, text=True, timeout=40)
    fixed = run('fixed', body)
    assert fixed.returncode == 0, fixed.stderr
    print(fixed.stdout.strip())
    old = body.replace('return timerId; // No error',
                       'return (MMRESULT) newTimer->timerId; // No error')
    assert old != body
    regression = run('old-return', old)
    assert regression.returncode != 0 and 'heap-use-after-free' in regression.stderr, regression.stderr
    print('pre-fix return under identical scheduling barrier: ASAN heap-use-after-free reproduced (expected)')
