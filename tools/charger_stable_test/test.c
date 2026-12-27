// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <errno.h>
#include <stdio.h>
typedef unsigned char u8;
#include "begonia_charge_sample.h"
struct seq { int n; unsigned int reg[6]; int val[6]; };
static int rd(void *p, unsigned int reg)
{
	struct seq *s = p;
	assert(s->n < 6 && s->reg[s->n] == reg);
	return s->val[s->n++];
}
int main(void)
{
	struct seq a = {0,{0x300,0x3e7,0x34a,0x34a,0x3e7,0x300},{0x52,16,0x60,0x60,16,0x52}};
	struct seq b = {0,{0x2e,0x3f,0x3a,0x3a,0x3f,0x2e},{0x10,0x21,3,3,0x21,0x10}};
	struct seq off = {0,{0x300,0x3e7,0x3e7,0x300},{0x52,0,0,0x52}};
	int on = -1, val = -1, i, j;
	for (i = 0; i < 6; i++) {
		struct seq x = a, y = b;
		x.val[i] = y.val[i] = -ETIMEDOUT;
		assert(bc_primary(&x,rd,0x34a,0x52,&on,&val)==-ETIMEDOUT);
		assert(bc_secondary(&y,rd,0x10,0x21)==-ETIMEDOUT);
		assert(x.n==i+1 && y.n==i+1 && on==-1 && val==-1);
	}
	for (i = 0; i < 256; i++)
	for (j = 0; j < 256; j++) {
		struct seq x = a, y = b;
		int z;
		x.val[2]=y.val[2]=i; x.val[3]=y.val[3]=j;
		on=val=-1;
		z=bc_primary(&x,rd,0x34a,0x52,&on,&val);
		assert(i==j ? !z && on==1 && val==i : z==-EAGAIN && on==-1 && val==-1);
		assert(bc_secondary(&y,rd,0x10,0x21)==((i==255||j==255)?-ENODATA:i==j?i:-EAGAIN));
	}
	assert(!bc_primary(&off,rd,0x327,0x52,&on,&val) && !on && !val && off.n==4);
	a.val[4]=0;
	assert(bc_primary(&a,rd,0x34a,0x52,&on,&val)==-EAGAIN);
	a.n=0; a.val[4]=16; a.val[5]++;
	assert(bc_primary(&a,rd,0x34a,0x52,&on,&val)==-ENODEV);
	b.val[4]++;
	assert(bc_secondary(&b,rd,0x10,0x21)==-ENODEV);
	assert(bc_primary(&a,rd,0x301,0x52,&on,&val)==-EINVAL);
	puts("PASS 2 x 65536 status pairs, 12 timeouts, unplug, detach, changed IDs, invalid register");
}
