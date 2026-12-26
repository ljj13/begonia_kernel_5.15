// SPDX-License-Identifier: GPL-2.0-only
#ifndef _LINUX_BEGONIA_TEEI_FRONTEND_H
#define _LINUX_BEGONIA_TEEI_FRONTEND_H

#include <linux/seq_file.h>

#ifdef CONFIG_BEGONIA_TEEI
void begonia_teei_frontend_show(struct seq_file *m);
#else
static inline void begonia_teei_frontend_show(struct seq_file *m)
{
	seq_puts(m, "META\tteei_frontend\tdisabled\n");
}
#endif
#endif
