#ifndef _SHIM_LINUX_OF_FDT_H
#define _SHIM_LINUX_OF_FDT_H
#include <stdbool.h>
extern void *initial_boot_params;
bool early_init_dt_verify(void *params);
#endif