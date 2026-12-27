// SPDX-License-Identifier: GPL-2.0-only
#include <string.h>
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include "begonia-stp.h"
static unsigned char buf[4101], h4[4095], stage[4095], acl[4095]={2,1,0,0xfa,0xf};
static struct bst_rx r;
static int n, fail;
static int emit(void *ctx, const unsigned char *p, unsigned int len)
{
	assert(!ctx);
	if (fail) return -EIO;
	if (p[0]==2) assert(len==4095 && !memcmp(p,acl,len));
	else assert(len==3 && p[0]==4 && p[1]==14 && p[2]==0);
	n++;
	return 0;
}
static int feed(int len)
{
	for(int i=0;i<len;i++) {
		int rc=bst_feed(&r,stage,sizeof(stage),buf[i],0,emit,NULL);
		if(rc) return rc;
	}
	return 0;
}
static void reset(void){ r=(struct bst_rx){.h4=h4,.cap=sizeof(h4)}; n=0; }
int main(void)
{
	unsigned char ev[]={4,14,0,4,14,0};
	for(int i=5;i<4095;i++) acl[i]=i;
	for(int i=1;i<4095;i++) {
		reset(); assert(!feed(bst_wrap(buf,sizeof(buf),acl,i)) && !n);
		assert(!feed(bst_wrap(buf,sizeof(buf),acl+i,4095-i)) && n==1 && !r.have && !r.pos);
	}
	for(int i=0;i<12;i++) {
		reset();assert(bst_wrap(buf,sizeof(buf),ev,6)==12);assert(!feed(i) && !n);
	}
	assert(bst_wrap(buf,12,ev,6)==12);
	reset(); assert(!feed(12) && n==2);
	for(int i=0;i<12;i++) {
		if(i>=4 && i<10) continue;
		reset();bst_wrap(buf,12,ev,6);buf[i]^=0x80;
		int rc=feed(12);assert(!n && (rc<0 || r.pos));
		if(rc) assert(feed(1)==rc);
	}
	reset();fail=1;bst_wrap(buf,12,ev,6);assert(feed(12)==-EIO && !n);fail=0;
	reset();buf[4]=1;assert(feed(12)==-EPROTO);
	reset();acl[4]=0xff;assert(feed(bst_wrap(buf,sizeof(buf),acl,5))==-EMSGSIZE);
	assert(bst_wrap(buf,11,ev,6)==-EMSGSIZE && bst_wrap(buf,12,ev,0)==-EMSGSIZE);
	assert(bst_wrap(buf,sizeof(buf),acl,4096)==-EMSGSIZE);
	puts("STP mandatory: 4094 ACL splits, aggregation, truncation, malformed headers/trailers, RX direction, bounds, consumer failure PASS");
}
