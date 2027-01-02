#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "mt6785-mm-bus.h"

static u32 cfg[0x400 / 4];
static u32 status[0x40 / 4];
static u32 smi[0x400 / 4];
static struct { u32 value, offset; int page; } writes[8];
static int writes_n, live_calls, fail_live_at, fault;

enum { PAGE_CFG, PAGE_STATUS, PAGE_SMI };

static int page_offset(const volatile void *addr, u32 *offset)
{
	uintptr_t p = (uintptr_t)addr;

	if (p >= (uintptr_t)cfg && p < (uintptr_t)cfg + sizeof(cfg)) {
		*offset = p - (uintptr_t)cfg;
		return PAGE_CFG;
	}
	if (p >= (uintptr_t)status && p < (uintptr_t)status + sizeof(status)) {
		*offset = p - (uintptr_t)status;
		return PAGE_STATUS;
	}
	assert(p >= (uintptr_t)smi && p < (uintptr_t)smi + sizeof(smi));
	*offset = p - (uintptr_t)smi;
	return PAGE_SMI;
}

u32 test_readl(const volatile void *addr)
{
	u32 off;
	int page = page_offset(addr, &off);

	assert((off & 3) == 0);
	if (page == PAGE_CFG)
		return cfg[off / 4];
	if (page == PAGE_STATUS)
		return status[off / 4];
	return smi[off / 4];
}

void test_writel(u32 value, volatile void *addr)
{
	u32 off;
	int page = page_offset(addr, &off);

	assert(writes_n < (int)(sizeof(writes) / sizeof(writes[0])));
	assert((off & 3) == 0);
	writes[writes_n].value = value;
	writes[writes_n].offset = off;
	writes[writes_n].page = page;
	writes_n++;
	if (page == PAGE_CFG && off == 0x2a4)
		cfg[0x228 / 4] &= ~value;
	else if (page == PAGE_CFG && off == 0x2ac)
		cfg[0x258 / 4] &= ~value;
	else if (page == PAGE_SMI && off == 0x3c8)
		smi[0x3c0 / 4] &= ~value;
	else if (!((page == PAGE_CFG && off == 0x2a4) ||
		   (page == PAGE_CFG && off == 0x2ac) ||
		   (page == PAGE_CFG && off == 0x2d8) ||
		   (page == PAGE_SMI && off == 0x3c8)))
		assert(0 && "unexpected MM bus write");
	if (writes_n == 5 && fault == 2)
		cfg[0x2d0 / 4] |= BIT(4);
	if (writes_n == 5 && fault == 4)
		cfg[0x200 / 4] &= ~BIT(6);
}

static int live_check(void *unused)
{
	(void)unused;
	live_calls++;
	return live_calls == fail_live_at ? -EIO : 0;
}

struct fixture {
	struct mt6785_mm_bus bus;
};

static void reset(struct fixture *f)
{
	memset(cfg, 0, sizeof(cfg));
	memset(status, 0, sizeof(status));
	memset(smi, 0, sizeof(smi));
	cfg[0x200 / 4] = BIT(6);
	cfg[0x234 / 4] = BIT(5);
	cfg[0x228 / 4] = GENMASK(11, 10) | BIT(6);
	cfg[0x258 / 4] = GENMASK(17, 16);
	cfg[0x2ec / 4] = GENMASK(5, 0) | GENMASK(13, 8);
	status[0] = BIT(24);
	status[0x28 / 4] = BIT(14);
	smi[0x3c0 / 4] = GENMASK(7, 0);
	memset(f, 0, sizeof(*f));
	memset(writes, 0, sizeof(writes));
	writes_n = live_calls = fail_live_at = fault = 0;
}

static int run(struct fixture *f)
{
	return mt6785_mm_bus_release_inherited(&f->bus, cfg, status, smi,
						live_check, NULL);
}

int main(void)
{
	struct fixture f;
	int rc, cases = 0;

	/* Real C174 inherited prestate: both WAY controls already on and
	 * updated; only five normal W1C release aliases are written. As
	 * documented by BUS_PROT_WR_IGN and observed in C174, MM STA1 stays
	 * asserted after the writes; that is not a failed clear request.
	 */
	reset(&f);
	rc = run(&f);
	assert(rc == 0 && f.bus.phase == MT6785_MM_BUS_ISSUED);
	assert(f.bus.writes == 5 && writes_n == 5 && live_calls == 3);
	assert(writes[0].page == PAGE_CFG && writes[0].offset == 0x2a4 &&
	       writes[0].value == BIT(6));
	assert(writes[1].page == PAGE_CFG && writes[1].offset == 0x2a4 &&
	       writes[1].value == GENMASK(11, 10));
	assert(writes[2].page == PAGE_CFG && writes[2].offset == 0x2ac &&
	       writes[2].value == GENMASK(17, 16));
	assert(writes[3].page == PAGE_SMI && writes[3].offset == 0x3c8 &&
	       writes[3].value == (GENMASK(7, 0) & ~BIT(5)));
	assert(writes[4].page == PAGE_CFG && writes[4].offset == 0x2d8 &&
	       writes[4].value == (GENMASK(5, 0) & ~BIT(2)));
	assert(f.bus.axi_req_before == 0 && f.bus.axi_ack_before == 0xc40);
	assert(f.bus.ext_req_before == 0 && f.bus.ext_ack_before == 0x30000);
	assert(f.bus.clamp_before == 0xdf && f.bus.clamp_after == 0);
	assert(f.bus.mm_req_before == 0 && f.bus.mm_ack_before == 0x3b);
	assert(f.bus.mm_req_after == 0 && f.bus.mm_ack_after == 0x3b);
	assert(f.bus.way_before == 0x60 && f.bus.way_after == 0x60);
	assert(f.bus.way_sta_before == 0x01004000 &&
	       f.bus.way_sta_after == 0x01004000);
	assert(cfg[0x2ec / 4] == 0x3f3f);
	assert((cfg[0x2ec / 4] & ~GENMASK(5, 0)) == GENMASK(13, 8));
	assert(smi[0x3c0 / 4] == BIT(5));
	assert(f.bus.error == 0);
	rc = run(&f);
	assert(rc == -EALREADY && writes_n == 5 && live_calls == 3);
	cases++;

	/* No precondition error may reach hardware or poison the object. */
	reset(&f);
	fail_live_at = 1;
	assert(run(&f) == -EIO && f.bus.phase == MT6785_MM_BUS_IDLE &&
	       writes_n == 0 && live_calls == 1);
	cases++;
	reset(&f);
	fail_live_at = 2;
	assert(run(&f) == -EIO && f.bus.phase == MT6785_MM_BUS_IDLE &&
	       writes_n == 0 && live_calls == 2);
	cases++;
	reset(&f);
	cfg[0x200 / 4] &= ~BIT(6);
	assert(run(&f) == -EBUSY && f.bus.phase == MT6785_MM_BUS_IDLE &&
	       writes_n == 0 && f.bus.way_before == BIT(5));
	cases++;
	reset(&f);
	status[0] = 0;
	assert(run(&f) == -EBUSY && f.bus.phase == MT6785_MM_BUS_IDLE &&
	       writes_n == 0 && f.bus.way_sta_before == BIT(14));
	cases++;
	reset(&f);
	cfg[0x220 / 4] = BIT(6);
	assert(run(&f) == -EBUSY && writes_n == 0 && f.bus.axi_req_before == BIT(6));
	cases++;
	reset(&f);
	cfg[0x2d0 / 4] = BIT(4);
	assert(run(&f) == -EBUSY && writes_n == 0 && f.bus.mm_req_before == BIT(4));
	cases++;
	reset(&f);
	cfg[0x2ec / 4] = BIT(8);
	assert(run(&f) == -EBUSY && writes_n == 0 && f.bus.mm_ack_before == 0);
	cases++;
	reset(&f);
	assert(mt6785_mm_bus_release_inherited(NULL, cfg, status, smi,
					      live_check, NULL) == -EINVAL);
	assert(mt6785_mm_bus_release_inherited(&f.bus, cfg, cfg, smi,
					      live_check, NULL) == -EINVAL);
	assert(mt6785_mm_bus_release_inherited(&f.bus, cfg, status, smi,
					      NULL, NULL) == -EINVAL);
	assert(writes_n == 0 && live_calls == 0);
	cases++;

	/* After the first write every invariant failure is latched; no rollback, retry or
	 * acknowledgement from outside can turn it into a released state.
	 */
	reset(&f);
	fault = 2;
	assert(run(&f) == -EBUSY && f.bus.phase == MT6785_MM_BUS_ERROR &&
	       f.bus.error == -EBUSY && writes_n == 5 && live_calls == 3);
	assert(f.bus.mm_req_after == BIT(4) && f.bus.mm_ack_after == 0x3b);
	assert(run(&f) == -EBUSY && writes_n == 5 && live_calls == 3);
	cases++;
	reset(&f);
	fault = 4;
	assert(run(&f) == -EIO && f.bus.phase == MT6785_MM_BUS_ERROR &&
	       f.bus.error == -EIO && writes_n == 5 && live_calls == 3);
	assert(f.bus.way_after == BIT(5) && f.bus.way_sta_after == 0x01004000);
	assert(run(&f) == -EIO && writes_n == 5 && live_calls == 3);
	cases++;
	reset(&f);
	fail_live_at = 3;
	assert(run(&f) == -EIO && f.bus.phase == MT6785_MM_BUS_ERROR &&
	       f.bus.error == -EIO && writes_n == 5 && live_calls == 3);
	assert(run(&f) == -EIO && writes_n == 5 && live_calls == 3);
	cases++;

	printf("PASS mm_bus_host cases=%d writes=5 way-unchanged=0x60 issued-stale-ack\n",
	       cases);
	return 0;
}
