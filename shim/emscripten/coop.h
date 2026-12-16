// Cooperative threads for the no-SharedArrayBuffer build (EMUWEB_COOP).
//
// This program is free software; you can redistribute it and/or modify it
// under the terms of the GNU General Public License as published by the
// Free Software Foundation; either version 2 of the License, or (at your
// option) any later version. See COPYING.GPL-2-PLUS.TXT.
//
// Force-included (-include) into every translation unit of a coop build.
// The shim implements Win32 threads, events and critical sections on
// pthreads; here the pthread calls it makes are renamed to a small green
// thread library (coop.c) built on Emscripten fibers and Asyncify. Every
// "thread" runs on the browser main thread and switches only where the
// original code would block (mutex contention, condition waits, Sleep,
// semaphore waits, thread join) or where coop.c ends a time slice.
//
// The emulator cores keep their source untouched; see coop-engine.c for the
// one place a time-slice check is added around the opcode loop.
#ifndef EMUWEB_COOP_H
#define EMUWEB_COOP_H
#ifdef EMUWEB_COOP

#include <pthread.h>
#include <semaphore.h>
#include <sched.h>
#include <time.h>

#ifdef __cplusplus
extern "C" {
#endif

int coop_pthread_create(pthread_t *thread, const pthread_attr_t *attr,
                        void *(*start)(void *), void *arg);
int coop_pthread_join(pthread_t thread, void **ret);
int coop_pthread_detach(pthread_t thread);
pthread_t coop_pthread_self(void);
int coop_pthread_equal(pthread_t a, pthread_t b);

int coop_mutexattr_init(pthread_mutexattr_t *attr);
int coop_mutexattr_settype(pthread_mutexattr_t *attr, int type);
int coop_mutexattr_destroy(pthread_mutexattr_t *attr);
int coop_mutex_init(pthread_mutex_t *m, const pthread_mutexattr_t *attr);
int coop_mutex_destroy(pthread_mutex_t *m);
int coop_mutex_lock(pthread_mutex_t *m);
int coop_mutex_trylock(pthread_mutex_t *m);
int coop_mutex_unlock(pthread_mutex_t *m);

int coop_cond_init(pthread_cond_t *c, const pthread_condattr_t *attr);
int coop_cond_destroy(pthread_cond_t *c);
int coop_cond_wait(pthread_cond_t *c, pthread_mutex_t *m);
int coop_cond_timedwait(pthread_cond_t *c, pthread_mutex_t *m, const struct timespec *abstime);
int coop_cond_signal(pthread_cond_t *c);
int coop_cond_broadcast(pthread_cond_t *c);

int coop_sem_init(sem_t *s, int pshared, unsigned value);
int coop_sem_destroy(sem_t *s);
int coop_sem_wait(sem_t *s);
int coop_sem_post(sem_t *s);

int coop_sched_yield(void);
int coop_nanosleep(const struct timespec *req, struct timespec *rem);
void coop_sleep_ms(double ms);

// QueryPerformanceCounter spin detection (see coop.c) and the per-opcode
// time-slice check used by coop-engine.c.
void coop_qpc_poll(void);
extern int coopOpcodeBudget;
void coop_slice_check(void);
void coop_yield_if_slice_ended(void);

// Value-returning exports whose call may switch threads lose their return
// value at the JS boundary (Asyncify rewinds the main context inside the
// export wrapper). They store it here as well; app.js reads coopLastRet().
int coop_ret(int value);
int coop_is_main(void);   // 1 on the page's own context (fiber 0)

#ifdef __cplusplus
}
#endif

#define pthread_create coop_pthread_create
#define pthread_join coop_pthread_join
#define pthread_detach coop_pthread_detach
#define pthread_self coop_pthread_self
#define pthread_equal coop_pthread_equal
#define pthread_mutexattr_init coop_mutexattr_init
#define pthread_mutexattr_settype coop_mutexattr_settype
#define pthread_mutexattr_destroy coop_mutexattr_destroy
#define pthread_mutex_init coop_mutex_init
#define pthread_mutex_destroy coop_mutex_destroy
#define pthread_mutex_lock coop_mutex_lock
#define pthread_mutex_trylock coop_mutex_trylock
#define pthread_mutex_unlock coop_mutex_unlock
#define pthread_cond_init coop_cond_init
#define pthread_cond_destroy coop_cond_destroy
#define pthread_cond_wait coop_cond_wait
#define pthread_cond_timedwait coop_cond_timedwait
#define pthread_cond_signal coop_cond_signal
#define pthread_cond_broadcast coop_cond_broadcast
#define sem_init coop_sem_init
#define sem_destroy coop_sem_destroy
#define sem_wait coop_sem_wait
#define sem_post coop_sem_post
#define sched_yield coop_sched_yield
#define nanosleep coop_nanosleep

#define EMUWEB_RET(x) return coop_ret(x)

#endif // EMUWEB_COOP

#ifndef EMUWEB_RET
#define EMUWEB_RET(x) return (x)
#endif

#endif // EMUWEB_COOP_H
