#ifndef _RDT_SHIM_MUTEX_H
#define _RDT_SHIM_MUTEX_H
struct mutex { int unused; };
#define DEFINE_MUTEX(name) struct mutex name
static inline void mutex_lock(struct mutex *m) { (void)m; }
static inline void mutex_unlock(struct mutex *m) { (void)m; }
#endif
