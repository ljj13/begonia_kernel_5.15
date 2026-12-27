// SPDX-License-Identifier: GPL-2.0-only
#include <stdio.h>
#include <assert.h>
#include <string.h>
#include <errno.h>
#include "begonia-gps-pio.h"
#include "../../kernel/src/include/linux/platform_data/begonia-gnss.h"
#include "../../kernel/src/drivers/gnss/begonia-gnss-rx.h"
struct port {
	unsigned char wire[2010];
	unsigned int ptr, available, fault;
	struct bg_frame frame;
};
static unsigned int get(void *ctx, unsigned int offset)
{
	struct port *p = ctx;
	if (offset == p->fault)
		return ~0U;
	return offset == BB_LSR && p->ptr < p->available;
}
static unsigned char read_byte(void *ctx)
{
	struct port *p = ctx;
	assert(p->ptr < p->available);
	return p->wire[p->ptr++];
}
static const struct bb_ops ops = { .get = get, .rx = read_byte };
static int receive(void *ctx, unsigned int ch, unsigned char *buf, unsigned int n)
{
	struct port *p = ctx;
	assert(ch == 2);
	return bg_recv(&p->frame, &ops, p, buf, n);
}
struct sink { unsigned char data[2000]; unsigned int n; };
static int push(void *ctx, const unsigned char *buf, unsigned int n)
{
	struct sink *s = ctx;
	if (n > 37)
		n = 37;
	assert(s->n + n <= sizeof(s->data));
	memcpy(s->data + s->n, buf, n);
	s->n += n;
	return n;
}
int main(void)
{
	struct port p = {};
	struct begonia_gnss_link link = { .ctx = &p, .recv = receive };
	unsigned char b[2000];
	unsigned int faults[] = { BB_IER, BB_DMA, BB_TRI, BB_SLEEP, BB_HANDSHAKE, BB_LSR };
	p.wire[0] = 0x80;
	for (unsigned int n=1; n<2000; n++) {
		struct sink s = {};
		struct bgn_rx rx = {};
		p.ptr = 0;
		p.wire[1] = 0x20 | (n >> 8);
		p.wire[2] = n;
		p.wire[n+3] = n*37;
		for (p.available=0; p.available<n+6; p.available++) {
			assert(!bgn_pump(&rx, &link, push, &s));
			assert(!s.n && p.ptr==p.available);
		}
		while (s.n<n)
			assert(bgn_pump(&rx, &link, push, &s)>0);
		assert(s.n==n && !memcmp(s.data,p.wire+4,n) && !p.frame.pos);
	}
	for (unsigned int n=0; n<4096; n++) {
		if (n && n<2000) continue;
		p.ptr=0; p.frame=(struct bg_frame){};
		p.wire[1]=0x20|(n>>8); p.wire[2]=n;
		assert(receive(&p,2,b,sizeof(b))==-EMSGSIZE);
	}
	p.wire[1]=0x20; p.wire[2]=1; p.wire[5]=p.wire[6]=0;
	for (unsigned int i=0; i<7; i++) {
		if (i==2 || i==4) continue;
		p.ptr=0; p.frame=(struct bg_frame){}; p.wire[i]^=0x80;
		assert(receive(&p,2,b,sizeof(b))<0);
		p.wire[i]^=0x80;
		assert(receive(&p,2,b,sizeof(b))==p.frame.error && p.frame.error<0);
	}
	for (unsigned int i=0; i<6; i++) {
		p.ptr=0; p.frame=(struct bg_frame){}; p.fault=faults[i];
		assert(receive(&p,2,b,sizeof(b))<0 && !p.ptr);
	}
	puts("PASS 1999 lengths byte-split to 37B sink, 2097 illegal lengths, 5 frame faults, 6 MMIO guards");
}
