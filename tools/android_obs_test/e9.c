// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <stdbool.h>
typedef unsigned long long u64;
#include <stdio.h>
#include <string.h>
#define ARRAY_SIZE(a) (sizeof(a)/sizeof(*(a)))
#include "begonia_e9.h"
typedef unsigned int u32;
#include "begonia_android_lineage.h"
static void lifetime(void)
{
 struct al_table t = {0};
 struct al_id z = {101, 8}, child = {102, 15}, reused = {102, 200};
 assert(al_exec(&t,z,1,"/system/bin/app_process64",10));
 assert(al_rename(&t,z,1,"zygote64",11));
 al_fork(&t,z,child);
 assert(al_rename(&t,child,101,"system_server",22));
 al_forget(&t,z.pid);
 assert(!al_server_exit(&t,reused,9,45));
 assert(al_server_exit(&t,child,11,50));
 assert(!al_server_exit(&t,child,11,51));
 assert(t.summary.server_exit.count==1 && t.summary.last_exit_code==11);
 assert(t.summary.rename_to_exit_ns==28);
 assert(al_exec(&t,z,1,"/system/bin/app_process32",60));
 assert(al_rename(&t,z,1,"zygote",62));
 al_fork(&t,z,reused);
 assert(al_rename(&t,reused,101,"system_server",220));
 assert(!al_exec(&t,reused,101,"/system/bin/unrelated",225));
 assert(!al_server_exit(&t,reused,0,230));
 puts("PASS server leader exit, parent death, PID reuse, duplicate exit and re-exec");
}
int main(void)
{
	char path[] = "/vendor/bin/hw/android.hardware.health@2.1-service";
	unsigned int i, j;
	struct e9_failure rows[ARRAY_SIZE(e9_names)][4] = {0};
	lifetime();
	for (i = 0; i < ARRAY_SIZE(e9_names); i++) {
		struct e9_launch l = {0};
		assert(e9_launch_update(&l, 0));
		l.pending = true;
		assert(!e9_launch_update(&l, 0));
		assert(!l.pending && l.after_failure == 1);
		assert(!e9_launch_update(&l, 50));
		assert(l.count == 3 && !l.first_ns && l.last_ns == 50 && l.after_failure == 1);
		l.count = l.after_failure = ~(u64)0;
		l.pending = true;
		assert(!e9_launch_update(&l, 60) && !l.pending);
		assert(l.count == ~(u64)0 && l.after_failure == ~(u64)0 && l.last_ns == 60);
		for (j = 0; j < 4; j++) {
			struct e9_failure *r = &rows[e9_index(e9_names[i].path)][j];
			int k;

			assert(!e9_fail_update(r, 0, true, 1) && !r->count);
			for (k = 1; k <= 4095; k++)
				assert(e9_fail_update(r, -k, k & 1, k) == (k == 1));
			assert(r->count == 4095 && r->past_commit == 2048);
			assert(r->first_rc == -1 && r->last_rc == -4095);
			assert(r->first_ns == 1 && r->last_ns == 4095);
			r->count = r->past_commit = ~(u64)0;
			assert(!e9_fail_update(r, -2, true, 4096));
			assert(r->count == ~(u64)0 && r->past_commit == ~(u64)0);
		}
	}
	puts("PASS 15 launch slots, equal timestamp order, pending clear, saturation");
	puts("PASS 60 exec failure slots x 4095 negative results, zero and saturation");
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
