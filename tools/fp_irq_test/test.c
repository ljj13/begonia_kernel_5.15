// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <string.h>
#include "begonia-fp-irq.h"

struct fixture { char trace[8]; int fail, n; };
static int mark(struct fixture *f, char ch)
{
	f->trace[f->n++] = ch;
	return f->n == f->fail ? -EIO : 0;
}
static int init(void *p) { return mark(p, 'i'); }
static int request(void *p) { return mark(p, 'r'); }
static int attach(void *p) { return mark(p, 'a'); }
static void detach(void *p) { mark(p, 'd'); }
static void release(void *p) { mark(p, 'f'); }
static void disable(void *p) { mark(p, 'x'); }
static const struct bfp_ops ops = {init, request, attach, detach, release, disable};
int main(void)
{
	unsigned int g[] = {4,0}, i[] = {4,1,4,0}, cases = 0;
	const char *order[] = {"iradfx", "i", "irx", "irafx"};
	for (int j=0;j<4;j++) {
		struct fixture f = {.fail=j};
		assert(bfp_start(&ops,&f)==(j ? -EIO : 0));
		if (!j) bfp_stop(&ops,&f);
		assert(!strcmp(order[j],f.trace));
	}
	for (unsigned int a=0;a<6;a++)
		for (unsigned int b=0;b<6;b++)
			assert(bfp_tuple(g,a,i,b)==(a==2 && (b==2 || b==4)));
	for (unsigned int line=0;line<256;line++)
		for (unsigned int eint=0;eint<256;eint++)
			for (unsigned int type=0;type<16;type++) {
				g[0]=line; i[0]=eint; i[1]=type;
				assert(bfp_tuple(g,2,i,4)==(line==4 && eint==4 && type==1));
				cases++;
			}
	g[0]=4; i[0]=4; i[1]=1;
	for (unsigned int bit=0;bit<32;bit++) {
		g[1]=1U<<bit; assert(!bfp_tuple(g,2,i,4)); g[1]=0;
		i[2]=4^(1U<<bit); assert(!bfp_tuple(g,2,i,4)); i[2]=4;
		i[3]=1U<<bit; assert(!bfp_tuple(g,2,i,4)); i[3]=0;
	}
	printf("PASS %u line/type combinations, 36 widths, 96 flag mutations, 4 lifecycles\n", cases);
}
