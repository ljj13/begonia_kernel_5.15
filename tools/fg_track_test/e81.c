// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <errno.h>
#include <string.h>
typedef uint32_t u32;
typedef uint64_t u64;
typedef int32_t s32;
typedef int64_t s64;
#define div_u64(a,b) ((a)/(b))
#define CONFIG_BEGONIA_E81_CALIBRATED 1
#include "begonia_fg_track.h"
int main(void)
{
	struct bfg_track g = {.max_ua=20000000,.gap_ms=3600000,.car=0xfffffffe};
	for (u32 p=0; p<=170001; ++p) {
		g.pah_per_tick=p;
		if (p<40000 || p>170000) {
			assert(bfg_track_limits(&g)==-ERANGE);
			continue;
		}
		for (int sign=-1; sign<=1; sign+=2) {
			struct bfg_track t=g;
			s64 bound=20000000LL*3600001*1000/(3600LL*p)+1;
			assert(bfg_track_sample(&t,t.car+sign*(bound+1),1,3600000,21000000)==-ERANGE);
			assert(!memcmp(&t,&g,sizeof(g)));
			assert(!bfg_track_sample(&t,t.car+sign*bound,1,3600000,21000000));
			assert(t.delta_pah==sign*bound*p);
		}
	}
	g.pah_per_tick=85001;
	for (int i=0;i<200000;++i)
		assert(!bfg_track_sample(&g,g.car+(i<100000?1:-1),i,i,4000000));
	assert(!g.delta_pah && g.car==0xfffffffe);
	puts("PASS 170002 scale inputs, 260002 signed limits and rejects, 200000 sub-nAh steps");
}
