/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef _LINUX_BEGONIA_E9_FAILURE_H
#define _LINUX_BEGONIA_E9_FAILURE_H
enum e9_phase { E9_CREDS, E9_OPEN, E9_SECURITY, E9_IMAGE, E9_PHASES };
#ifdef CONFIG_BEGONIA_E9_OBS
void e9_exec_failure(const char *path, enum e9_phase phase, int rc, bool fatal);
#else
static inline void e9_exec_failure(const char *path, enum e9_phase phase,
				  int rc, bool fatal) { }
#endif
#endif
