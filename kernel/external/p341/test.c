// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdio.h>
#include "bkg_seq.h"
static int step, fault;
static unsigned int held;
static bool live;
static int get(unsigned int i)
{
	assert(i==held && !live);
	if (++step==fault) return -ENXIO;
	held++;
	return 0;
}
static int put(unsigned int i)
{
	assert(!live && held && i==held-1);
	held--;
	return ++step==fault ? -EIO : 0;
}
static int rails(void)
{
	assert(held==4 && !live);
	return ++step==fault ? -ERANGE : 0;
}
static int gate(bool on)
{
	assert(held==4 && on!=live);
	if (++step==fault) return -EBUSY;
	live=on;
	return 0;
}
int main(void)
{
	for(fault=0;fault<=11;fault++) {
		struct bkg_seq p={.get=get,.put=put,.rails=rails,.gate=gate};
		step=held=live=0;
		if(fault>0 && fault<=6) {
			assert(bkg_start(&p)<0 && !p.refs && !held && !live);
			assert(!bkg_start(&p));
		} else assert(!bkg_start(&p));
		assert(bkg_start(&p)==-EBUSY);
		if(fault>=8) {
			assert(bkg_stop(&p)==-EIO && p.fault && !live && held==p.refs);
			assert(bkg_stop(&p)==-EIO && bkg_start(&p)==-EIO && step==fault);
			continue;
		}
		if(fault==7) assert(bkg_stop(&p)==-EBUSY && live && held==4);
		assert(!bkg_stop(&p) && !p.refs && !held && !live);
	}
	puts("PASS Kbase: 4 get, rail check, clock on/off, 4 put faults + clean cycle");
}
