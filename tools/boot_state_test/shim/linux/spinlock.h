#ifndef _SHIM_LINUX_SPINLOCK_H
#define _SHIM_LINUX_SPINLOCK_H
#include <pthread.h>
typedef pthread_mutex_t spinlock_t;
#define DEFINE_SPINLOCK(x) spinlock_t x = PTHREAD_MUTEX_INITIALIZER
#define spin_lock_init(x) pthread_mutex_init((x), NULL)
#define spin_lock_irqsave(lock, flags)					\
	do {								\
		(flags) = 0;						\
		pthread_mutex_lock(lock);				\
	} while (0)
#define spin_unlock_irqrestore(lock, flags)				\
	do {								\
		(void)(flags);						\
		pthread_mutex_unlock(lock);				\
	} while (0)
#endif
