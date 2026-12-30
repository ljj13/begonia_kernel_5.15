// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <stdio.h>
#include <errno.h>
#include "begonia-btif.h"
struct fake { unsigned int regs[32], tx, writes, fault, at, byte; };
static int pauses;
static unsigned int get(void *ctx, unsigned int reg)
{
	struct fake *p = ctx;
	assert(reg && reg < 128 && !(reg % 4));
	return p->regs[reg/4];
}
static void level(void *ctx, unsigned int v)
{
	struct fake *p = ctx;
	p->writes++;
	if (p->fault == 3 && p->writes == 1) return;
	if (p->fault == 4 && p->writes == 2) return;
	p->regs[BB_TRI/4] = v;
}
static void tx(void *ctx, unsigned char v)
{
	struct fake *p = ctx;
	assert(get(ctx, BB_TRI) == 0x98 && get(ctx, BB_LSR) == BB_TEMT);
	p->byte = v;
	if (++p->tx == p->at && p->fault == 1) return;
	p->regs[BB_LSR/4] |= BB_DR;
	if (p->tx == p->at && p->fault == 5) p->regs[BB_LSR/4] = ~0U;
}
static unsigned char rx(void *ctx)
{
	struct fake *p = ctx;
	assert(get(ctx, BB_LSR) & BB_DR);
	p->regs[BB_LSR/4] &= ~BB_DR;
	return p->byte ^ (p->fault == 2 && p->tx == p->at);
}
static void pause_io(void) { pauses++; }
int main(void)
{
	const struct bb_ops ops = { get, level, tx, rx, pause_io };
	struct fake base = { .regs = { [BB_LSR/4]=BB_TEMT, [BB_TRI/4]=0x18 } }, p;
	unsigned int n, i, j;
	const unsigned int busy[] = { BB_IER, BB_SLEEP, BB_DMA, BB_HANDSHAKE, BB_LSR, BB_TRI };
	const int errors[] = {0,-ETIMEDOUT,-EBADMSG,-EIO,-EUCLEAN,-EIO};
	for (i=0;i<6;i++) {
		p=base; p.regs[busy[i]/4] |= i==5 ? BB_LOOP : 1;
		assert(bb_run(&ops,&p,&n)==-EBUSY && !n && !p.writes && !p.tx);
	}
	for (i=0;i<6;i++) for (j=1;j<=4;j++) {
		p=base; p.fault=i; p.at=j; pauses=0;
		assert(bb_run(&ops,&p,&n)==errors[i]);
		assert(pauses==(i==1 ? 100 : 0));
		assert(p.writes==(i==3 ? 1U : 2U) && get(&p,BB_TRI)==(i==4 ? 0x98 : 0x18));
		assert(n==(i==0 || i==4 ? 4 : i==3 ? 0 : j-1));
	}
	puts("PASS 6 busy gates, four-byte exchange, per-byte timeout/corruption/MMIO loss, loop enable/restore faults");
}
