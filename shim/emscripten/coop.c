// Cooperative green threads for the no-SharedArrayBuffer build.
//
// This program is free software; you can redistribute it and/or modify it
// under the terms of the GNU General Public License as published by the
// Free Software Foundation; either version 2 of the License, or (at your
// option) any later version. See COPYING.GPL-2-PLUS.TXT.
//
// Why: the threaded build needs SharedArrayBuffer, which browsers grant only
// to cross-origin isolated pages, and isolation needs a secure context
// (https or localhost). A page served over plain http from a LAN address or
// host name gets neither, and service workers (the coi-sw.js fallback) are
// unavailable there too. This build runs every Win32 thread of the shim as a
// fiber on the browser main thread instead.
//
// Model. Fiber 0 is the main context: whatever JS called into WebAssembly.
// It is also the scheduler. Every other fiber switches only back to fiber 0,
// which picks the next runnable fiber round-robin. A fiber is runnable when
// its wait condition holds (mutex free, condition signalled, deadline
// passed, thread finished) or when it merely yielded.
//  - JS drives time with coopRun(budget): it runs runnable fibers until the
//    budget is spent or nothing can run, then returns how long until the
//    next deadline so the page can sleep exactly that long.
//  - When the main context itself has to wait inside an export (the core's
//    UI thread spins on Sleep(0) until the CPU thread changes state, waits
//    for a key hold time, and so on) it runs the other fibers in place until
//    its own condition holds. That is exactly what the threaded build does
//    with a blocked browser main thread, so behaviour and timing match.
//  - The CPU thread gets a time slice; coop-engine.c checks it every few
//    hundred opcodes, and coop_qpc_poll() notices the core's "wait until real
//    time catches up" spin in AdjustSpeed() and turns it into a sleep, so the
//    authentic-speed throttle costs no CPU.
#ifdef EMUWEB_COOP

#include "coop.h"

#include <emscripten.h>
#include <emscripten/fiber.h>
#include <errno.h>
#include <stdlib.h>
#include <string.h>

#define MAX_FIBERS 32
#ifndef EMUWEB_STACK_KB
#define EMUWEB_STACK_KB 256
#endif
#define DEFAULT_STACK (EMUWEB_STACK_KB * 1024)
#define ASYNC_STACK (128 * 1024)
#define MAIN_ASYNC_STACK (512 * 1024)
#define OPCODE_CHECK_INTERVAL 256

enum { W_NONE, W_MUTEX, W_COND, W_SLEEP, W_JOIN, W_SEM };

typedef struct CoopFiber {
	emscripten_fiber_t ctx;
	int id;              // 1 = main context; 0 = free slot
	int finished, detached;
	void *(*fn)(void *);
	void *arg, *ret;
	int waitKind;        // W_*
	void *waitObj;
	int waitSeq;
	double deadline;     // emscripten_get_now() ms; 0 = none
	void *cstack, *astack;
} CoopFiber;

static CoopFiber fibers[MAX_FIBERS];
static CoopFiber *cur;
static int nextId = 1, rrIndex;
static double sliceEnd;
static int lastRet, swappedSinceTake;
int coopOpcodeBudget = OPCODE_CHECK_INTERVAL;
static unsigned long long opcodeEpoch, qpcEpoch;
static int qpcStreak;
static CoopFiber *cpuFiber;   // the fiber that runs opcodes (coop-engine.c)
static double stats[4]; // switches, sleeps from spin, slices ended, run calls

static inline double now(void) { return emscripten_get_now(); }

static void ensureInit(void) {
	if (cur) return;
	CoopFiber *m = &fibers[0];
	m->id = nextId++;
	m->astack = malloc(MAIN_ASYNC_STACK);
	emscripten_fiber_init_from_current_context(&m->ctx, m->astack, MAIN_ASYNC_STACK);
	cur = m;
}

#define MUTEX_OWNER(m) (((int *) (m))[0])
#define MUTEX_COUNT(m) (((int *) (m))[1])
#define MUTEX_TYPE(m)  (((int *) (m))[2])
#define COND_SEQ(c)    (((int *) (c))[0])
#define SEM_COUNT(s)   (((int *) (s))[0])

static int isReady(CoopFiber *f, double t) {
	switch (f->waitKind) {
	case W_NONE: return 1;
	case W_MUTEX: return MUTEX_OWNER(f->waitObj) == 0 || MUTEX_OWNER(f->waitObj) == f->id;
	case W_COND: return COND_SEQ(f->waitObj) != f->waitSeq || (f->deadline && t >= f->deadline);
	case W_SLEEP: return t >= f->deadline;
	case W_JOIN: return ((CoopFiber *) f->waitObj)->finished;
	case W_SEM: return SEM_COUNT(f->waitObj) > 0;
	}
	return 1;
}

static void reap(CoopFiber *f) {
	if (!f->finished || !f->detached) return;
	free(f->cstack);
	free(f->astack);
	memset(f, 0, sizeof *f);
}

// Main context only: run one runnable fiber (not main) until it switches
// back. Returns 0 when nothing could run.
static int runOne(double until) {
	double t = now();
	for (int n = 1; n < MAX_FIBERS; ++n) {
		int i = 1 + (rrIndex + n - 1) % (MAX_FIBERS - 1);
		CoopFiber *f = &fibers[i];
		if (!f->id || f->finished || !isReady(f, t)) continue;
		rrIndex = i;
		sliceEnd = until;
		coopOpcodeBudget = OPCODE_CHECK_INTERVAL;
		cur = f;
		swappedSinceTake = 1;
		stats[0]++;
		emscripten_fiber_swap(&fibers[0].ctx, &f->ctx);
		cur = &fibers[0];
		reap(f);
		return 1;
	}
	return 0;
}

// Earliest deadline among waiting fibers, or 0 when none.
static double nextDeadline(void) {
	double d = 0;
	for (int i = 1; i < MAX_FIBERS; ++i) {
		CoopFiber *f = &fibers[i];
		if (!f->id || f->finished || !f->deadline) continue;
		if (f->waitKind != W_SLEEP && f->waitKind != W_COND) continue;
		if (!d || f->deadline < d) d = f->deadline;
	}
	return d;
}

// Block the current fiber until isReady(). Returns 1 when the deadline
// expired first (condition and timed waits), else 0.
static int block(int kind, void *obj, int seq, double deadline) {
	ensureInit();
	CoopFiber *self = cur;
	self->waitKind = kind;
	self->waitObj = obj;
	self->waitSeq = seq;
	self->deadline = deadline;
	if (self == &fibers[0]) {
		// The UI thread waits: give the time to the other threads, as the
		// threaded build's blocked main thread would.
		while (!isReady(self, now())) {
			if (!runOne(now() + 4)) {
				// Nothing runnable: everybody waits for time to pass.
			}
		}
	} else {
		emscripten_fiber_swap(&self->ctx, &fibers[0].ctx);
	}
	int timedOut = 0;
	if (kind == W_COND && COND_SEQ(obj) == seq) timedOut = 1;
	self->waitKind = W_NONE;
	self->waitObj = NULL;
	self->deadline = 0;
	return timedOut;
}

static void yieldNow(void) {
	ensureInit();
	if (cur == &fibers[0]) {
		runOne(now() + 1);
		return;
	}
	cur->waitKind = W_NONE;
	emscripten_fiber_swap(&cur->ctx, &fibers[0].ctx);
}

// ---- threads -------------------------------------------------------------

static void fiberEntry(void *p) {
	CoopFiber *f = (CoopFiber *) p;
	f->ret = f->fn(f->arg);
	f->finished = 1;
	f->waitKind = W_NONE;
	emscripten_fiber_swap(&f->ctx, &fibers[0].ctx); // never resumed
}

int coop_pthread_create(pthread_t *thread, const pthread_attr_t *attr,
                        void *(*start)(void *), void *arg) {
	ensureInit();
	size_t size = DEFAULT_STACK;
	if (attr) {
		size_t s = 0;
		if (pthread_attr_getstacksize(attr, &s) == 0 && s > size) size = s;
	}
	for (int i = 1; i < MAX_FIBERS; ++i) {
		CoopFiber *f = &fibers[i];
		if (f->id) continue;
		memset(f, 0, sizeof *f);
		f->cstack = malloc(size);
		f->astack = malloc(ASYNC_STACK);
		if (!f->cstack || !f->astack) {
			free(f->cstack); free(f->astack);
			memset(f, 0, sizeof *f);
			return EAGAIN;
		}
		f->id = nextId++;
		f->fn = start;
		f->arg = arg;
		emscripten_fiber_init(&f->ctx, fiberEntry, f, f->cstack, size, f->astack, ASYNC_STACK);
		*thread = (pthread_t) f;
		return 0;
	}
	return EAGAIN;
}

int coop_pthread_join(pthread_t thread, void **ret) {
	CoopFiber *f = (CoopFiber *) thread;
	if (!f || !f->id) return ESRCH;
	if (f == cur) return EDEADLK;
	block(W_JOIN, f, 0, 0);
	if (ret) *ret = f->ret;
	f->detached = 1;
	reap(f);
	return 0;
}

int coop_pthread_detach(pthread_t thread) {
	CoopFiber *f = (CoopFiber *) thread;
	if (!f || !f->id) return ESRCH;
	f->detached = 1;
	if (f != cur) reap(f);
	return 0;
}

pthread_t coop_pthread_self(void) {
	ensureInit();
	return (pthread_t) cur;
}

int coop_pthread_equal(pthread_t a, pthread_t b) { return a == b; }

// ---- mutexes (owner id, recursion count, type) ---------------------------
// Unlocking hands the mutex straight to a thread that waits for it (owner =
// that thread, count 0 = "handed over, not taken yet"). Without that, a
// thread that only ever lets go of the CPU while it holds a lock starves
// every waiter: the emulated CPU holds csSlowLock while it waits for real
// time to catch up (AdjustSpeed) and yields from inside that wait, so the
// page's thread waiting in KeyboardEvent -> AdjKeySpeed for the same lock
// never saw it free and spun forever. That froze the page whenever a key
// was pressed while the calculator was busy, e.g. with ON held.
// Real pthread mutexes on the threaded build don't
// starve this way.
#define MUTEX_HANDED(m) (MUTEX_OWNER(m) == cur->id && MUTEX_COUNT(m) == 0)

static void releaseMutex(pthread_mutex_t *m) {
	MUTEX_OWNER(m) = 0;
	MUTEX_COUNT(m) = 0;
	int start = cur ? (int) (cur - fibers) : 0;
	for (int n = 1; n <= MAX_FIBERS; ++n) {
		CoopFiber *f = &fibers[(start + n) % MAX_FIBERS];
		if (f->id && !f->finished && f->waitKind == W_MUTEX && f->waitObj == (void *) m) {
			MUTEX_OWNER(m) = f->id;      // count stays 0 until it takes it
			return;
		}
	}
}

int coop_mutexattr_init(pthread_mutexattr_t *attr) { *(unsigned *) attr = 0; return 0; }
int coop_mutexattr_settype(pthread_mutexattr_t *attr, int type) { *(unsigned *) attr = (unsigned) type; return 0; }
int coop_mutexattr_destroy(pthread_mutexattr_t *attr) { (void) attr; return 0; }

int coop_mutex_init(pthread_mutex_t *m, const pthread_mutexattr_t *attr) {
	memset(m, 0, sizeof *m);
	MUTEX_TYPE(m) = attr ? (int) *(const unsigned *) attr : 0;
	return 0;
}

int coop_mutex_destroy(pthread_mutex_t *m) { (void) m; return 0; }

int coop_mutex_trylock(pthread_mutex_t *m) {
	ensureInit();
	if (MUTEX_HANDED(m)) { MUTEX_COUNT(m) = 1; return 0; }
	if (MUTEX_OWNER(m) == 0) { MUTEX_OWNER(m) = cur->id; MUTEX_COUNT(m) = 1; return 0; }
	if (MUTEX_OWNER(m) == cur->id && MUTEX_TYPE(m) == PTHREAD_MUTEX_RECURSIVE) { MUTEX_COUNT(m)++; return 0; }
	return EBUSY;
}

int coop_mutex_lock(pthread_mutex_t *m) {
	ensureInit();
	for (;;) {
		int r = coop_mutex_trylock(m);
		if (r == 0) return 0;
		if (MUTEX_OWNER(m) == cur->id) return EDEADLK; // non-recursive relock
		block(W_MUTEX, m, 0, 0);
	}
}

int coop_mutex_unlock(pthread_mutex_t *m) {
	ensureInit();
	if (MUTEX_OWNER(m) != cur->id) return EPERM;
	if (--MUTEX_COUNT(m) == 0) releaseMutex(m);
	return 0;
}

// ---- condition variables (sequence counter; spurious wakeups allowed) ---

int coop_cond_init(pthread_cond_t *c, const pthread_condattr_t *attr) {
	(void) attr;
	memset(c, 0, sizeof *c);
	return 0;
}
int coop_cond_destroy(pthread_cond_t *c) { (void) c; return 0; }

static int condWait(pthread_cond_t *c, pthread_mutex_t *m, double deadline) {
	int seq = COND_SEQ(c);
	int count = MUTEX_COUNT(m);
	releaseMutex(m);
	int timedOut = block(W_COND, c, seq, deadline);
	while (MUTEX_OWNER(m) != 0 && !MUTEX_HANDED(m)) block(W_MUTEX, m, 0, 0);
	MUTEX_OWNER(m) = cur->id;
	MUTEX_COUNT(m) = count;
	return timedOut ? ETIMEDOUT : 0;
}

int coop_cond_wait(pthread_cond_t *c, pthread_mutex_t *m) {
	ensureInit();
	return condWait(c, m, 0);
}

int coop_cond_timedwait(pthread_cond_t *c, pthread_mutex_t *m, const struct timespec *abstime) {
	ensureInit();
	// abstime is CLOCK_REALTIME; convert the remaining time to our clock.
	struct timespec rt;
	clock_gettime(CLOCK_REALTIME, &rt);
	double remaining = (abstime->tv_sec - rt.tv_sec) * 1000.0 + (abstime->tv_nsec - rt.tv_nsec) / 1e6;
	if (remaining < 0) remaining = 0;
	return condWait(c, m, now() + remaining + 1e-6);
}

int coop_cond_signal(pthread_cond_t *c) { COND_SEQ(c)++; return 0; }
int coop_cond_broadcast(pthread_cond_t *c) { COND_SEQ(c)++; return 0; }

// ---- semaphores ------------------------------------------------------------

int coop_sem_init(sem_t *s, int pshared, unsigned value) {
	(void) pshared;
	memset(s, 0, sizeof *s);
	SEM_COUNT(s) = (int) value;
	return 0;
}
int coop_sem_destroy(sem_t *s) { (void) s; return 0; }
int coop_sem_wait(sem_t *s) {
	while (SEM_COUNT(s) <= 0) block(W_SEM, s, 0, 0);
	SEM_COUNT(s)--;
	return 0;
}
int coop_sem_post(sem_t *s) { SEM_COUNT(s)++; return 0; }

// ---- sleeping and yielding -------------------------------------------------

void coop_sleep_ms(double ms) {
	if (ms <= 0) { yieldNow(); return; }
	block(W_SLEEP, NULL, 0, now() + ms);
}

int coop_sched_yield(void) { yieldNow(); return 0; }

int coop_nanosleep(const struct timespec *req, struct timespec *rem) {
	if (rem) { rem->tv_sec = 0; rem->tv_nsec = 0; }
	coop_sleep_ms(req->tv_sec * 1000.0 + req->tv_nsec / 1e6);
	return 0;
}

// Called by coop-engine.c every OPCODE_CHECK_INTERVAL opcodes.
void coop_slice_check(void) {
	coopOpcodeBudget = OPCODE_CHECK_INTERVAL;
	opcodeEpoch++;
	cpuFiber = cur;
	coop_yield_if_slice_ended();
}

void coop_yield_if_slice_ended(void) {
	if (cur != &fibers[0] && now() >= sliceEnd) {
		stats[2]++;
		yieldNow();
	}
}

// QueryPerformanceCounter() hook. The cores throttle to authentic speed by
// re-reading the counter in a loop until real time has caught up with the
// emulated cycles (AdjustSpeed). Several reads with no opcode executed in
// between are that loop: sleep a little instead of burning the slice. The
// core keeps its own time reference, so it catches up on the next slice and
// the average speed stays exact.
void coop_qpc_poll(void) {
	if (!cur || cur == &fibers[0] || cur != cpuFiber) return;
	unsigned long long epoch = opcodeEpoch * OPCODE_CHECK_INTERVAL + (OPCODE_CHECK_INTERVAL - coopOpcodeBudget);
	if (epoch != qpcEpoch) { qpcEpoch = epoch; qpcStreak = 0; return; }
	if (++qpcStreak < 3) return;
	qpcStreak = 0;
	stats[1]++;
	coop_sleep_ms(1);
}

int coop_ret(int value) { lastRet = value; return value; }

// 1 on the page's own context (fiber 0, where every JS call into the core
// starts), 0 in an emulator thread.
int coop_is_main(void) { return !cur || cur == &fibers[0]; }

// ---- JS interface ----------------------------------------------------------

// Run runnable threads for up to budgetMs. Returns the milliseconds until a
// sleeping thread is due (0: work is waiting now; -1: nothing is scheduled).
EMSCRIPTEN_KEEPALIVE double coopRun(double budgetMs) {
	ensureInit();
	stats[3]++;
	double end = now() + budgetMs;
	while (now() < end) {
		if (!runOne(end)) break;
	}
	double t = now();
	for (int i = 1; i < MAX_FIBERS; ++i) {
		CoopFiber *f = &fibers[i];
		if (f->id && !f->finished && isReady(f, t)) return 0;
	}
	double d = nextDeadline();
	return d ? (d - t > 0 ? d - t : 0) : -1;
}

EMSCRIPTEN_KEEPALIVE int coopLastRet(void) { return lastRet; }

// 1 when the main context switched threads since the last call.
EMSCRIPTEN_KEEPALIVE int coopTakeSwapped(void) {
	int s = swappedSinceTake;
	swappedSinceTake = 0;
	return s;
}

EMSCRIPTEN_KEEPALIVE double coopStat(int i) { return i >= 0 && i < 4 ? stats[i] : 0; }

#endif // EMUWEB_COOP
