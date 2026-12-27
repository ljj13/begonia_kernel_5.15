// SPDX-License-Identifier: GPL-2.0-only
#include <stdio.h>
#include <assert.h>
#include <errno.h>
#include "begonia-gps-lna.h"

struct pad { int value, calls, errors, mismatch, writes; };
static int readback(void *ctx)
{
	struct pad *p = ctx;
	int mask = 1 << p->calls++;

	if (p->errors & mask)
		return -ETIMEDOUT;
	return p->value ^ !!(p->mismatch & mask);
}
static int drive(void *ctx, int high)
{
	struct pad *p = ctx;
	int mask = 1 << p->calls++;

	p->writes++;
	p->value = high; /* bus error after commit */
	return p->errors & mask ? -EREMOTEIO : 0;
}
static const struct blna_io io = { readback, drive };
int main(void)
{
	unsigned int n = 0;
	for (int count=0; count<=16; count++)
		for (int pin=0; pin<256; pin++)
			for (int flags=0; flags<256; flags++) {
				assert(blna_valid(count,pin,flags)==(count==2 && pin==74 && !flags));
				n++;
			}
	for (int errors=0; errors<16; errors++)
		for (int mismatch=0; mismatch<16; mismatch++) {
			struct pad p = { .errors=errors, .mismatch=mismatch };
			int fault=0, result=blna_switch(&io,&p,1,&fault);
			int fail=(errors&3)||(mismatch&2);
			int start=errors&1 ? 1 : 2;
			int unsafe=fail && (((errors>>start)&3)||((mismatch>>start)&2));
			assert(!!result==fail && fault==unsafe);
			assert(p.value==!fail && p.writes==1+fail);
			if (fault) {
				assert(blna_switch(&io,&p,1,&fault)==-EIO);
				assert(p.writes==2);
			}
			p.calls=0;
			assert(!!blna_switch(&io,&p,0,&fault)==fail);
			assert(fault==fail && !p.value);
			p.errors=p.mismatch=0;
			assert(!blna_switch(&io,&p,0,&fault) && !fault);
		}
	printf("PASS %u GPIO tuples, 256 write/readback/rollback combinations\n", n);
}
