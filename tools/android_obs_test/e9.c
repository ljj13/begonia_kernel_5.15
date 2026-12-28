// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <stdio.h>
#include <string.h>
#define ARRAY_SIZE(a) (sizeof(a)/sizeof(*(a)))
#include "begonia_e9.h"
int main(void)
{
	char path[] = "/vendor/bin/hw/android.hardware.health@2.1-service";
	unsigned int i, j;
	assert(!strcmp(e9_label(path), "health21"));
	for (i=0;i<sizeof(path)-1;i++)
		for (j=1;j<=255;j++) {
			const char *s;
			path[i]^=j;
			s=e9_label(path);
			assert(!s || (!strcmp(s,"health20") && !strcmp(path,"/vendor/bin/hw/android.hardware.health@2.0-service")));
			path[i]^=j;
		}
	assert(!e9_label(NULL) && !e9_label("/init.test") && !e9_label("/system/bin/init/"));
	assert(!strcmp(e9_reason(NULL),"unspecified"));
	assert(!strcmp(e9_reason("recovery"),"recovery"));
	assert(!strcmp(e9_reason("recovery,private"),"other"));
	printf("PASS %zu path mutations and reboot reason redaction\n", (sizeof(path)-1)*255);
}
