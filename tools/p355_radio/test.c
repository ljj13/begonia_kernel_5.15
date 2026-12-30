// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include "begonia-btif.h"

struct device_node { bool enabled, shared; int len[8]; };
static const char *const props[] = {
	"no-map", "xiaomi,private-axi-lab", "xiaomi,exclusive-quiesced-axi-pool",
	"reusable", "linux,dma-default", "linux,cma-default",
	"xiaomi,isolated-btif-handoff", "xiaomi,stp-isolated-echo"
};
static bool of_device_is_available(const struct device_node *p) { return p->enabled; }
static bool of_device_is_compatible(const struct device_node *p, const char *s)
{
	return p->shared && !strcmp(s, "shared-dma-pool");
}
static const int *of_find_property(const struct device_node *p, const char *s, int *len)
{
	for (int i = 0; i < 8; ++i) {
		if (strcmp(props[i], s) || p->len[i] < 0)
			continue;
		if (len)
			*len = p->len[i];
		return &p->len[i];
	}
	return NULL;
}
#include "axi-checks.inc"

static struct {
	unsigned int tri, tx, rx, poll, fault, pauses;
	unsigned int drift, mask, writes;
	unsigned char byte;
} io;
static unsigned int get(void *ctx, unsigned int reg)
{
	(void)ctx;
	if (reg == BB_TRI)
		return io.tri;
	if (io.pauses && reg == io.drift)
		return io.mask;
	if (reg != BB_LSR)
		return 0;
	if (io.poll++ == io.fault)
		return 0;
	return BB_TEMT | (io.tx != io.rx ? BB_DR : 0);
}
static void level(void *ctx, unsigned int v) { (void)ctx; io.writes++; io.tri = v; }
static void tx(void *ctx, unsigned char v) { (void)ctx; io.byte = v; io.tx++; }
static unsigned char rx(void *ctx) { (void)ctx; io.rx++; return io.byte; }
static void pause_io(void) { io.pauses++; if (!io.drift) io.tri &= ~BB_LOOP; else if (io.drift == BB_TRI) io.tri = io.mask; }
int main(void)
{
	const struct bb_ops ops = { get, level, tx, rx, pause_io };
	const unsigned int regs[] = { BB_IER, BB_DMA, BB_DMA, BB_SLEEP, BB_HANDSHAKE };
	const unsigned char stp[] = { 0x80,0,2,0,1,1,0,0, 0x80,0,2,0,0x10,0,0,0 };
	for (unsigned int j = 0; j < 5; j++) {
		for (unsigned int i = 1; i <= 33; i++) {
			unsigned char received[16];
			unsigned int matched;
			memset(&io, 0, sizeof(io));
			io.tri = 0x18;
			io.fault = i;
			io.drift = regs[j];
			io.mask = j == 2 ? 2 : 1;
			assert(bb_exchange(&ops, NULL, &matched, stp, sizeof(stp), received) == -EBUSY);
			assert(io.pauses == 1 && io.tri == 0x18);
			assert(io.tx == i / 2 && io.rx == (i - 1) / 2 && matched == io.rx);
			assert(!memcmp(received, stp, matched));
		}
	}
	puts("PASS 165 STP poll-window changes: IRQ, DMA x2, sleep, handshake");
	for (unsigned int i = 1; i <= 33; i++) {
		for (unsigned int bit = 0; bit < 33; bit++) {
			unsigned int matched;
			memset(&io, 0, sizeof(io));
			io.tri = 0x18;
			io.fault = i;
			io.drift = BB_TRI;
			io.mask = bit == 32 ? ~0U : 0x98 ^ (1U << bit);
			assert(bb_exchange(&ops, NULL, &matched, stp, sizeof(stp), NULL) ==
			       (bit == 7 ? -EIO : -EUCLEAN));
			assert(io.writes == 1 && io.tri == io.mask && io.poll == i + 1);
			assert(io.tx == i / 2 && io.rx == (i - 1) / 2 && matched == io.rx);
		}
	}
	puts("PASS 1089 STP trigger drift and inaccessible register cases, no stale restore");
	for (unsigned int i = 1; i <= 9; i++) {
		unsigned int matched;
		memset(&io, 0, sizeof(io));
		io.tri = 0x18;
		io.fault = i;
		assert(bb_run(&ops, NULL, &matched) == -EIO);
		assert(io.pauses == 1 && io.tri == 0x18);
		assert(io.tx == i / 2 && io.rx == (i - 1) / 2 && matched == io.rx);
	}
	for (int flags = 0; flags < 4096; flags++) {
		struct device_node p = { .enabled = flags & 1, .shared = flags & 2 };
		for (int j = 0; j < 5; j++)
			p.len[j + (j >= 2)] = ((flags >> (2 + 2*j)) & 3) - 1;
		assert(bwa_private_pool(&p) == (flags == (3 | 4 | 16)));
		p.len[2] = flags - 1;
		assert(bwa_flag(&p, props[2]) == (flags == 1));
		p.len[6] = flags / 64 - 1;
		p.len[7] = flags % 64 - 1;
		assert(bb_handoff(&p, false) == (flags / 64 == 1));
		assert(bb_handoff(&p, true) == (flags == 65));
	}
	puts("PASS 9 BTIF loop losses, 4096 pool combinations, 4096 AXI lengths, 8192 BTIF handoffs");
}
