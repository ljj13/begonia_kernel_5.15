/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef _BEGONIA_ANDROID_IO_H
#define _BEGONIA_ANDROID_IO_H

enum bio_stage {
	BIO_BINDER_VERSION, BIO_BINDER_MANAGER, BIO_BINDER_RW,
	BIO_FFS_BIND, BIO_FFS_ENABLE, BIO_FFS_DISABLE,
	BIO_ION_ALLOC, BIO_ION_IMPORT, BIO_ION_EXPORT, BIO_ION_SYNC,
	BIO_KM_NODE, BIO_KM_OPEN, BIO_KM_SEND, BIO_STAGES
};

#ifdef CONFIG_BEGONIA_ANDROID_IO
struct seq_file;
void begonia_io_show(struct seq_file *m);
void begonia_io_record(enum bio_stage stage, long rc);
#define begonia_io_result(stage, expr) ({ \
	typeof(expr) __bio_ret = (expr); \
	begonia_io_record(stage, __bio_ret); \
	__bio_ret; \
})
#else
#define begonia_io_result(stage, expr) (expr)
#endif
#endif
