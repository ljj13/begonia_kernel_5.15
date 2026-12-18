#ifndef _SHIM_LINUX_PROC_FS_H
#define _SHIM_LINUX_PROC_FS_H
typedef unsigned short umode_t;
struct seq_file;
struct proc_dir_entry {
	const char *name;
	int (*show)(struct seq_file *m, void *v);
};
struct proc_dir_entry *proc_create_single(const char *name, umode_t mode,
					  struct proc_dir_entry *parent,
					  int (*show)(struct seq_file *, void *));
#endif
