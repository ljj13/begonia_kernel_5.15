#ifndef _WRT_SHIM_PROC_FS_H
#define _WRT_SHIM_PROC_FS_H
#include <linux/seq_file.h>
#include <linux/types.h>
struct proc_dir_entry { int unused; };
extern struct proc_dir_entry wrt_proc_entry;
extern int (*wrt_proc_callback)(struct seq_file *, void *);
extern int wrt_proc_creates;
#define proc_create_single(name, mode, parent, show) \
	(wrt_proc_callback = (show), wrt_proc_creates++, (mode) == 0444 ? &wrt_proc_entry : NULL)
#endif
