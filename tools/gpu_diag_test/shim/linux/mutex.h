#ifndef _GDT_SHIM_MUTEX_H
#define _GDT_SHIM_MUTEX_H
struct mutex { int l; };
#define DEFINE_MUTEX(name) struct mutex name = { 0 }
static inline void mutex_lock(struct mutex *m) { m->l++; }
static inline void mutex_unlock(struct mutex *m) { m->l--; }
#endif
