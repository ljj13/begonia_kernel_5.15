// SPDX-License-Identifier: GPL-2.0-only
/* Aggregate kernel return codes only. No Binder objects, fds or TEE data. */
#include <linux/begonia_android_io.h>
#include <linux/ktime.h>
#include <linux/seq_file.h>
#include <linux/spinlock.h>

static const char * const labels[] = {
	"binder_version", "binder_manager", "binder_rw",
	"ffs_bind", "ffs_enable", "ffs_disable",
	"ion_alloc", "ion_import", "ion_export", "ion_sync",
	"km_node", "km_open", "km_send"
};
struct io_result {
	u64 ok, failed, first_ns, last_ns;
	long last_error;
};
static DEFINE_SPINLOCK(io_lock);
static struct io_result results[BIO_STAGES];

void begonia_io_record(enum bio_stage stage, long rc)
{
	struct io_result *r;
	unsigned long flags;

	if ((unsigned int)stage >= BIO_STAGES)
		return;
	r = &results[stage];
	spin_lock_irqsave(&io_lock, flags);
	r->last_ns = ktime_get_boottime_ns();
	if (!r->ok && !r->failed)
		r->first_ns = r->last_ns;
	if (rc < 0) {
		r->failed++;
		r->last_error = rc;
	} else {
		r->ok++;
	}
	spin_unlock_irqrestore(&io_lock, flags);
}

void begonia_io_show(struct seq_file *m)
{
	unsigned long flags;
	int i;

	BUILD_BUG_ON(ARRAY_SIZE(labels) != BIO_STAGES);
	for (i = 0; i < BIO_STAGES; i++) {
		struct io_result r;

		spin_lock_irqsave(&io_lock, flags);
		r = results[i];
		spin_unlock_irqrestore(&io_lock, flags);
		seq_printf(m, "META\tio_%s\tok=%llu failed=%llu last_errno=%ld first_ns=%llu last_ns=%llu\n",
			   labels[i], r.ok, r.failed, r.last_error, r.first_ns, r.last_ns);
	}
}
