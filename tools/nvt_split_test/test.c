// SPDX-License-Identifier: GPL-2.0-or-later
/* Host SPI message recorder; negative ID inputs only. */
#include <assert.h>
#include <stdbool.h>
#include <errno.h>
#include <stdio.h>
#include <string.h>
#include "nvt_ts_protocol.h"
typedef unsigned char u8;
struct spi_transfer { const u8 *tx_buf; u8 *rx_buf; unsigned int len, cs_change; };
struct spi_message { struct spi_transfer *x[4]; unsigned int n, actual_length; int status; };
struct spi_device { unsigned int max_msg, max_xfer, count, short_by; int rc, status; u8 response, fill; };
#define spi_max_message_size(s) ((s)->max_msg)
#define spi_max_transfer_size(s) ((s)->max_xfer)
#define max(a,b) ((a)>(b)?(a):(b))
static void spi_message_init(struct spi_message *m) { memset(m,0,sizeof(*m)); }
static void spi_message_add_tail(struct spi_transfer *t, struct spi_message *m)
{
	assert(m->n < 4); m->x[m->n++] = t;
}
static unsigned int expected_addr, expected_len;
static u8 source[NVT_PROTO_MAX_TRANSFER];
static int spi_sync(struct spi_device *s, struct spi_message *m)
{
	unsigned int i, start = m->n == 4 || expected_len;
	s->count++;
	if (start) {
		assert(m->x[0]->cs_change && m->x[0]->len == 3);
		if (!expected_len) assert(!memcmp(m->x[0]->tx_buf,"\xff\x03\xec",3));
	}
	for (i=0;i<m->n;i++) {
		assert(!m->x[i]->cs_change || (start && !i));
		assert(!!m->x[i]->tx_buf != !!m->x[i]->rx_buf);
		m->actual_length += m->x[i]->len;
	}
	assert(m->x[start]->len == 1);
	if (expected_len) {
		const u8 *page = m->x[0]->tx_buf;
		assert(m->n==3 && page[0]==0xff && (*m->x[1]->tx_buf & 0x80));
		assert(((page[1]<<15u)|(page[2]<<7u)|(*m->x[1]->tx_buf & 127u))==expected_addr);
		assert(m->x[2]->len==expected_len && m->x[2]->tx_buf!=source);
		assert(!memcmp(m->x[2]->tx_buf,source,expected_len));
	} else if (m->n == 2) {
		assert(*m->x[0]->tx_buf == 0xfe && *m->x[1]->tx_buf == 0x69);
	} else {
		assert(*m->x[start]->tx_buf == 0x4e && m->x[start+1]->len == 1);
		*m->x[start+1]->rx_buf = s->response;
		assert(m->x[start+2]->len == 6);
		memset(m->x[start+2]->rx_buf,s->fill,6);
	}
	m->actual_length -= s->short_by;
	m->status = s->status;
	return s->rc;
}
#include "nvt_split.h"
int main(void)
{
	struct spi_device spi = { .max_msg=11,.max_xfer=6,.fill=0xff };
	static u8 buf[NVT_PROTO_MAX_TRANSFER];
	u8 page[3],cmd,status,tx[8]={0x4e},rx[8],write_cmd[]={0xfe,0x69};
	struct nvt_split s = { .spi=&spi, .page=page, .cmd=&cmd, .status=&status, .payload=buf };
	unsigned int i, actual, count;
	for(i=0;i<256;i++) {
		spi.response=i;
		memset(rx,0x55,sizeof(rx));
		int rc=nvt_split_sync(&s,tx,rx,8,&actual,true);
		assert(actual==11 && rc==(i==255?0:-EIO));
#ifdef CONFIG_BEGONIA_E6_TRACE
		assert(s.id_complete && *s.status == i);
#endif
		if(i<255) assert(rx[1]==0x55 && rx[7]==0x55);
	}
	assert(nvt_classify_chip_id(rx+2)==NVT_ID_ALL_FF);
	spi.fill=0;
	assert(!nvt_split_sync(&s,tx,rx,8,&actual,false) && actual==8);
	assert(nvt_classify_chip_id(rx+2)==NVT_ID_ALL_00);
	for(i=1;i<=11;i++) {
		spi.short_by=i; rx[2]=0xaa;
		assert(nvt_split_sync(&s,tx,rx,8,&actual,true)==-EMSGSIZE && rx[2]==0xaa);
#ifdef CONFIG_BEGONIA_E6_TRACE
		assert(!s.id_complete);
#endif
	}
	spi.short_by=0;spi.status=-EPIPE;
	assert(nvt_split_sync(&s,tx,rx,8,&actual,true)==-EPIPE);
	spi.status=0;spi.rc=-ETIMEDOUT;
	assert(nvt_split_sync(&s,tx,rx,8,&actual,true)==-ETIMEDOUT);
	spi.rc=0;
	assert(!nvt_split_sync(&s,write_cmd,NULL,2,&actual,false) && actual==2);
	count=spi.count;spi.max_msg=10;
	assert(nvt_split_sync(&s,tx,rx,8,&actual,true)==-EMSGSIZE);
	spi.max_xfer=5;
	assert(nvt_split_sync(&s,tx,rx,8,&actual,false)==-EMSGSIZE);
	assert(nvt_split_sync(&s,tx,NULL,8,&actual,false)==-EINVAL);
	assert(nvt_split_sync(&s,write_cmd,rx,2,&actual,false)==-EINVAL);
	assert(count==spi.count);
	for (i=0;i<sizeof(source);i++) source[i]=i*37;
	for (i=0;i<128;i++) for (unsigned int j=0;j<128;j++) {
		spi.max_msg=i; spi.max_xfer=j;
		unsigned int limit=(i<=4 || j<3)?0:(j<i-4?j:i-4);
		assert(nvt_split_limit(&s)==limit);
		count=spi.count;
		assert(nvt_split_sram(&s,0,source,limit+1,&actual)==-EMSGSIZE);
		assert(!actual && count==spi.count);
	}
	spi.max_msg=spi.max_xfer=~0U;
	assert(nvt_split_limit(&s)==sizeof(source));
	expected_len=1;
	for (i=0;i<0x800000;i++) {
		expected_addr=i;
		assert(!nvt_split_sram(&s,i,source,1,&actual) && actual==5);
	}
	expected_addr=0; expected_len=sizeof(source);
	assert(!nvt_split_sram(&s,0,source,expected_len,&actual));
	assert(actual==expected_len+4);
	for (i=1;i<=expected_len+4;i+=127) {
		spi.short_by=i;
		assert(nvt_split_sram(&s,0,source,expected_len,&actual)==-EMSGSIZE);
	}
	spi.short_by=0; spi.status=-EPIPE;
	assert(nvt_split_sram(&s,0,source,expected_len,&actual)==-EPIPE);
	count=spi.count;
	assert(nvt_split_region(0,~0U)==-ERANGE);
	assert(nvt_split_sram(&s,0x7fffff,source,2,&actual)==-ERANGE);
	assert(nvt_split_sram(&s,0x800000,source,1,&actual)==-ERANGE);
	assert(nvt_split_sram(&s,0,source,0,&actual)==-EINVAL);
	assert(spi.count==count);
	puts("PASS FORCE_PAGE 8388608 addresses, 16384 controller limits, 63KiB payload and truncated transfers");
	puts("PASS split SPI: all status bytes, 11 short lengths, CS/page order, transport errors, all-FF/00 rejection; no hardware evidence");
}
