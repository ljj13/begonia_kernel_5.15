#ifndef _GDT_SHIM_ERRNO_H
#define _GDT_SHIM_ERRNO_H
/* Self-contained numeric values (Linux x86_64 host); deliberately does NOT
 * include glibc <errno.h>, whose bits/errno.h re-enters <linux/errno.h>. */
#define EPERM 1
#define ENOENT 2
#define EIO 5
#define EAGAIN 11
#define ENOMEM 12
#define EBUSY 16
#define ENODEV 19
#define EINVAL 22
#define ENOSYS 38
#define ENODATA 61
#define EOPNOTSUPP 95
#define ENOBUFS 105
#define IS_ERR_VALUE(x) ((unsigned long)(long)(x) >= (unsigned long)(long)-4095)
static inline void *ERR_PTR(long e) { return (void *)e; }
static inline long PTR_ERR(const void *p) { return (long)p; }
static inline int IS_ERR(const void *p) { return IS_ERR_VALUE(p); }
static inline int IS_ERR_OR_NULL(const void *p) { return !p || IS_ERR_VALUE(p); }
#endif
