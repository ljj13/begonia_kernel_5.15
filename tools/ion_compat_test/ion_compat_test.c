// SPDX-License-Identifier: GPL-2.0-only
/*
 * ion_compat_test.c - freestanding acceptance test for the begonia legacy
 * ION ioctl front-end over DMA-BUF heaps (drivers/dma-buf/heaps/begonia_ion_compat.c).
 *
 * No libc is used.  The same source builds for LP64 aarch64 (the device ABI)
 * and for x86_64 (host ABI/layout self-test).  The 32-bit compat wire ABI is
 * checked at compile time; it cannot be executed from an LP64 process.
 *
 * The test allocates only small temporary system/uncached buffers and frees
 * them.  It never touches chargers, regulators, clocks or other hardware.
 */

typedef unsigned char U8;
typedef unsigned short U16;
typedef unsigned int U32;
typedef int S32;
typedef unsigned long long U64;
typedef long long S64;
typedef unsigned long usize;

#define NULL ((void *)0)
#define offsetof(t, m) __builtin_offsetof(t, m)
#define STATIC_ASSERT(c) _Static_assert((c), #c)

STATIC_ASSERT(sizeof(U8) == 1 && sizeof(U16) == 2 && sizeof(U32) == 4);
STATIC_ASSERT(sizeof(U64) == 8 && sizeof(S64) == 8);
STATIC_ASSERT(sizeof(usize) == 8 && sizeof(long) == 8);

/* ------------------------------------------------------------------------- */
/* Frozen userspace ABI (vendor 4.14 ION UAPI / begonia_ion_compat.c)         */
/* ------------------------------------------------------------------------- */

#define ION_FLAG_CACHED			1U
#define ION_FLAG_CACHED_NEEDS_SYNC	2U

struct ion_allocation_data {
	U64 len;
	U64 align;
	U32 heap_id_mask;
	U32 flags;
	S32 handle;
	U32 pad;		/* explicit tail padding in the shim */
};

/* 32-bit arm compat request: size_t is 4 bytes there; no tail padding. */
struct ion_compat_allocation_data {
	U32 len;
	U32 align;
	U32 heap_id_mask;
	U32 flags;
	S32 handle;
};

struct ion_fd_data {
	S32 handle;
	S32 fd;
};

struct ion_handle_data {
	S32 handle;
};

struct ion_custom_data {
	U32 cmd;
	unsigned long arg;
};

struct ion_compat_custom_data {
	U32 cmd;
	U32 arg;
};

struct ion_heap_data {
	char name[32];
	U32 type;
	U32 heap_id;
	U32 reserved0;
	U32 reserved1;
	U32 reserved2;
};

/*
 * Legacy layout is identical for 32-bit arm EABI and LP64: cnt/reserved0
 * occupy the first 8 bytes, the u64 pointer is 8-byte aligned at offset 8,
 * then the two reserved u32 words.  Total 24 bytes.
 */
struct ion_heap_query {
	U32 cnt;
	U32 reserved0;
	U64 heaps;
	U32 reserved1;
	U32 reserved2;
};

/* asm-generic ioctl encoding, valid for arm64 and x86_64 LP64. */
#define IOC_NRBITS	8
#define IOC_TYPEBITS	8
#define IOC_SIZEBITS	14
#define IOC_NRSHIFT	0
#define IOC_TYPESHIFT	(IOC_NRSHIFT + IOC_NRBITS)
#define IOC_SIZESHIFT	(IOC_TYPESHIFT + IOC_TYPEBITS)
#define IOC_DIRSHIFT	(IOC_SIZESHIFT + IOC_SIZEBITS)
#define IOC_NONE	0U
#define IOC_WRITE	1U
#define IOC_READ	2U
#define IOC(dir, type, nr, size) \
	(((U32)(dir) << IOC_DIRSHIFT) | ((U32)(type) << IOC_TYPESHIFT) | \
	 ((U32)(nr) << IOC_NRSHIFT) | ((U32)(size) << IOC_SIZESHIFT))
#define IOW(type, nr, t)	IOC(IOC_WRITE, type, nr, sizeof(t))
#define IOWR(type, nr, t)	IOC(IOC_READ | IOC_WRITE, type, nr, sizeof(t))
#define IO(type, nr)		IOC(IOC_NONE, type, nr, 0)
#define ION_REQ(x)		((long)(usize)(U32)(x))

#define ION_IOC_ALLOC		IOWR('I', 0, struct ion_allocation_data)
#define ION_IOC_COMPAT_ALLOC	IOWR('I', 0, struct ion_compat_allocation_data)
#define ION_IOC_FREE		IOWR('I', 1, struct ion_handle_data)
#define ION_IOC_MAP		IOWR('I', 2, struct ion_fd_data)
#define ION_IOC_SHARE		IOWR('I', 4, struct ion_fd_data)
#define ION_IOC_IMPORT		IOWR('I', 5, struct ion_fd_data)
#define ION_IOC_CUSTOM		IOWR('I', 6, struct ion_custom_data)
#define ION_IOC_COMPAT_CUSTOM	IOWR('I', 6, struct ion_compat_custom_data)
#define ION_IOC_SYNC		IOWR('I', 7, struct ion_fd_data)
#define ION_IOC_HEAP_QUERY	IOWR('I', 8, struct ion_heap_query)

/* 5.15 include/uapi/linux/dma-buf.h (no EXPORT_SYNC_FILE in this kernel). */
struct dma_buf_sync {
	U64 flags;
};

#define DMA_BUF_SYNC_READ	(1U << 0)
#define DMA_BUF_SYNC_WRITE	(2U << 0)
#define DMA_BUF_SYNC_RW		(DMA_BUF_SYNC_READ | DMA_BUF_SYNC_WRITE)
#define DMA_BUF_SYNC_START	(0U << 2)
#define DMA_BUF_SYNC_END	(1U << 2)

#define DMA_BUF_IOCTL_SYNC	IOW('b', 0, struct dma_buf_sync)
#define DMA_BUF_SET_NAME_A	IOW('b', 1, U32)
#define DMA_BUF_SET_NAME_B	IOW('b', 1, U64)

/* Native LP64 wire layout and ioctl numbers. */
STATIC_ASSERT(sizeof(struct ion_allocation_data) == 32);
STATIC_ASSERT(offsetof(struct ion_allocation_data, len) == 0);
STATIC_ASSERT(offsetof(struct ion_allocation_data, align) == 8);
STATIC_ASSERT(offsetof(struct ion_allocation_data, heap_id_mask) == 16);
STATIC_ASSERT(offsetof(struct ion_allocation_data, flags) == 20);
STATIC_ASSERT(offsetof(struct ion_allocation_data, handle) == 24);
STATIC_ASSERT(offsetof(struct ion_allocation_data, pad) == 28);
STATIC_ASSERT(sizeof(struct ion_fd_data) == 8);
STATIC_ASSERT(offsetof(struct ion_fd_data, handle) == 0);
STATIC_ASSERT(offsetof(struct ion_fd_data, fd) == 4);
STATIC_ASSERT(sizeof(struct ion_handle_data) == 4);
STATIC_ASSERT(sizeof(struct ion_custom_data) == 16);
STATIC_ASSERT(offsetof(struct ion_custom_data, arg) == 8);
STATIC_ASSERT(sizeof(struct ion_heap_data) == 52);
STATIC_ASSERT(offsetof(struct ion_heap_data, name) == 0);
STATIC_ASSERT(offsetof(struct ion_heap_data, type) == 32);
STATIC_ASSERT(offsetof(struct ion_heap_data, heap_id) == 36);
STATIC_ASSERT(offsetof(struct ion_heap_data, reserved0) == 40);
STATIC_ASSERT(offsetof(struct ion_heap_data, reserved1) == 44);
STATIC_ASSERT(offsetof(struct ion_heap_data, reserved2) == 48);
STATIC_ASSERT(sizeof(struct ion_heap_query) == 24);
STATIC_ASSERT(offsetof(struct ion_heap_query, heaps) == 8);
STATIC_ASSERT(offsetof(struct ion_heap_query, reserved1) == 16);
STATIC_ASSERT(offsetof(struct ion_heap_query, reserved2) == 20);
STATIC_ASSERT(ION_IOC_ALLOC == 0xc0204900U);
STATIC_ASSERT(ION_IOC_FREE == 0xc0044901U);
STATIC_ASSERT(ION_IOC_MAP == 0xc0084902U);
STATIC_ASSERT(ION_IOC_SHARE == 0xc0084904U);
STATIC_ASSERT(ION_IOC_IMPORT == 0xc0084905U);
STATIC_ASSERT(ION_IOC_CUSTOM == 0xc0104906U);
STATIC_ASSERT(ION_IOC_SYNC == 0xc0084907U);
STATIC_ASSERT(ION_IOC_HEAP_QUERY == 0xc0184908U);

/* 32-bit arm compat ABI carried by the same driver. */
STATIC_ASSERT(sizeof(struct ion_compat_allocation_data) == 20);
STATIC_ASSERT(offsetof(struct ion_compat_allocation_data, len) == 0);
STATIC_ASSERT(offsetof(struct ion_compat_allocation_data, align) == 4);
STATIC_ASSERT(offsetof(struct ion_compat_allocation_data, heap_id_mask) == 8);
STATIC_ASSERT(offsetof(struct ion_compat_allocation_data, flags) == 12);
STATIC_ASSERT(offsetof(struct ion_compat_allocation_data, handle) == 16);
STATIC_ASSERT(sizeof(struct ion_compat_custom_data) == 8);
STATIC_ASSERT(offsetof(struct ion_compat_custom_data, arg) == 4);
STATIC_ASSERT(ION_IOC_COMPAT_ALLOC == 0xc0144900U);
STATIC_ASSERT(ION_IOC_COMPAT_CUSTOM == 0xc0084906U);

STATIC_ASSERT(sizeof(struct dma_buf_sync) == 8);
STATIC_ASSERT(DMA_BUF_IOCTL_SYNC == 0x40086200U);
STATIC_ASSERT(DMA_BUF_SET_NAME_A == 0x40046201U);
STATIC_ASSERT(DMA_BUF_SET_NAME_B == 0x40086201U);

/* ------------------------------------------------------------------------- */
/* Raw Linux syscalls                                                        */
/* ------------------------------------------------------------------------- */

#if defined(__aarch64__)
#define NR_ioctl		29
#define NR_openat		56
#define NR_close		57
#define NR_fcntl		25
#define NR_dup			23
#define NR_mmap			222
#define NR_munmap		215
#define NR_write		64
#define NR_exit_group		94

static long sys6(long nr, long a0, long a1, long a2, long a3, long a4, long a5)
{
	register long x0 __asm__("x0") = a0;
	register long x1 __asm__("x1") = a1;
	register long x2 __asm__("x2") = a2;
	register long x3 __asm__("x3") = a3;
	register long x4 __asm__("x4") = a4;
	register long x5 __asm__("x5") = a5;
	register long x8 __asm__("x8") = nr;

	__asm__ volatile("svc #0"
			 : "+r"(x0)
			 : "r"(x8), "r"(x1), "r"(x2), "r"(x3), "r"(x4), "r"(x5)
			 : "memory", "cc");
	return x0;
}

__asm__(
".pushsection .text\n"
".global _start\n"
".type _start, %function\n"
"_start:\n"
"	mov x0, sp\n"
"	bl ion_test_c_start\n"
"	mov x8, #94\n"
"	svc #0\n"
"1:	b 1b\n"
".size _start, .-_start\n"
".popsection\n");
#elif defined(__x86_64__)
#define NR_write		1
#define NR_close		3
#define NR_mmap			9
#define NR_munmap		11
#define NR_ioctl		16
#define NR_dup			32
#define NR_fcntl		72
#define NR_exit_group		231
#define NR_openat		257

static long sys6(long nr, long a0, long a1, long a2, long a3, long a4, long a5)
{
	long ret;
	register long r10 __asm__("r10") = a3;
	register long r8 __asm__("r8") = a4;
	register long r9 __asm__("r9") = a5;

	__asm__ volatile("syscall"
			 : "=a"(ret)
			 : "a"(nr), "D"(a0), "S"(a1), "d"(a2),
			   "r"(r10), "r"(r8), "r"(r9)
			 : "rcx", "r11", "memory", "cc");
	return ret;
}

__asm__(
".text\n"
".global _start\n"
".type _start, @function\n"
"_start:\n"
"	mov %rsp, %rdi\n"
"	and $-16, %rsp\n"
"	call ion_test_c_start\n"
"	mov $231, %eax\n"
"	xor %edi, %edi\n"
"	syscall\n"
"1:	jmp 1b\n"
".size _start, .-_start\n");
#else
#error "Only aarch64 (device) and x86_64 (host self-test) are supported"
#endif

/* The compiler must not emit libc calls in this freestanding binary. */
void *memset(void *dst, int c, usize n)
{
	volatile U8 *d = (volatile U8 *)dst;
	while (n--)
		*d++ = (U8)c;
	return dst;
}

void *memcpy(void *dst, const void *src, usize n)
{
	volatile U8 *d = (volatile U8 *)dst;
	const U8 *s = (const U8 *)src;
	while (n--)
		*d++ = *s++;
	return dst;
}

int memcmp(const void *a, const void *b, usize n)
{
	const U8 *x = (const U8 *)a, *y = (const U8 *)b;
	while (n--) {
		if (*x != *y)
			return (int)*x - (int)*y;
		x++;
		y++;
	}
	return 0;
}

#define AT_FDCWD	(-100)
#define O_RDWR		02
#define O_CLOEXEC	02000000
#define F_GETFD		1
#define FD_CLOEXEC	1
#define PROT_READ	0x1
#define PROT_WRITE	0x2
#define MAP_SHARED	0x01

#define EPERM		1
#define ENOENT		2
#define EIO		5
#define ENXIO		6
#define EBADF		9
#define EAGAIN		11
#define ENOMEM		12
#define EACCES		13
#define EFAULT		14
#define EBUSY		16
#define ENODEV		19
#define EINVAL		22
#define ENOTTY		25
#define EOPNOTSUPP	95
#define EOVERFLOW	75
#define ENOSYS		38

static int is_err(long r)
{
	return (unsigned long)r >= (unsigned long)-4095L;
}

static long sys_openat(const char *path, int flags)
{
	return sys6(NR_openat, AT_FDCWD, (long)(usize)path, flags, 0, 0, 0);
}

static long sys_close(int fd)
{
	return sys6(NR_close, fd, 0, 0, 0, 0, 0);
}

static long sys_ioctl(int fd, U32 req, long arg)
{
	return sys6(NR_ioctl, fd, (long)(usize)req, arg, 0, 0, 0);
}

static long sys_fcntl(int fd, int cmd, long arg)
{
	return sys6(NR_fcntl, fd, cmd, arg, 0, 0, 0);
}

static long sys_dup(int fd)
{
	return sys6(NR_dup, fd, 0, 0, 0, 0, 0);
}

static long sys_write(int fd, const void *buf, usize len)
{
	return sys6(NR_write, fd, (long)(usize)buf, (long)len, 0, 0, 0);
}

static long sys_mmap(void *addr, usize len, int prot, int flags, int fd, U64 off)
{
	return sys6(NR_mmap, (long)(usize)addr, (long)len, prot, flags, fd,
		    (long)off);
}

static long sys_munmap(void *addr, usize len)
{
	return sys6(NR_munmap, (long)(usize)addr, (long)len, 0, 0, 0, 0);
}

/* ------------------------------------------------------------------------- */
/* Tiny output + test harness                                                */
/* ------------------------------------------------------------------------- */

static void out_str(const char *s)
{
	usize n = 0;

	while (s[n])
		n++;
	if (n)
		sys_write(1, s, n);
}

static void out_ch(char c)
{
	sys_write(1, &c, 1);
}

static void out_dec(long v)
{
	char buf[24];
	unsigned long u;
	int i = 0;

	if (v < 0) {
		out_ch('-');
		u = (unsigned long)-(v + 1) + 1UL;
	} else {
		u = (unsigned long)v;
	}
	do {
		buf[i++] = (char)('0' + (u % 10));
		u /= 10;
	} while (u);
	while (i)
		out_ch(buf[--i]);
}

static void out_hex(U64 v)
{
	static const char digits[] = "0123456789abcdef";
	int shift;

	out_str("0x");
	for (shift = 60; shift >= 0; shift -= 4)
		out_ch(digits[(v >> shift) & 0xf]);
}

static const char *errno_name(long e)
{
	if (e > 0)
		e = -e;
	switch (-e) {
	case EPERM: return "EPERM";
	case ENOENT: return "ENOENT";
	case EIO: return "EIO";
	case ENXIO: return "ENXIO";
	case EBADF: return "EBADF";
	case EAGAIN: return "EAGAIN";
	case ENOMEM: return "ENOMEM";
	case EACCES: return "EACCES";
	case EFAULT: return "EFAULT";
	case EBUSY: return "EBUSY";
	case ENODEV: return "ENODEV";
	case EINVAL: return "EINVAL";
	case ENOTTY: return "ENOTTY";
	case EOVERFLOW: return "EOVERFLOW";
	case EOPNOTSUPP: return "EOPNOTSUPP";
	case ENOSYS: return "ENOSYS";
	default: return "ERRNO";
	}
}

static void out_err(long r)
{
	out_dec(r);
	out_str(" (");
	out_str(errno_name(r));
	out_ch(')');
}

static unsigned g_pass, g_fail, g_skip;

static int report(const char *id, int ok, const char *desc)
{
	out_str(ok ? "[PASS] " : "[FAIL] ");
	out_str(id);
	out_ch(' ');
	out_str(desc);
	out_ch('\n');
	if (ok)
		g_pass++;
	else
		g_fail++;
	return ok;
}

static void skip(const char *id, const char *why)
{
	out_str("[SKIP] ");
	out_str(id);
	out_ch(' ');
	out_str(why);
	out_ch('\n');
	g_skip++;
}

static int expect_zero(const char *id, long r, const char *desc)
{
	int ok = (r == 0);

	report(id, ok, desc);
	if (!ok) {
		out_str("       got ");
		out_err(r);
		out_str(", expected 0\n");
	}
	return ok;
}

static int expect_errno(const char *id, long r, long want, const char *desc)
{
	int ok = (r == want);

	report(id, ok, desc);
	if (!ok) {
		out_str("       got ");
		out_err(r);
		out_str(", expected ");
		out_err(want);
		out_ch('\n');
	}
	return ok;
}

static int expect_true(const char *id, int cond, const char *desc)
{
	return report(id, cond, desc);
}

static int str_eq(const char *a, const char *b)
{
	while (*a && *a == *b) {
		a++;
		b++;
	}
	return *a == *b;
}

/* ------------------------------------------------------------------------- */
/* ioctl helpers + deterministic memory pattern                              */
/* ------------------------------------------------------------------------- */

#define PAGE_SZ	4096UL
#define BASE_LEN	(64UL * 1024UL)

static long ion_alloc(int fd, U64 len, U64 align, U32 mask, U32 flags,
		      S32 *handle_out)
{
	struct ion_allocation_data d;
	long r;

	memset(&d, 0, sizeof(d));
	d.len = len;
	d.align = align;
	d.heap_id_mask = mask;
	d.flags = flags;
	d.handle = 0x5a5a5a5a;
	r = sys_ioctl(fd, ION_IOC_ALLOC, (long)(usize)&d);
	if (handle_out)
		*handle_out = d.handle;
	return r;
}

static long ion_free(int fd, S32 handle)
{
	struct ion_handle_data d;

	d.handle = handle;
	return sys_ioctl(fd, ION_IOC_FREE, (long)(usize)&d);
}

static long ion_fd_op(int fd, U32 req, S32 handle, struct ion_fd_data *out)
{
	out->handle = handle;
	out->fd = -1;
	return sys_ioctl(fd, req, (long)(usize)out);
}

static long ion_sync(int fd, S32 handle, S32 dmabuf_fd)
{
	struct ion_fd_data d;

	d.handle = handle;
	d.fd = dmabuf_fd;
	return sys_ioctl(fd, ION_IOC_SYNC, (long)(usize)&d);
}

static long dma_sync(int fd, U64 flags)
{
	struct dma_buf_sync s;

	s.flags = flags;
	return sys_ioctl(fd, DMA_BUF_IOCTL_SYNC, (long)(usize)&s);
}

static void *dma_map(int fd, usize len)
{
	long r = sys_mmap(NULL, len, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);

	return (void *)(usize)r;
}

static void fence(void)
{
	__atomic_thread_fence(__ATOMIC_SEQ_CST);
}

static U32 pattern_word(usize i, U32 seed)
{
	return 0xa5c30000U ^ seed ^ ((U32)i * 2654435761U) ^ ((U32)i >> 7);
}

static void fill_pattern(volatile U32 *p, usize nwords, U32 seed)
{
	usize i;

	for (i = 0; i < nwords; i++)
		p[i] = pattern_word(i, seed);
	fence();
}

static int verify_pattern_impl(const volatile U32 *p, usize nwords, U32 seed,
			       U32 xor_first, U32 xor_last)
{
	usize i;

	for (i = 0; i < nwords; i++) {
		U32 want = pattern_word(i, seed);

		if (i == 0)
			want ^= xor_first;
		if (i == nwords - 1)
			want ^= xor_last;
		if (p[i] != want) {
			out_str("       mismatch at word ");
			out_dec((long)i);
			out_str(": got ");
			out_hex(p[i]);
			out_str(", want ");
			out_hex(want);
			out_ch('\n');
			return 0;
		}
	}
	return 1;
}

/* ------------------------------------------------------------------------- */
/* ABI self-test: can run on the host and under qemu-aarch64                 */
/* ------------------------------------------------------------------------- */

static void abi_self_test(void)
{
	struct ion_heap_query q;
	struct ion_allocation_data d;
	struct ion_compat_allocation_data c;
	struct ion_fd_data f;
	struct ion_custom_data cu;
	struct ion_compat_custom_data ccu;
	struct ion_heap_data h;
	struct dma_buf_sync s;

	out_str("ion_compat_test ABI self-test (compile-time layout + runtime constants)\n");
	report("ABI01", sizeof(d) == 32, "native ion_allocation_data is 32 bytes");
	report("ABI02", offsetof(struct ion_allocation_data, handle) == 24 &&
	       offsetof(struct ion_allocation_data, pad) == 28,
	       "native handle@24 pad@28 (matches explicit shim padding)");
	report("ABI03", sizeof(c) == 20 && offsetof(struct ion_compat_allocation_data, handle) == 16,
	       "compat ion_allocation_data is 20 bytes, handle@16");
	report("ABI04", sizeof(f) == 8 && sizeof(struct ion_handle_data) == 4,
	       "ion_fd_data=8, ion_handle_data=4");
	report("ABI05", sizeof(cu) == 16 && offsetof(struct ion_custom_data, arg) == 8,
	       "native ion_custom_data=16 (cmd@0 u32, arg@8 unsigned long)");
	report("ABI06", sizeof(ccu) == 8 && offsetof(struct ion_compat_custom_data, arg) == 4,
	       "compat ion_custom_data=8 (cmd@0 u32, arg@4 u32)");
	report("ABI07", sizeof(h) == 52 && offsetof(struct ion_heap_data, type) == 32 &&
	       offsetof(struct ion_heap_data, heap_id) == 36,
	       "ion_heap_data=52, name[32], type@32, heap_id@36");
	report("ABI08", sizeof(q) == 24 && offsetof(struct ion_heap_query, heaps) == 8 &&
	       offsetof(struct ion_heap_query, reserved1) == 16,
	       "ion_heap_query=24, heaps@8, reserved1@16");
	report("ABI09", ION_IOC_ALLOC == 0xc0204900U && ION_IOC_COMPAT_ALLOC == 0xc0144900U,
	       "ALLOC native=0xc0204900 compat=0xc0144900");
	report("ABI10", ION_IOC_FREE == 0xc0044901U && ION_IOC_MAP == 0xc0084902U &&
	       ION_IOC_SHARE == 0xc0084904U && ION_IOC_IMPORT == 0xc0084905U,
	       "FREE/MAP/SHARE/IMPORT numbers match frozen UAPI");
	report("ABI11", ION_IOC_CUSTOM == 0xc0104906U && ION_IOC_COMPAT_CUSTOM == 0xc0084906U &&
	       ION_IOC_SYNC == 0xc0084907U && ION_IOC_HEAP_QUERY == 0xc0184908U,
	       "CUSTOM/COMPAT_CUSTOM/SYNC/HEAP_QUERY numbers match frozen UAPI");
	report("ABI12", sizeof(s) == 8 && DMA_BUF_IOCTL_SYNC == 0x40086200U,
	       "dma_buf_sync=8, DMA_BUF_IOCTL_SYNC=0x40086200");
	report("ABI13", DMA_BUF_SET_NAME_A == 0x40046201U && DMA_BUF_SET_NAME_B == 0x40086201U,
	       "DMA_BUF_SET_NAME_A=0x40046201, _B=0x40086201");
	report("ABI14", DMA_BUF_SYNC_READ == 1 && DMA_BUF_SYNC_WRITE == 2 &&
	       DMA_BUF_SYNC_RW == 3 && DMA_BUF_SYNC_START == 0 && DMA_BUF_SYNC_END == 4,
	       "DMA_BUF_SYNC flag values READ=1 WRITE=2 RW=3 START=0 END=4");
	out_str("ABI self-test: pass=");
	out_dec((long)g_pass);
	out_str(" fail=");
	out_dec((long)g_fail);
	out_ch('\n');
}

/* ------------------------------------------------------------------------- */
/* Device acceptance tests                                                   */
/* ------------------------------------------------------------------------- */

static int run_device_tests(void)
{
	const char *ion_path = "/dev/ion";
	int ionfd = -1, client2 = -1;
	int fd_cached = -1, fd_shared = -1, fd_dup = -1, fd_import = -1;
	int fd_uncached = -1, fd_unc_shared = -1, fd_round = -1, fd_round2 = -1;
	int fd_keep = -1, imp_fd = -1;
	int h_cached = 0, h_unc = 0, h_round = 0;
	volatile U32 *m_cached = NULL, *m_shared = NULL, *m_dup = NULL;
	volatile U32 *m_import = NULL, *m_unc = NULL, *m_unc2 = NULL;
	volatile U32 *m_again = NULL, *m_keep = NULL;
	volatile U8 *m_round = NULL, *m_round2 = NULL;
	struct ion_heap_query q;
	struct ion_heap_data heaps[1];
	struct ion_fd_data fdop;
	long r, fl;
	S32 h = 0;
	usize i, nwords;

	out_str("ion_compat_test device acceptance run (LP64 native ABI)\n");

	/* ---- open ---- */
	r = sys_openat(ion_path, O_RDWR | O_CLOEXEC);
	ionfd = (int)r;
	if (!expect_true("D01", r >= 0, "open /dev/ion O_RDWR|O_CLOEXEC")) {
		out_str("       open returned ");
		out_err(r);
		out_str("; /dev/ion missing (ensure CONFIG_BEGONIA_ION_COMPAT=y and CONFIG_DMABUF_HEAPS_SYSTEM=y)\n");
		return 1;
	}
	r = sys_openat(ion_path, O_RDWR | O_CLOEXEC);
	client2 = (int)r;
	report("D02", r >= 0, "open second /dev/ion client for IMPORT/release tests");

	/* ---- ION_IOC_HEAP_QUERY ---- */
	memset(&q, 0, sizeof(q));
	q.cnt = 0;
	q.heaps = 0;
	r = sys_ioctl(ionfd, ION_IOC_HEAP_QUERY, (long)(usize)&q);
	report("Q01", r == 0 && q.cnt == 1 && q.reserved0 == 0 &&
	       q.reserved1 == 0 && q.reserved2 == 0,
	       "HEAP_QUERY(count only, NULL buffer, cnt=0) returns one heap");
	if (r != 0)
		out_str("       query failed; see next checks\n");

	memset(heaps, 0xcc, sizeof(heaps));
	memset(&q, 0, sizeof(q));
	q.cnt = 1;
	q.heaps = (U64)(usize)&heaps[0];
	r = sys_ioctl(ionfd, ION_IOC_HEAP_QUERY, (long)(usize)&q);
	report("Q02", r == 0 && q.cnt == 1 &&
	       str_eq(heaps[0].name, "ion_system_heap") &&
	       heaps[0].type == 0 && heaps[0].heap_id == 0 &&
	       heaps[0].reserved0 == 0 && heaps[0].reserved1 == 0 &&
	       heaps[0].reserved2 == 0,
	       "HEAP_QUERY enumeration: cnt=1, name=\"ion_system_heap\", type=0, heap_id=0");
	if (r != 0 || q.cnt != 1)
		out_str("       query did not return one populated entry\n");

	memset(heaps, 0, sizeof(heaps));
	memset(&q, 0, sizeof(q));
	q.cnt = 5;
	q.heaps = (U64)(usize)&heaps[0];
	r = sys_ioctl(ionfd, ION_IOC_HEAP_QUERY, (long)(usize)&q);
	report("Q03", r == 0 && q.cnt == 1 && heaps[0].heap_id == 0,
	       "HEAP_QUERY(cnt=5, room for one) writes one entry and reports cnt=1");

	memset(&q, 0, sizeof(q));
	q.cnt = 0;
	q.heaps = (U64)(usize)&heaps[0];
	r = sys_ioctl(ionfd, ION_IOC_HEAP_QUERY, (long)(usize)&q);
	expect_errno("Q04", r, -EINVAL, "HEAP_QUERY(cnt=0 with non-NULL buffer) -> EINVAL");

	memset(&q, 0, sizeof(q));
	q.cnt = 1;
	q.heaps = (U64)(usize)&heaps[0];
	q.reserved0 = 1;
	r = sys_ioctl(ionfd, ION_IOC_HEAP_QUERY, (long)(usize)&q);
	expect_errno("Q05", r, -EINVAL, "HEAP_QUERY reserved0!=0 -> EINVAL");
	q.reserved0 = 0;
	q.reserved1 = 1;
	r = sys_ioctl(ionfd, ION_IOC_HEAP_QUERY, (long)(usize)&q);
	expect_errno("Q06", r, -EINVAL, "HEAP_QUERY reserved1!=0 -> EINVAL");
	q.reserved1 = 0;
	q.reserved2 = 1;
	r = sys_ioctl(ionfd, ION_IOC_HEAP_QUERY, (long)(usize)&q);
	expect_errno("Q07", r, -EINVAL, "HEAP_QUERY reserved2!=0 -> EINVAL");

	memset(&q, 0, sizeof(q));
	q.cnt = 1;
	q.heaps = 1;
	r = sys_ioctl(ionfd, ION_IOC_HEAP_QUERY, (long)(usize)&q);
	expect_errno("Q08", r, -EFAULT, "HEAP_QUERY unmapped heaps pointer -> EFAULT");
	r = sys_ioctl(ionfd, ION_IOC_HEAP_QUERY, 0);
	expect_errno("Q09", r, -EFAULT, "HEAP_QUERY NULL argument -> EFAULT");

	/* ---- valid allocations ---- */
	r = ion_alloc(ionfd, PAGE_SZ, 0, 1, 0, &h_unc);
	if (expect_zero("A01", r, "ALLOC uncached: len=4096 align=0 mask=bit0 flags=0"))
		report("A02", h_unc > 0 && h_unc != 0x5a5a5a5a,
		       "ALLOC uncached returned positive handle");
	else
		h_unc = 0;

	r = ion_alloc(ionfd, BASE_LEN, PAGE_SZ, 1,
		      ION_FLAG_CACHED | ION_FLAG_CACHED_NEEDS_SYNC, &h_cached);
	if (expect_zero("A03", r, "ALLOC cached: len=65536 align=4096 mask=bit0 flags=CACHED|NEEDS_SYNC"))
		report("A04", h_cached > 0 && h_cached != h_unc,
		       "ALLOC cached returned distinct positive handle");
	else
		h_cached = 0;

	r = ion_alloc(ionfd, PAGE_SZ, 256, 1, ION_FLAG_CACHED_NEEDS_SYNC, &h);
	report("A05", r == 0 && h > 0,
	       "ALLOC flags=CACHED_NEEDS_SYNC only and align=256 is accepted");
	if (r != 0 || h <= 0)
		h = 0;

	r = ion_alloc(ionfd, PAGE_SZ + 123, 0, 1, 0, &h_round);
	if (expect_zero("A06", r, "ALLOC len=4219 (non-page-multiple) is accepted and page-rounded"))
		report("A07", h_round > 0, "page-rounded ALLOC returned positive handle");
	else
		h_round = 0;

	/* ---- invalid ALLOC arguments: all must be rejected before allocation ---- */
	r = ion_alloc(ionfd, 0, 0, 1, 0, NULL);
	expect_errno("A08", r, -EINVAL, "ALLOC zero length -> EINVAL");
	r = ion_alloc(ionfd, PAGE_SZ, 0, 0, 0, NULL);
	expect_errno("A09", r, -EINVAL, "ALLOC heap_id_mask=0 -> EINVAL");
	r = ion_alloc(ionfd, PAGE_SZ, 0, 2, 0, NULL);
	expect_errno("A10", r, -EINVAL, "ALLOC non-system heap bit only (mask=2) -> EINVAL");
	r = ion_alloc(ionfd, PAGE_SZ, 0, 0xfffffffeU, 0, NULL);
	expect_errno("A11", r, -EINVAL, "ALLOC mask without system bit -> EINVAL");
	r = ion_alloc(ionfd, PAGE_SZ, 0, 1, 4, NULL);
	expect_errno("A12", r, -EINVAL, "ALLOC unknown flags bit 2 -> EINVAL");
	r = ion_alloc(ionfd, PAGE_SZ, 0, 1, 0x80000000U, NULL);
	expect_errno("A13", r, -EINVAL, "ALLOC unknown flags bit 31 -> EINVAL");
	r = ion_alloc(ionfd, PAGE_SZ, 3, 1, 0, NULL);
	expect_errno("A14", r, -EINVAL, "ALLOC align=3 (not power of two) -> EINVAL");
	r = ion_alloc(ionfd, PAGE_SZ, 8192, 1, 0, NULL);
	expect_errno("A15", r, -EINVAL, "ALLOC align=8192 (> PAGE_SIZE) -> EINVAL");
	r = ion_alloc(ionfd, ~0ULL, 0, 1, 0, NULL);
	expect_errno("A16", r, -EINVAL, "ALLOC len=U64_MAX -> EINVAL (no allocator call)");
	r = ion_alloc(ionfd, ~0ULL - (PAGE_SZ - 2), 0, 1, 0, NULL);
	expect_errno("A17", r, -EINVAL, "ALLOC len=U64_MAX-(PAGE_SIZE-2) -> EINVAL (above driver maximum)");
	r = ion_alloc(ionfd, 1ULL << 63, 0, 1, 0, NULL);
	expect_errno("A18", r, -EINVAL, "ALLOC len=2^63 -> EINVAL (above driver maximum)");
	r = ion_alloc(ionfd, PAGE_SZ, ~0ULL, 1, 0, NULL);
	expect_errno("A19", r, -EINVAL, "ALLOC align=U64_MAX -> EINVAL");
	r = sys_ioctl(ionfd, ION_IOC_ALLOC, 0);
	expect_errno("A20", r, -EFAULT, "ALLOC NULL argument -> EFAULT");

	/* ---- wrong ABI / unsupported ioctls ---- */
	{
		struct ion_compat_allocation_data c;

		memset(&c, 0, sizeof(c));
		c.len = PAGE_SZ;
		c.heap_id_mask = 1;
		r = sys_ioctl(ionfd, ION_IOC_COMPAT_ALLOC, (long)(usize)&c);
		expect_errno("A21", r, -ENOTTY,
			     "compat-size ALLOC request number from an LP64 task -> ENOTTY");
	}
	r = sys_ioctl(ionfd, IO('I', 0x7e), 0);
	expect_errno("A22", r, -ENOTTY, "unknown ION ioctl number -> ENOTTY");
	{
		struct ion_custom_data cu;

		memset(&cu, 0, sizeof(cu));
		cu.cmd = 0x12345678U;
		r = sys_ioctl(ionfd, ION_IOC_CUSTOM, (long)(usize)&cu);
		expect_errno("A23", r, -ENOTTY, "ION_IOC_CUSTOM has no backend -> ENOTTY");
	}

	/* ---- invalid FREE / MAP / SHARE ---- */
	if (h > 0)
		expect_zero("F01", ion_free(ionfd, h),
			    "FREE temporary flags=NEEDS_SYNC allocation -> 0");
	r = ion_free(ionfd, 0);
	expect_errno("F02", r, -EINVAL, "FREE handle 0 -> EINVAL");
	r = ion_free(ionfd, 0x7fffffff);
	expect_errno("F03", r, -EINVAL, "FREE nonexistent handle -> EINVAL");
	r = sys_ioctl(ionfd, ION_IOC_FREE, 0);
	expect_errno("F04", r, -EFAULT, "FREE NULL argument -> EFAULT");
	if (h > 0) {
		fdop.handle = h;
		fdop.fd = -1;
		r = sys_ioctl(ionfd, ION_IOC_MAP, (long)(usize)&fdop);
		expect_errno("F05", r, -EINVAL, "MAP after FREE of that handle -> EINVAL");
	}
	fdop.handle = 0x7fffffff;
	fdop.fd = -1;
	r = sys_ioctl(ionfd, ION_IOC_MAP, (long)(usize)&fdop);
	expect_errno("F06", r, -EINVAL, "MAP nonexistent handle -> EINVAL");
	r = sys_ioctl(ionfd, ION_IOC_SHARE, (long)(usize)&fdop);
	expect_errno("F07", r, -EINVAL, "SHARE nonexistent handle -> EINVAL");
	r = sys_ioctl(ionfd, ION_IOC_MAP, 0);
	expect_errno("F08", r, -EFAULT, "MAP NULL argument -> EFAULT");
	r = sys_ioctl(ionfd, ION_IOC_SHARE, 0);
	expect_errno("F09", r, -EFAULT, "SHARE NULL argument -> EFAULT");

	/* ---- cached path: MAP / SHARE / dup / mmap / sync ---- */
	if (h_cached > 0) {
		memset(&fdop, 0, sizeof(fdop));
		r = ion_fd_op(ionfd, ION_IOC_MAP, h_cached, &fdop);
		if (expect_zero("M01", r, "MAP cached handle -> fd") && fdop.fd >= 0) {
			fd_cached = fdop.fd;
			report("M02", fdop.handle == h_cached,
			       "MAP leaves input handle field unchanged");
			fl = sys_fcntl(fd_cached, F_GETFD, 0);
			report("M03", fl >= 0 && (fl & FD_CLOEXEC) != 0,
			       "MAP fd has FD_CLOEXEC set");
		}

		memset(&fdop, 0, sizeof(fdop));
		r = ion_fd_op(ionfd, ION_IOC_SHARE, h_cached, &fdop);
		if (expect_zero("M04", r, "SHARE cached handle -> second fd") && fdop.fd >= 0) {
			fd_shared = fdop.fd;
			report("M05", fd_shared != fd_cached && fdop.handle == h_cached,
			       "SHARE returns a different fd and echoes the handle");
			fl = sys_fcntl(fd_shared, F_GETFD, 0);
			report("M06", fl >= 0 && (fl & FD_CLOEXEC) != 0,
			       "SHARE fd has FD_CLOEXEC set");
		}
	}

	if (fd_cached >= 0) {
		r = sys_dup(fd_cached);
		fd_dup = (int)r;
		if (report("L01", r >= 0 && fd_dup != fd_cached,
			   "dup(MAP fd) returns a new descriptor")) {
			fl = sys_fcntl(fd_dup, F_GETFD, 0);
			report("L02", fl >= 0 && (fl & FD_CLOEXEC) == 0,
			       "dup() descriptor has FD_CLOEXEC clear (dup semantics)");
		}
	}

	if (fd_cached >= 0) {
		m_cached = dma_map(fd_cached, BASE_LEN);
		report("P01", !is_err((long)m_cached),
		       "mmap cached dmabuf fd, 64 KiB PROT_READ|WRITE MAP_SHARED");
		if (is_err((long)m_cached))
			m_cached = NULL;
	}
	if (fd_shared >= 0) {
		m_shared = dma_map(fd_shared, BASE_LEN);
		report("P02", !is_err((long)m_shared),
		       "mmap SHARE fd of same cached buffer");
		if (is_err((long)m_shared))
			m_shared = NULL;
	}
	if (fd_dup >= 0) {
		m_dup = dma_map(fd_dup, BASE_LEN);
		report("P03", !is_err((long)m_dup), "mmap dup() fd of same cached buffer");
		if (is_err((long)m_dup))
			m_dup = NULL;
	}

	nwords = BASE_LEN / sizeof(U32);
	if (m_cached && m_shared && m_dup) {
		expect_zero("S01", dma_sync(fd_cached, DMA_BUF_SYNC_RW | DMA_BUF_SYNC_START),
			    "DMA_BUF_IOCTL_SYNC START RW on cached fd -> 0");
		fill_pattern(m_cached, nwords, 0x11);
		expect_zero("S02", dma_sync(fd_cached, DMA_BUF_SYNC_RW | DMA_BUF_SYNC_END),
			    "DMA_BUF_IOCTL_SYNC END RW after CPU writes -> 0");
		expect_zero("S03", ion_sync(ionfd, h_cached, fd_cached),
			    "legacy ION_IOC_SYNC(flush) with dmabuf fd -> 0");
		expect_zero("S04", dma_sync(fd_shared, DMA_BUF_SYNC_READ | DMA_BUF_SYNC_START),
			    "DMA_BUF_IOCTL_SYNC START READ on SHARE fd -> 0");
		fence();
		report("P04", verify_pattern_impl(m_shared, nwords, 0x11, 0, 0),
		       "all 16384 words written via MAP fd are visible via SHARE mmap");
		expect_zero("S05", dma_sync(fd_shared, DMA_BUF_SYNC_READ | DMA_BUF_SYNC_END),
			    "DMA_BUF_IOCTL_SYNC END READ on SHARE fd -> 0");

		expect_zero("S06", dma_sync(fd_shared, DMA_BUF_SYNC_WRITE | DMA_BUF_SYNC_START),
			    "DMA_BUF_IOCTL_SYNC START WRITE on SHARE fd -> 0");
		m_shared[0] ^= 0x00ff00ffU;
		m_shared[nwords - 1] ^= 0x5a5aa5a5U;
		fence();
		expect_zero("S07", dma_sync(fd_shared, DMA_BUF_SYNC_WRITE | DMA_BUF_SYNC_END),
			    "DMA_BUF_IOCTL_SYNC END WRITE after SHARE writes -> 0");
		expect_zero("S08", dma_sync(fd_dup, DMA_BUF_SYNC_READ | DMA_BUF_SYNC_START),
			    "DMA_BUF_IOCTL_SYNC START READ on dup fd -> 0");
		fence();
		report("P05", verify_pattern_impl(m_dup, nwords, 0x11, 0x00ff00ffU, 0x5a5aa5a5U),
		       "mutations through SHARE are visible via dup fd mmap");
		expect_zero("S09", dma_sync(fd_dup, DMA_BUF_SYNC_READ | DMA_BUF_SYNC_END),
			    "DMA_BUF_IOCTL_SYNC END READ on dup fd -> 0");
		fence();
		report("P06", verify_pattern_impl(m_cached, nwords, 0x11, 0x00ff00ffU, 0x5a5aa5a5U),
		       "MAP fd mapping observes SHARE mutations (shared pages)");
	} else {
		skip("S01-S09", "cached mmap prerequisite failed");
	}

	if (fd_cached >= 0 && fd_shared >= 0 && fd_dup >= 0) {
		expect_zero("S10", dma_sync(fd_shared, DMA_BUF_SYNC_READ | DMA_BUF_SYNC_START),
			    "SYNC flags READ|START (1) accepted");
		expect_zero("S11", dma_sync(fd_shared, DMA_BUF_SYNC_READ | DMA_BUF_SYNC_END),
			    "SYNC flags READ|END (5) accepted");
		expect_zero("S12", dma_sync(fd_cached, DMA_BUF_SYNC_WRITE | DMA_BUF_SYNC_START),
			    "SYNC flags WRITE|START (2) accepted");
		expect_zero("S13", dma_sync(fd_cached, DMA_BUF_SYNC_WRITE | DMA_BUF_SYNC_END),
			    "SYNC flags WRITE|END (6) accepted");
		expect_zero("S14", dma_sync(fd_dup, DMA_BUF_SYNC_RW | DMA_BUF_SYNC_START),
			    "SYNC flags RW|START (3) accepted");
		expect_zero("S15", dma_sync(fd_dup, DMA_BUF_SYNC_RW | DMA_BUF_SYNC_END),
			    "SYNC flags RW|END (7) accepted");
		expect_errno("S16", dma_sync(fd_cached, 0), -EINVAL,
			     "SYNC flags 0 (no direction) -> EINVAL");
		expect_errno("S17", dma_sync(fd_cached, DMA_BUF_SYNC_END), -EINVAL,
			     "SYNC END only without READ/WRITE direction -> EINVAL");
		expect_errno("S18", dma_sync(fd_cached, 8), -EINVAL,
			     "SYNC undefined flag bit 3 -> EINVAL");
		expect_errno("S19", dma_sync(fd_cached, 0xff), -EINVAL,
			     "SYNC undefined flag bits -> EINVAL");
		expect_errno("S20", dma_sync(fd_cached, ~0ULL), -EINVAL,
			     "SYNC flags all ones -> EINVAL");
		expect_zero("S21", dma_sync(fd_cached, DMA_BUF_SYNC_READ | DMA_BUF_SYNC_START),
			    "SYNC valid operation still succeeds after rejected calls");
		expect_zero("S21b", dma_sync(fd_cached, DMA_BUF_SYNC_READ | DMA_BUF_SYNC_END),
			    "SYNC END READ after recovery -> 0");
		r = sys_ioctl(ionfd, DMA_BUF_IOCTL_SYNC, 0);
		expect_errno("S22", r, -ENOTTY,
			     "dma-buf SYNC ioctl sent to the /dev/ion fd -> ENOTTY");
	} else {
		skip("S10-S22", "cached fds prerequisite failed");
	}

	/* ---- legacy ION_IOC_SYNC argument handling ---- */
	if (fd_cached >= 0) {
		r = ion_sync(ionfd, h_cached, 0x7fffffff);
		expect_errno("Y01", r, -EBADF, "ION_IOC_SYNC with invalid dmabuf fd -> EBADF");
		r = ion_sync(ionfd, h_cached, ionfd);
		expect_errno("Y02", r, -EINVAL, "ION_IOC_SYNC with /dev/ion fd as dmabuf fd -> EINVAL");
		r = sys_ioctl(ionfd, ION_IOC_SYNC, 0);
		expect_errno("Y03", r, -EFAULT, "ION_IOC_SYNC NULL argument -> EFAULT");
		r = ion_sync(ionfd, 0x7fffffff, fd_cached);
		expect_zero("Y04", r,
			    "ION_IOC_SYNC addresses the dmabuf fd only; stale handle field is ignored");
	} else {
		skip("Y01-Y04", "cached fd prerequisite failed");
	}

	/* ---- core DMA-BUF naming ioctls reached through the exported fd ---- */
	if (fd_cached >= 0 && fd_dup >= 0) {
		r = sys_ioctl(fd_cached, DMA_BUF_SET_NAME_B, (long)(usize)"ion-compat-acceptance");
		expect_zero("N01", r, "DMA_BUF_SET_NAME_B on cached dmabuf fd -> 0");
		r = sys_ioctl(fd_dup, DMA_BUF_SET_NAME_A, (long)(usize)"ion-compat-renamed");
		expect_zero("N02", r, "DMA_BUF_SET_NAME_A rename through dup fd -> 0");
		{
			static const char longname[] =
				"ion-compat-name-that-is-definitely-longer-than-32-bytes";

			r = sys_ioctl(fd_cached, DMA_BUF_SET_NAME_B, (long)(usize)longname);
			expect_errno("N03", r, -EINVAL,
				     "DMA_BUF_SET_NAME with name longer than 32 bytes -> EINVAL");
			r = sys_ioctl(fd_cached, DMA_BUF_SET_NAME_B, 0);
			expect_errno("N04", r, -EFAULT, "DMA_BUF_SET_NAME NULL pointer -> EFAULT");
		}
		expect_zero("N05", dma_sync(fd_cached, DMA_BUF_SYNC_READ | DMA_BUF_SYNC_START),
			    "dmabuf remains usable after naming ioctls");
		expect_zero("N05b", dma_sync(fd_cached, DMA_BUF_SYNC_READ | DMA_BUF_SYNC_END),
			    "dmabuf SYNC END after naming ioctls -> 0");
	} else {
		skip("N01-N05b", "cached fd prerequisite failed");
	}
	skip("N06", "DMA_BUF_IOCTL_EXPORT_SYNC_FILE not defined in this 5.15 UAPI; no sync_file export/attach ioctl to call");
	skip("N07", "dma-buf device attachment is a kernel-importers-only API; userspace coverage here is ION IMPORT + second client");

	/* ---- uncached path ---- */
	if (h_unc > 0) {
		memset(&fdop, 0, sizeof(fdop));
		r = ion_fd_op(ionfd, ION_IOC_MAP, h_unc, &fdop);
		if (expect_zero("M07", r, "MAP uncached handle -> fd") && fdop.fd >= 0) {
			fd_uncached = fdop.fd;
			fl = sys_fcntl(fd_uncached, F_GETFD, 0);
			report("M08", fl >= 0 && (fl & FD_CLOEXEC) != 0,
			       "MAP uncached fd has FD_CLOEXEC set");
		}
		memset(&fdop, 0, sizeof(fdop));
		r = ion_fd_op(ionfd, ION_IOC_SHARE, h_unc, &fdop);
		if (expect_zero("M09", r, "SHARE uncached handle -> second fd") && fdop.fd >= 0) {
			fd_unc_shared = fdop.fd;
			report("M10", fd_unc_shared != fd_uncached,
			       "SHARE uncached returns a different fd");
		}
	} else {
		skip("M07-M10", "uncached allocation failed");
	}
	if (fd_uncached >= 0) {
		m_unc = dma_map(fd_uncached, PAGE_SZ);
		report("P07", !is_err((long)m_unc), "mmap uncached dmabuf fd (4096 bytes)");
		if (is_err((long)m_unc))
			m_unc = NULL;
	}
	if (fd_unc_shared >= 0) {
		m_unc2 = dma_map(fd_unc_shared, PAGE_SZ);
		report("P08", !is_err((long)m_unc2), "mmap SHARE fd of same uncached buffer");
		if (is_err((long)m_unc2))
			m_unc2 = NULL;
	}
	if (m_unc && m_unc2) {
		expect_zero("U01", dma_sync(fd_uncached, DMA_BUF_SYNC_RW | DMA_BUF_SYNC_START),
			    "SYNC START RW on uncached fd -> 0");
		fill_pattern(m_unc, PAGE_SZ / sizeof(U32), 0x22);
		expect_zero("U02", dma_sync(fd_uncached, DMA_BUF_SYNC_RW | DMA_BUF_SYNC_END),
			    "SYNC END RW after writing uncached mapping -> 0");
		expect_zero("U03", ion_sync(ionfd, h_unc, fd_uncached),
			    "legacy ION_IOC_SYNC on uncached fd -> 0");
		expect_zero("U04", dma_sync(fd_unc_shared, DMA_BUF_SYNC_READ | DMA_BUF_SYNC_START),
			    "SYNC START READ on uncached SHARE fd -> 0");
		fence();
		report("U05", verify_pattern_impl(m_unc2, PAGE_SZ / sizeof(U32), 0x22, 0, 0),
		       "all 1024 words written through uncached MAP fd visible via SHARE mmap");
		expect_zero("U06", dma_sync(fd_unc_shared, DMA_BUF_SYNC_READ | DMA_BUF_SYNC_END),
			    "SYNC END READ on uncached SHARE fd -> 0");
	} else {
		skip("U01-U06", "uncached mmap prerequisite failed");
	}

	/* ---- page rounding: request 4096+123, upstream rounds to 8192 ---- */
	if (h_round > 0) {
		memset(&fdop, 0, sizeof(fdop));
		r = ion_fd_op(ionfd, ION_IOC_MAP, h_round, &fdop);
		if (expect_zero("M11", r, "MAP handle of 4219-byte request -> fd") && fdop.fd >= 0)
			fd_round = fdop.fd;
		memset(&fdop, 0, sizeof(fdop));
		r = ion_fd_op(ionfd, ION_IOC_SHARE, h_round, &fdop);
		if (expect_zero("M12", r, "SHARE handle of 4219-byte request -> second fd") && fdop.fd >= 0)
			fd_round2 = fdop.fd;
	} else {
		skip("M11-M12", "page-rounded allocation failed");
	}
	if (fd_round >= 0) {
		m_round = (volatile U8 *)dma_map(fd_round, 2 * PAGE_SZ);
		report("P09", !is_err((long)m_round), "mmap rounded buffer with two-page length");
		if (is_err((long)m_round))
			m_round = NULL;
	}
	if (fd_round2 >= 0) {
		m_round2 = (volatile U8 *)dma_map(fd_round2, 2 * PAGE_SZ);
		report("P10", !is_err((long)m_round2), "mmap SHARE fd of rounded buffer");
		if (is_err((long)m_round2))
			m_round2 = NULL;
	}
	if (m_round && m_round2) {
		expect_zero("T01", dma_sync(fd_round, DMA_BUF_SYNC_RW | DMA_BUF_SYNC_START),
			    "SYNC START RW on rounded buffer");
		for (i = 0; i < 2 * PAGE_SZ; i += 61)
			m_round[i] = (U8)(0x31 + (i / 61));
		m_round[2 * PAGE_SZ - 1] = 0x7e;
		fence();
		expect_zero("T02", dma_sync(fd_round, DMA_BUF_SYNC_RW | DMA_BUF_SYNC_END),
			    "SYNC END RW after writing both rounded pages");
		expect_zero("T03", dma_sync(fd_round2, DMA_BUF_SYNC_READ | DMA_BUF_SYNC_START),
			    "SYNC START READ on rounded SHARE fd");
		fence();
		{
			int same = 1;

			for (i = 0; i < 2 * PAGE_SZ; i += 61)
				if (m_round2[i] != (U8)(0x31 + (i / 61)))
					same = 0;
			if (m_round2[2 * PAGE_SZ - 1] != 0x7e)
				same = 0;
			report("T04", same,
			       "tail of second page (offset 8191) and strided bytes visible via SHARE mmap");
		}
		expect_zero("T05", dma_sync(fd_round2, DMA_BUF_SYNC_READ | DMA_BUF_SYNC_END),
			    "SYNC END READ on rounded SHARE fd");
	} else {
		skip("T01-T05", "rounded-buffer mmap prerequisite failed");
	}

	/* ---- ION_IOC_IMPORT, second client, stale handle and fd lifetime ---- */
	if (client2 >= 0 && fd_cached >= 0) {
		memset(&fdop, 0, sizeof(fdop));
		fdop.handle = 0x13572468;
		fdop.fd = fd_cached;
		r = sys_ioctl(client2, ION_IOC_IMPORT, (long)(usize)&fdop);
		if (expect_zero("I01", r, "IMPORT dmabuf fd into second ION client -> new handle") &&
		    fdop.handle > 0) {
			fd_import = fdop.handle;
			report("I02", fdop.fd == fd_cached,
			       "IMPORT preserves input fd field and returns handle");
		} else {
			fd_import = 0;
		}
	} else {
		skip("I01-I02", "second client or cached fd unavailable");
	}

	if (client2 >= 0 && fd_import > 0) {
		memset(&fdop, 0, sizeof(fdop));
		r = ion_fd_op(client2, ION_IOC_MAP, fd_import, &fdop);
		if (expect_zero("I03", r, "MAP imported handle in second client -> fd") && fdop.fd >= 0)
			imp_fd = fdop.fd;
	}
	if (imp_fd >= 0) {
		m_import = dma_map(imp_fd, BASE_LEN);
		report("P11", !is_err((long)m_import), "mmap dma-buf imported through second ION client");
		if (is_err((long)m_import))
			m_import = NULL;
		if (m_import) {
			expect_zero("I04", dma_sync(imp_fd, DMA_BUF_SYNC_READ | DMA_BUF_SYNC_START),
				    "SYNC START READ on imported handle's dmabuf fd");
			fence();
			report("P12", verify_pattern_impl(m_import, nwords, 0x11,
							 0x00ff00ffU, 0x5a5aa5a5U),
			       "imported mapping observes cached-buffer contents");
			expect_zero("I05", dma_sync(imp_fd, DMA_BUF_SYNC_READ | DMA_BUF_SYNC_END),
				    "SYNC END READ on imported dmabuf fd");
			sys_munmap((void *)m_import, BASE_LEN);
			m_import = NULL;
		} else {
			skip("I04-I05", "imported mmap failed");
		}
		expect_zero("I06", ion_free(client2, fd_import),
			    "FREE imported handle on second client -> 0");
		fdop.handle = fd_import;
		fdop.fd = -1;
		r = sys_ioctl(client2, ION_IOC_MAP, (long)(usize)&fdop);
		expect_errno("I07", r, -EINVAL, "MAP stale imported handle after FREE -> EINVAL");
		fd_import = 0;
		expect_zero("I08", dma_sync(imp_fd, DMA_BUF_SYNC_RW | DMA_BUF_SYNC_START),
			    "exported dmabuf fd stays usable after imported handle is freed");
		expect_zero("I08b", dma_sync(imp_fd, DMA_BUF_SYNC_RW | DMA_BUF_SYNC_END),
			    "SYNC END RW on surviving imported dmabuf fd -> 0");
		expect_zero("I09", sys_close(imp_fd), "close imported dmabuf fd -> 0");
		imp_fd = -1;
	} else if (client2 >= 0 && fd_import > 0) {
		skip("P11-P12,I04-I09", "imported fd unavailable");
	}

	if (client2 >= 0) {
		struct ion_fd_data bad;

		bad.handle = 0;
		bad.fd = ionfd;
		r = sys_ioctl(client2, ION_IOC_IMPORT, (long)(usize)&bad);
		expect_errno("I20", r, -EINVAL, "IMPORT of a non-dma-buf fd (/dev/ion) -> EINVAL");
		bad.fd = 0x7fffffff;
		r = sys_ioctl(client2, ION_IOC_IMPORT, (long)(usize)&bad);
		expect_errno("I21", r, -EBADF, "IMPORT of invalid fd -> EBADF");
		r = sys_ioctl(client2, ION_IOC_IMPORT, 0);
		expect_errno("I22", r, -EFAULT, "IMPORT NULL argument -> EFAULT");
	} else {
		skip("I20-I22", "second client unavailable");
	}

	/* ---- client release drops its handles; exported fd keeps the dma-buf ---- */
	if (client2 >= 0) {
		S32 h_keep = 0;

		r = ion_alloc(client2, PAGE_SZ, 0, 1, 0, &h_keep);
		if (expect_zero("R01", r, "ALLOC private buffer on second client") && h_keep > 0) {
			memset(&fdop, 0, sizeof(fdop));
			r = ion_fd_op(client2, ION_IOC_MAP, h_keep, &fdop);
			if (expect_zero("R02", r, "MAP private handle -> exported fd") && fdop.fd >= 0) {
				fd_keep = fdop.fd;
				m_keep = dma_map(fd_keep, PAGE_SZ);
				report("R03", !is_err((long)m_keep), "mmap exported fd before closing client");
				if (is_err((long)m_keep)) {
					m_keep = NULL;
				} else {
					m_keep[0] = 0x3c91a5e7U;
					m_keep[PAGE_SZ / 4 - 1] = 0x7a5cc3e1U;
					fence();
				}
			}
		}
		expect_zero("R04", sys_close(client2),
			    "close second client with live handle (implicit release drops ION reference)");
		client2 = -1;
		if (fd_keep >= 0 && m_keep) {
			expect_zero("R05", dma_sync(fd_keep, DMA_BUF_SYNC_RW | DMA_BUF_SYNC_START),
				    "exported fd still valid after owning client closed");
			fence();
			report("R06", m_keep[0] == 0x3c91a5e7U &&
			       m_keep[PAGE_SZ / 4 - 1] == 0x7a5cc3e1U,
			       "memory contents survive client release while exported fd is open");
			expect_zero("R06b", dma_sync(fd_keep, DMA_BUF_SYNC_RW | DMA_BUF_SYNC_END),
				    "SYNC END RW on exported fd after client release");
			sys_munmap((void *)m_keep, PAGE_SZ);
			m_keep = NULL;
		} else {
			skip("R05-R06b", "exported fd/mapping prerequisite failed");
		}
		expect_zero("R07", sys_close(fd_keep), "close exported fd after client release");
		fd_keep = -1;
	} else {
		skip("R01-R07", "second client unavailable");
	}

	/* ---- handle free while exported fds survive; fd close order ---- */
	if (fd_cached >= 0) {
		if (h_cached > 0) {
			expect_zero("F10", ion_free(ionfd, h_cached),
				    "FREE original cached handle while exported fds remain open");
			expect_errno("F11", ion_free(ionfd, h_cached),
				     -EINVAL, "double FREE of cached handle -> EINVAL");
			fdop.handle = h_cached;
			fdop.fd = -1;
			r = sys_ioctl(ionfd, ION_IOC_MAP, (long)(usize)&fdop);
			expect_errno("F12", r, -EINVAL, "MAP after cached handle FREE -> EINVAL");
		}
		m_again = dma_map(fd_cached, BASE_LEN);
		if (report("F13", !is_err((long)m_again),
			   "new mmap of exported fd succeeds after original handle was freed")) {
			fence();
			report("F14", verify_pattern_impl(m_again, nwords, 0x11,
							 0x00ff00ffU, 0x5a5aa5a5U),
			       "data intact through exported fd after handle FREE");
			sys_munmap((void *)m_again, BASE_LEN);
			m_again = NULL;
		}
		expect_zero("F15", dma_sync(fd_cached, DMA_BUF_SYNC_READ | DMA_BUF_SYNC_START),
			    "exported fd remains usable after handle FREE");
		expect_zero("F15b", dma_sync(fd_cached, DMA_BUF_SYNC_READ | DMA_BUF_SYNC_END),
			    "SYNC END after handle FREE -> 0");
	} else {
		skip("F10-F15b", "cached fd prerequisite failed");
	}

	if (m_cached) {
		sys_munmap((void *)m_cached, BASE_LEN);
		m_cached = NULL;
	}
	if (m_shared) {
		sys_munmap((void *)m_shared, BASE_LEN);
		m_shared = NULL;
	}
	if (m_dup) {
		sys_munmap((void *)m_dup, BASE_LEN);
		m_dup = NULL;
	}
	if (fd_dup >= 0)
		expect_zero("L03", sys_close(fd_dup), "close dup fd; other references remain");
	fd_dup = -1;
	if (fd_shared >= 0)
		expect_zero("L04", sys_close(fd_shared), "close SHARE fd; MAP fd remains");
	fd_shared = -1;
	if (fd_cached >= 0) {
		expect_zero("L05", dma_sync(fd_cached, DMA_BUF_SYNC_READ | DMA_BUF_SYNC_START),
			    "remaining MAP fd still functional after other fds closed");
		expect_zero("L05b", dma_sync(fd_cached, DMA_BUF_SYNC_READ | DMA_BUF_SYNC_END),
			    "SYNC END on remaining MAP fd -> 0");
		expect_zero("L06", sys_close(fd_cached), "close last cached dmabuf fd -> 0");
		expect_errno("L07", sys_close(fd_cached), -EBADF,
			     "double close of cached dmabuf fd -> EBADF");
		expect_errno("L08", dma_sync(fd_cached, DMA_BUF_SYNC_READ | DMA_BUF_SYNC_START),
			     -EBADF, "SYNC on closed dmabuf fd -> EBADF");
		fd_cached = -1;
	}

	if (h_unc > 0)
		expect_zero("F20", ion_free(ionfd, h_unc), "FREE original uncached handle -> 0");
	if (h_unc > 0)
		expect_errno("F21", ion_free(ionfd, h_unc), -EINVAL,
			     "double FREE of uncached handle -> EINVAL");
	if (m_unc) {
		sys_munmap((void *)m_unc, PAGE_SZ);
		m_unc = NULL;
	}
	if (m_unc2) {
		sys_munmap((void *)m_unc2, PAGE_SZ);
		m_unc2 = NULL;
	}
	if (fd_unc_shared >= 0)
		expect_zero("F22", sys_close(fd_unc_shared), "close uncached SHARE fd -> 0");
	if (fd_uncached >= 0) {
		expect_zero("F23", dma_sync(fd_uncached, DMA_BUF_SYNC_READ | DMA_BUF_SYNC_START),
			    "uncached MAP fd usable after original handle and SHARE fd closed");
		expect_zero("F23b", dma_sync(fd_uncached, DMA_BUF_SYNC_READ | DMA_BUF_SYNC_END),
			    "uncached SYNC END after other references closed -> 0");
		expect_zero("F24", sys_close(fd_uncached), "close last uncached dmabuf fd -> 0");
		fd_uncached = -1;
	}

	if (m_round) {
		sys_munmap((void *)m_round, 2 * PAGE_SZ);
		m_round = NULL;
	}
	if (m_round2) {
		sys_munmap((void *)m_round2, 2 * PAGE_SZ);
		m_round2 = NULL;
	}
	if (h_round > 0)
		expect_zero("F30", ion_free(ionfd, h_round), "FREE rounded buffer handle -> 0");
	if (fd_round2 >= 0)
		expect_zero("F31", sys_close(fd_round2), "close rounded SHARE fd -> 0");
	if (fd_round >= 0)
		expect_zero("F32", sys_close(fd_round), "close rounded MAP fd -> 0");

	if (ionfd >= 0)
		expect_zero("F40", sys_close(ionfd), "close /dev/ion client fd -> 0");

	out_str("RESULT device: pass=");
	out_dec((long)g_pass);
	out_str(" fail=");
	out_dec((long)g_fail);
	out_str(" skip=");
	out_dec((long)g_skip);
	out_ch('\n');
	return g_fail ? 1 : 0;
}

static int ion_test_main(int argc, char **argv)
{
	if (argc > 1 && str_eq(argv[1], "--self-test")) {
		abi_self_test();
		return g_fail ? 1 : 0;
	}
	if (argc > 1 && str_eq(argv[1], "--abi-only")) {
		abi_self_test();
		return g_fail ? 1 : 0;
	}
	if (argc > 1 && (str_eq(argv[1], "--help") || str_eq(argv[1], "-h"))) {
		out_str("usage: ion_compat_test [--self-test|--abi-only|--help]\n");
		out_str("  no arguments: run device acceptance against /dev/ion (default)\n");
		return 0;
	}
	if (argc > 1) {
		out_str("ion_compat_test: unknown argument; use --help\n");
		return 2;
	}
	abi_self_test();
	return run_device_tests();
}

void ion_test_c_start(unsigned long *sp) __attribute__((noreturn, used));
void ion_test_c_start(unsigned long *sp)
{
	int argc = (int)sp[0];
	char **argv = (char **)&sp[1];
	int rc = ion_test_main(argc, argv);

	sys6(NR_exit_group, rc, 0, 0, 0, 0, 0);
	for (;;)
		;
}
