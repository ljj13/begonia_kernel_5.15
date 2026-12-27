// SPDX-License-Identifier: GPL-2.0-only
/*
 * begonia_ion_compat.c - legacy Android ION ioctl front-end for DMA-BUF heaps
 *
 * This is a small ABI compatibility layer, not a port of the legacy ION
 * subsystem.  It exposes a misc device named "ion" and translates the public
 * ION_IOC_* operations into the upstream DMA-BUF heap API.
 *
 * Only the legacy system heap (heap id 0) is represented.  Cached requests
 * (ION_FLAG_CACHED) use the upstream "system" heap; requests without that
 * flag use the upstream "system-uncached" heap.  MTK multimedia, secure,
 * camera, carveout and MVA functionality is deliberately not advertised or
 * emulated.
 */
#include <linux/begonia_android_io.h>
#include <linux/compat.h>
#include <linux/build_bug.h>
#include <linux/dma-buf.h>
#include <linux/dma-heap.h>
#include <linux/err.h>
#include <linux/file.h>
#include <linux/fs.h>
#include <linux/idr.h>
#include <linux/ioctl.h>
#include <linux/kernel.h>
#include <linux/miscdevice.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/rbtree.h>
#include <linux/slab.h>
#include <linux/string.h>
#include <linux/types.h>
#include <linux/uaccess.h>

/*
 * Frozen userspace ABI, copied by value from the vendor 4.14 UAPI.  Keep
 * these layouts independent of the kernel's size_t and pointer types.
 */
#define BEGONIA_ION_IOC_MAGIC		'I'
#define BEGONIA_ION_SYSTEM_HEAP_ID	0U
#define BEGONIA_ION_SYSTEM_HEAP_MASK	1U
#define BEGONIA_ION_FLAG_CACHED		1U
#define BEGONIA_ION_FLAG_CACHED_NEEDS_SYNC	2U
#define BEGONIA_ION_FLAG_MASK		(BEGONIA_ION_FLAG_CACHED | \
					 BEGONIA_ION_FLAG_CACHED_NEEDS_SYNC)
#define BEGONIA_ION_HEAP_NAME		"ion_system_heap"

/* AOSP ION uses the same command number but a fixed, fd-only payload. */
struct begonia_ion_fd_allocation {
	__u64 len;
	__u32 heap_id_mask;
	__u32 flags;
	__u32 fd;
	__u32 unused;
};

#define BEGONIA_ION_IOC_ALLOC_FD \
	_IOWR(BEGONIA_ION_IOC_MAGIC, 0, struct begonia_ion_fd_allocation)
static_assert(sizeof(struct begonia_ion_fd_allocation) == 24);
static_assert(BEGONIA_ION_IOC_ALLOC_FD == 0xc0184900UL);

struct begonia_ion_allocation_data {
	__u64 len;
	__u64 align;
	__u32 heap_id_mask;
	__u32 flags;
	__s32 handle;
	__u32 pad;
};

struct begonia_ion_compat_allocation_data {
	__u32 len;
	__u32 align;
	__u32 heap_id_mask;
	__u32 flags;
	__s32 handle;
};

struct begonia_ion_fd_data {
	__s32 handle;
	__s32 fd;
};

struct begonia_ion_handle_data {
	__s32 handle;
};

struct begonia_ion_custom_data {
	__u32 cmd;
	unsigned long arg;
};

struct begonia_ion_compat_custom_data {
	__u32 cmd;
	__u32 arg;
};

struct begonia_ion_heap_data {
	char name[32];
	__u32 type;
	__u32 heap_id;
	__u32 reserved0;
	__u32 reserved1;
	__u32 reserved2;
};

struct begonia_ion_heap_query {
	__u32 cnt;
	__u32 reserved0;
	__u64 heaps;
	__u32 reserved1;
	__u32 reserved2;
};

/* These sizes are part of the arm64 ABI selected by the ioctl numbers. */
static_assert(sizeof(struct begonia_ion_allocation_data) == 32);
static_assert(sizeof(struct begonia_ion_compat_allocation_data) == 20);
static_assert(sizeof(struct begonia_ion_fd_data) == 8);
static_assert(sizeof(struct begonia_ion_handle_data) == 4);
static_assert(sizeof(struct begonia_ion_custom_data) == 16);
static_assert(sizeof(struct begonia_ion_compat_custom_data) == 8);
static_assert(sizeof(struct begonia_ion_heap_data) == 52);
static_assert(sizeof(struct begonia_ion_heap_query) == 24);

#define BEGONIA_ION_IOC_ALLOC \
	_IOWR(BEGONIA_ION_IOC_MAGIC, 0, struct begonia_ion_allocation_data)
#define BEGONIA_ION_IOC_COMPAT_ALLOC \
	_IOWR(BEGONIA_ION_IOC_MAGIC, 0, \
	      struct begonia_ion_compat_allocation_data)
#define BEGONIA_ION_IOC_FREE \
	_IOWR(BEGONIA_ION_IOC_MAGIC, 1, struct begonia_ion_handle_data)
#define BEGONIA_ION_IOC_MAP \
	_IOWR(BEGONIA_ION_IOC_MAGIC, 2, struct begonia_ion_fd_data)
#define BEGONIA_ION_IOC_SHARE \
	_IOWR(BEGONIA_ION_IOC_MAGIC, 4, struct begonia_ion_fd_data)
#define BEGONIA_ION_IOC_IMPORT \
	_IOWR(BEGONIA_ION_IOC_MAGIC, 5, struct begonia_ion_fd_data)
#define BEGONIA_ION_IOC_CUSTOM \
	_IOWR(BEGONIA_ION_IOC_MAGIC, 6, struct begonia_ion_custom_data)
#define BEGONIA_ION_IOC_COMPAT_CUSTOM \
	_IOWR(BEGONIA_ION_IOC_MAGIC, 6, \
	      struct begonia_ion_compat_custom_data)
#define BEGONIA_ION_IOC_SYNC \
	_IOWR(BEGONIA_ION_IOC_MAGIC, 7, struct begonia_ion_fd_data)
#define BEGONIA_ION_IOC_HEAP_QUERY \
	_IOWR(BEGONIA_ION_IOC_MAGIC, 8, struct begonia_ion_heap_query)

/* Linux asm-generic ioctl encoding used by arm64 and arm compat tasks. */
static_assert(BEGONIA_ION_IOC_ALLOC == 0xc0204900UL);
static_assert(BEGONIA_ION_IOC_COMPAT_ALLOC == 0xc0144900UL);
static_assert(BEGONIA_ION_IOC_FREE == 0xc0044901UL);
static_assert(BEGONIA_ION_IOC_MAP == 0xc0084902UL);
static_assert(BEGONIA_ION_IOC_SHARE == 0xc0084904UL);
static_assert(BEGONIA_ION_IOC_IMPORT == 0xc0084905UL);
static_assert(BEGONIA_ION_IOC_CUSTOM == 0xc0104906UL);
static_assert(BEGONIA_ION_IOC_COMPAT_CUSTOM == 0xc0084906UL);
static_assert(BEGONIA_ION_IOC_SYNC == 0xc0084907UL);
static_assert(BEGONIA_ION_IOC_HEAP_QUERY == 0xc0184908UL);

/* One dma_buf reference per distinct buffer per client, not per import. */
struct begonia_ion_handle {
	struct rb_node node;
	struct dma_buf *buf;
	int id;
	unsigned int refs;
	unsigned int pending;
	bool local_system;
};

struct begonia_ion_client {
	struct rb_root buffers;
	struct mutex lock;
	struct idr handles;
};

static int begonia_ion_open(struct inode *inode, struct file *filp)
{
	struct begonia_ion_client *client;

	client = kzalloc(sizeof(*client), GFP_KERNEL);
	if (!client)
		return -ENOMEM;

	mutex_init(&client->lock);
	idr_init(&client->handles);
	client->buffers = RB_ROOT;
	filp->private_data = client;
	return 0;
}

static int begonia_ion_put_handle(int id, void *ptr, void *data)
{
	struct begonia_ion_handle *h = ptr;

	dma_buf_put(h->buf);
	kfree(h);
	return 0;
}

static int begonia_ion_release(struct inode *inode, struct file *filp)
{
	struct begonia_ion_client *client = filp->private_data;

	/*
	 * A client owns one dma_buf reference per live handle.  File release
	 * cannot race with ioctls on this file, so no lock is needed here.
	 */
	idr_for_each(&client->handles, begonia_ion_put_handle, NULL);
	idr_destroy(&client->handles);
	mutex_destroy(&client->lock);
	kfree(client);
	filp->private_data = NULL;
	return 0;
}

/* Return one owned reference for either a legacy handle or a new fd. */
static struct dma_buf *begonia_ion_alloc_buffer(u64 len, u64 align,
					       u32 heap_id_mask, u32 flags)
{
	const char *heap_name;
	struct dma_heap *heap;
	struct dma_buf *dmabuf;

	if (!(heap_id_mask & BEGONIA_ION_SYSTEM_HEAP_MASK))
		return ERR_PTR(-EINVAL);

	if (flags & ~BEGONIA_ION_FLAG_MASK)
		return ERR_PTR(-EINVAL);

	/*
	 * The DMA-BUF heap API has page granularity and no alignment request.
	 * It cannot honestly promise a stronger alignment than one page.
	 */
	if (align && (align > PAGE_SIZE || (align & (align - 1))))
		return ERR_PTR(-EINVAL);

	/*
	 * Reject zero length and lengths whose page rounding would overflow
	 * before passing the value through size_t into dma_heap_buffer_alloc().
	 */
	if (!len || len > (u64)(~(size_t)0) - (PAGE_SIZE - 1))
		return ERR_PTR(-EINVAL);

	heap_name = (flags & BEGONIA_ION_FLAG_CACHED) ?
		    "system" : "system-uncached";
	heap = dma_heap_find(heap_name);
	if (!heap)
		return ERR_PTR(-ENODEV);

	dmabuf = dma_heap_buffer_alloc(heap, (size_t)len,
				       O_RDWR | O_CLOEXEC, 0);
	dma_heap_put(heap);
	return dmabuf;
}

/* Consume one reference. Never publish a descriptor until copyout succeeds. */
static int begonia_ion_publish_fd(struct dma_buf *dmabuf, u32 __user *out)
{
	int fd;

	fd = get_unused_fd_flags(O_CLOEXEC);
	if (fd < 0) {
		dma_buf_put(dmabuf);
		return fd;
	}
	if (put_user((u32)fd, out)) {
		put_unused_fd(fd);
		dma_buf_put(dmabuf);
		return -EFAULT;
	}
	fd_install(fd, dmabuf->file);
	return 0;
}

static long begonia_ion_ioctl_alloc_fd(void __user *arg)
{
	struct begonia_ion_fd_allocation __user *req = arg;
	struct begonia_ion_fd_allocation data;
	struct dma_buf *dmabuf;

	if (copy_from_user(&data, req, sizeof(data)))
		return -EFAULT;
	if (data.unused || (data.flags & ~BEGONIA_ION_FLAG_CACHED))
		return -EINVAL;

	dmabuf = begonia_ion_alloc_buffer(data.len, 0, data.heap_id_mask,
					 data.flags);
	if (IS_ERR(dmabuf))
		return PTR_ERR(dmabuf);
	return begonia_ion_publish_fd(dmabuf, &req->fd);
}

/* client->lock serializes both indexes and all reference transitions. */
static struct begonia_ion_handle *
begonia_ion_reserve(struct begonia_ion_client *client, struct dma_buf *buf)
{
	struct rb_node **link = &client->buffers.rb_node, *parent = NULL;
	struct begonia_ion_handle *h;
	int id;

	while (*link) {
		parent = *link;
		h = rb_entry(parent, struct begonia_ion_handle, node);
		if (buf == h->buf) {
			if (h->refs == UINT_MAX)
				return ERR_PTR(-EOVERFLOW);
			h->refs++;
			h->pending++;
			return h;
		}
		link = (unsigned long)buf < (unsigned long)h->buf ?
			&parent->rb_left : &parent->rb_right;
	}

	h = kzalloc(sizeof(*h), GFP_KERNEL);
	if (!h)
		return ERR_PTR(-ENOMEM);
	id = idr_alloc(&client->handles, h, 1, 0, GFP_KERNEL);
	if (id < 0) {
		kfree(h);
		return ERR_PTR(id);
	}
	get_dma_buf(buf);
	h->buf = buf;
	h->id = id;
	h->pending = 1;
	h->refs = 1;
	rb_link_node(&h->node, parent, link);
	rb_insert_color(&h->node, &client->buffers);
	return h;
}

static struct dma_buf *begonia_ion_drop_locked(struct begonia_ion_client *client,
					       struct begonia_ion_handle *h)
{
	struct dma_buf *buf = h->buf;

	if (--h->refs)
		return NULL;
	idr_remove(&client->handles, h->id);
	rb_erase(&h->node, &client->buffers);
	kfree(h);
	return buf;
}

/*
 * Consume the caller's reference. Pin the ID across faultable usercopy,
 * without allowing FREE to consume an uncommitted reference. This also
 * prevents rollback from discarding an unrelated recycled ID.
 */
static int begonia_ion_publish_handle(struct file *filp, struct dma_buf *buf,
				      __s32 __user *out, bool local_system)
{
	struct begonia_ion_client *client = filp->private_data;
	struct begonia_ion_handle *h;
	struct dma_buf *last = NULL;
	int ret;

	mutex_lock(&client->lock);
	h = begonia_ion_reserve(client, buf);
	mutex_unlock(&client->lock);
	dma_buf_put(buf);
	if (IS_ERR(h))
		return PTR_ERR(h);

	ret = put_user(h->id, out);
	mutex_lock(&client->lock);
	h->pending--;
	if (!ret && local_system)
		h->local_system = true;
	if (ret)
		last = begonia_ion_drop_locked(client, h);
	mutex_unlock(&client->lock);
	if (last)
		dma_buf_put(last);
	return ret;
}

static long begonia_ion_ioctl_alloc(struct file *filp, void __user *arg,
				    bool compat)
{
	struct begonia_ion_allocation_data data;
	struct begonia_ion_compat_allocation_data compat_data;
	u64 len, align;
	u32 mask, flags;
	struct dma_buf *buf;
	__s32 __user *out;

	if (compat) {
		if (copy_from_user(&compat_data, arg, sizeof(compat_data)))
			return -EFAULT;
		out = &((struct begonia_ion_compat_allocation_data __user *)arg)->handle;
		len = compat_data.len;
		align = compat_data.align;
		mask = compat_data.heap_id_mask;
		flags = compat_data.flags;
	} else {
		if (copy_from_user(&data, arg, sizeof(data)))
			return -EFAULT;
		out = &((struct begonia_ion_allocation_data __user *)arg)->handle;
		len = data.len;
		align = data.align;
		mask = data.heap_id_mask;
		flags = data.flags;
	}

	buf = begonia_ion_alloc_buffer(len, align, mask, flags);
	if (IS_ERR(buf))
		return PTR_ERR(buf);
	return begonia_ion_publish_handle(filp, buf, out, true);
}

static long begonia_ion_ioctl_free(struct file *filp, void __user *arg)
{
	struct begonia_ion_client *client = filp->private_data;
	struct begonia_ion_handle_data data;
	struct begonia_ion_handle *h;
	struct dma_buf *last;

	if (copy_from_user(&data, arg, sizeof(data)))
		return -EFAULT;

	mutex_lock(&client->lock);
	h = idr_find(&client->handles, data.handle);
	if (!h || h->refs == h->pending) {
		mutex_unlock(&client->lock);
		return -EINVAL;
	}
	last = begonia_ion_drop_locked(client, h);
	mutex_unlock(&client->lock);
	if (last)
		dma_buf_put(last);
	return 0;
}

/* MAP and SHARE both export a new reference to the handle's buffer. */
static long begonia_ion_ioctl_export(struct file *filp, void __user *arg)
{
	struct begonia_ion_client *client = filp->private_data;
	struct begonia_ion_fd_data data;
	struct dma_buf *dmabuf;
	struct begonia_ion_handle *h;
	struct begonia_ion_fd_data __user *req = arg;

	if (copy_from_user(&data, arg, sizeof(data)))
		return -EFAULT;

	mutex_lock(&client->lock);
	h = idr_find(&client->handles, data.handle);
	dmabuf = h && h->refs > h->pending ? h->buf : NULL;
	if (dmabuf)
		get_dma_buf(dmabuf);
	mutex_unlock(&client->lock);
	if (!dmabuf)
		return -EINVAL;

	return begonia_ion_publish_fd(dmabuf, (u32 __user *)&req->fd);
}

static long begonia_ion_ioctl_import(struct file *filp, void __user *arg)
{
	struct begonia_ion_fd_data __user *req = arg;
	struct begonia_ion_fd_data data;
	struct dma_buf *dmabuf;

	if (copy_from_user(&data, arg, sizeof(data)))
		return -EFAULT;

	dmabuf = dma_buf_get(data.fd);
	if (IS_ERR(dmabuf))
		return PTR_ERR(dmabuf);

	return begonia_ion_publish_handle(filp, dmabuf, &req->handle, false);
}

static long begonia_ion_ioctl_sync(void __user *arg)
{
	struct begonia_ion_fd_data data;
	struct dma_buf *dmabuf;
	int ret;

	if (copy_from_user(&data, arg, sizeof(data)))
		return -EFAULT;

	dmabuf = dma_buf_get(data.fd);
	if (IS_ERR(dmabuf))
		return PTR_ERR(dmabuf);

	/*
	 * Legacy ION_IOC_SYNC made CPU writes visible to the device.  In the
	 * DMA-BUF API that is the end of a CPU access interval.  The exporter
	 * handles cache maintenance; uncached heaps have nothing to flush.
	 */
	ret = dma_buf_end_cpu_access(dmabuf, DMA_BIDIRECTIONAL);
	dma_buf_put(dmabuf);
	return ret;
}

/* One legacy heap ID covers both cache modes; never invent a missing heap. */
static bool begonia_ion_system_present(void)
{
	struct dma_heap *heap = dma_heap_find("system");

	if (!heap)
		heap = dma_heap_find("system-uncached");
	if (!heap)
		return false;
	dma_heap_put(heap);
	return true;
}

static long begonia_ion_ioctl_heap_query(void __user *arg)
{
	struct begonia_ion_heap_query query;
	struct begonia_ion_heap_data hdata;
	struct begonia_ion_heap_data __user *heaps;

	if (copy_from_user(&query, arg, sizeof(query)))
		return -EFAULT;
	if (query.reserved0 || query.reserved1 || query.reserved2)
		return -EINVAL;

	heaps = (struct begonia_ion_heap_data __user *)
		u64_to_user_ptr(query.heaps);

	if (heaps && !query.cnt)
		return -EINVAL;
	query.cnt = begonia_ion_system_present() ? 1 : 0;
	if (!heaps || !query.cnt)
		goto copy_count;

	memset(&hdata, 0, sizeof(hdata));
	strscpy(hdata.name, BEGONIA_ION_HEAP_NAME, sizeof(hdata.name));
	hdata.type = BEGONIA_ION_SYSTEM_HEAP_ID;
	hdata.heap_id = BEGONIA_ION_SYSTEM_HEAP_ID;
	if (copy_to_user(heaps, &hdata, sizeof(hdata)))
		return -EFAULT;

copy_count:
	if (copy_to_user(arg, &query, sizeof(query)))
		return -EFAULT;
	return 0;
}

#ifdef CONFIG_BEGONIA_ION_MTK_CLEAN
/* Suzaku ion_drv.h and compat_ion.c: AAPCS32 and arm64 both align the
 * nested union to 8 (u64 iova). Copy only the consumed cache-sync member.
 * No address supplied by the caller is used for cache maintenance.
 */
struct begonia_mtk_clean64 {
	u32 sys_cmd, pad;
	s32 handle;
	u32 union_pad;
	u64 va;
	u32 size, sync_type;
	u64 iova;
};

struct begonia_mtk_clean32 {
	u32 sys_cmd, pad;
	s32 handle;
	u32 va, size, sync_type;
	u64 iova;
};

static_assert(sizeof(struct begonia_mtk_clean64) == 40);
static_assert(sizeof(struct begonia_mtk_clean32) == 32);

static long begonia_ion_clean(struct begonia_ion_client *client, int id,
			      u64 va, u32 size, u32 type, u64 iova)
{
	struct begonia_ion_handle *h;
	struct dma_buf *buf = NULL;
	int ret = -EINVAL;

	/* CLEAN_BY_RANGE with either VA or size zero means whole buffer.
	 * Never widen a partial range or accept physical/cache-all operations.
	 */
	if (type || iova || (va && size))
		return -EOPNOTSUPP;
	if (id <= 0)
		return -EINVAL;
	mutex_lock(&client->lock);
	h = idr_find(&client->handles, id);
	if (h && h->refs > h->pending) {
		if (h->local_system) {
			buf = h->buf;
			get_dma_buf(buf);
		} else {
			ret = -EOPNOTSUPP;
		}
	}
	mutex_unlock(&client->lock);
	if (!buf)
		return ret;

	/* Same exporter handoff as ION_IOC_SYNC, CPU writes only. */
	ret = dma_buf_end_cpu_access(buf, DMA_TO_DEVICE);
	dma_buf_put(buf);
	return ret;
}

static long begonia_ion_custom(struct file *filp, void __user *arg, bool compat)
{
#ifdef CONFIG_COMPAT
	if (compat) {
		struct begonia_ion_compat_custom_data outer;
		struct begonia_mtk_clean32 req;

		if (copy_from_user(&outer, arg, sizeof(outer)))
			return -EFAULT;
		if (outer.cmd)
			return -ENOTTY;
		if (copy_from_user(&req, compat_ptr(outer.arg), sizeof(req)))
			return -EFAULT;
		if (req.sys_cmd)
			return -ENOTTY;
		return begonia_ion_clean(filp->private_data, req.handle, req.va,
					 req.size, req.sync_type, req.iova);
	}
#endif
	{
		struct begonia_ion_custom_data outer;
		struct begonia_mtk_clean64 req;

		if (copy_from_user(&outer, arg, sizeof(outer)))
			return -EFAULT;
		if (outer.cmd)
			return -ENOTTY;
		if (copy_from_user(&req, (void __user *)outer.arg, sizeof(req)))
			return -EFAULT;
		if (req.sys_cmd)
			return -ENOTTY;
		return begonia_ion_clean(filp->private_data, req.handle, req.va,
					 req.size, req.sync_type, req.iova);
	}
}
#endif

static long begonia_ion_ioctl_native(struct file *filp, unsigned int cmd,
				     unsigned long arg)
{
	void __user *uarg = (void __user *)arg;

	switch (cmd) {
	case BEGONIA_ION_IOC_ALLOC_FD:
		return begonia_io_result(BIO_ION_ALLOC, begonia_ion_ioctl_alloc_fd(uarg));
	case BEGONIA_ION_IOC_ALLOC:
		return begonia_io_result(BIO_ION_ALLOC, begonia_ion_ioctl_alloc(filp, uarg, false));
	case BEGONIA_ION_IOC_FREE:
		return begonia_ion_ioctl_free(filp, uarg);
	case BEGONIA_ION_IOC_MAP:
	case BEGONIA_ION_IOC_SHARE:
		return begonia_io_result(BIO_ION_EXPORT, begonia_ion_ioctl_export(filp, uarg));
	case BEGONIA_ION_IOC_IMPORT:
		return begonia_io_result(BIO_ION_IMPORT, begonia_ion_ioctl_import(filp, uarg));
	case BEGONIA_ION_IOC_SYNC:
		return begonia_io_result(BIO_ION_SYNC, begonia_ion_ioctl_sync(uarg));
	case BEGONIA_ION_IOC_HEAP_QUERY:
		return begonia_ion_ioctl_heap_query(uarg);
#ifdef CONFIG_BEGONIA_ION_MTK_CLEAN
	case BEGONIA_ION_IOC_CUSTOM:
		return begonia_io_result(BIO_ION_SYNC,
					 begonia_ion_custom(filp, uarg, false));
#endif
	default:
		return -ENOTTY;
	}
}

#ifdef CONFIG_COMPAT
static long begonia_ion_ioctl_compat(struct file *filp, unsigned int cmd,
				     unsigned long arg)
{
	void __user *uarg = (void __user *)arg;

	switch (cmd) {
	case BEGONIA_ION_IOC_ALLOC_FD:
		return begonia_io_result(BIO_ION_ALLOC, begonia_ion_ioctl_alloc_fd(uarg));
	case BEGONIA_ION_IOC_COMPAT_ALLOC:
		return begonia_io_result(BIO_ION_ALLOC, begonia_ion_ioctl_alloc(filp, uarg, true));
	case BEGONIA_ION_IOC_FREE:
		return begonia_ion_ioctl_free(filp, uarg);
	case BEGONIA_ION_IOC_MAP:
	case BEGONIA_ION_IOC_SHARE:
		return begonia_io_result(BIO_ION_EXPORT, begonia_ion_ioctl_export(filp, uarg));
	case BEGONIA_ION_IOC_IMPORT:
		return begonia_io_result(BIO_ION_IMPORT, begonia_ion_ioctl_import(filp, uarg));
	case BEGONIA_ION_IOC_SYNC:
		return begonia_io_result(BIO_ION_SYNC, begonia_ion_ioctl_sync(uarg));
	case BEGONIA_ION_IOC_HEAP_QUERY:
		return begonia_ion_ioctl_heap_query(uarg);
#ifdef CONFIG_BEGONIA_ION_MTK_CLEAN
	case BEGONIA_ION_IOC_COMPAT_CUSTOM:
		return begonia_io_result(BIO_ION_SYNC,
					 begonia_ion_custom(filp, uarg, true));
#endif
	default:
		return -ENOTTY;
	}
}
#endif

static const struct file_operations begonia_ion_fops = {
	.owner		= THIS_MODULE,
	.open		= begonia_ion_open,
	.release	= begonia_ion_release,
	.unlocked_ioctl	= begonia_ion_ioctl_native,
#ifdef CONFIG_COMPAT
	.compat_ioctl	= begonia_ion_ioctl_compat,
#endif
};

static struct miscdevice begonia_ion_miscdev = {
	.minor	= MISC_DYNAMIC_MINOR,
	.name	= "ion",
	.fops	= &begonia_ion_fops,
};

static int __init begonia_ion_compat_init(void)
{
	int ret;

	ret = misc_register(&begonia_ion_miscdev);
	if (ret) {
		pr_err("begonia_ion_compat: misc_register(/dev/ion) failed: %d\n",
		       ret);
		return ret;
	}

	pr_info("begonia_ion_compat: legacy and fd ION ioctl front-end, heap id 0 only\n");
	return 0;
}

static void __exit begonia_ion_compat_exit(void)
{
	misc_deregister(&begonia_ion_miscdev);
}

module_init(begonia_ion_compat_init);
module_exit(begonia_ion_compat_exit);

MODULE_DESCRIPTION("Legacy Android ION ioctl compatibility front-end over DMA-BUF heaps");
MODULE_LICENSE("GPL");
MODULE_AUTHOR("begonia GKI bring-up");
