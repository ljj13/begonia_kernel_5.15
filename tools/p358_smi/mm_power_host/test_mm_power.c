#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "mt6785-mm-power.h"

enum mock_page { CFG, STATUS, SMI, SPM };

static u32 cfg[0x400 / 4];
static u32 status[0x40 / 4];
static u32 smi[0x400 / 4];
static u32 spm[0x400 / 4];
static struct {
	enum mock_page page;
	u32 offset;
	u32 value;
} journal[32];
static int writes_n, accesses_n, ignore_write_at, test_restore_si2_on_wr;
int test_poll_limit = 3;

static enum mock_page page_for(const volatile void *addr, u32 *offset)
{
	uintptr_t p = (uintptr_t)addr;

	if (p >= (uintptr_t)cfg && p < (uintptr_t)cfg + sizeof(cfg)) {
		*offset = p - (uintptr_t)cfg;
		return CFG;
	}
	if (p >= (uintptr_t)status &&
	    p < (uintptr_t)status + sizeof(status)) {
		*offset = p - (uintptr_t)status;
		return STATUS;
	}
	if (p >= (uintptr_t)smi && p < (uintptr_t)smi + sizeof(smi)) {
		*offset = p - (uintptr_t)smi;
		return SMI;
	}
	assert(p >= (uintptr_t)spm && p < (uintptr_t)spm + sizeof(spm));
	*offset = p - (uintptr_t)spm;
	return SPM;
}

u32 test_readl(const volatile void *addr)
{
	u32 off;
	enum mock_page page = page_for(addr, &off);
	u32 value;

	assert((off & 3) == 0);
	accesses_n++;
	switch (page) {
	case CFG:
		value = cfg[off / 4];
		break;
	case STATUS:
		value = status[off / 4];
		break;
	case SMI:
		/* The MM island owns SMI: touching it after SPM power-off
		 * would be a real bus hang, not a test-only limitation.
		 */
		assert((spm[0x160 / 4] & BIT(3)) &&
		       (spm[0x164 / 4] & BIT(3)));
		value = smi[off / 4];
		break;
	case SPM:
		value = spm[off / 4];
		break;
	default:
		assert(0);
	}
	return value;
}

void test_writel(u32 value, volatile void *addr)
{
	u32 off;
	enum mock_page page = page_for(addr, &off);

	assert((off & 3) == 0);
	writes_n++;
	if (writes_n == ignore_write_at)
		return;
	assert(writes_n <= (int)(sizeof(journal) / sizeof(journal[0])));
	journal[writes_n - 1].page = page;
	journal[writes_n - 1].offset = off;
	journal[writes_n - 1].value = value;
	switch (page) {
	case CFG:
		switch (off) {
		case 0x2d4: /* MM protect set */
			cfg[0x2d0 / 4] |= value;
			/* Hardware ACKs only this controller's step-1 group;
			 * bit 6 belongs to step 5 on the PROTECTEN controller.
			 */
			cfg[0x2ec / 4] |= value & 0x3bu;
			break;
		case 0x2d8: /* MM protect clear: ACK stays sticky */
			cfg[0x2d0 / 4] &= ~value;
			break;
		case 0x2a8: /* ext protect set */
			cfg[0x250 / 4] |= value;
			cfg[0x258 / 4] |= value;
			break;
		case 0x2ac: /* ext protect clear */
			cfg[0x250 / 4] &= ~value;
			cfg[0x258 / 4] &= ~value;
			break;
		case 0x2a0: /* axi/WR protect set */
			cfg[0x220 / 4] |= value;
			/* Vendor step 5 (WR) can only be acknowledged after
			 * both WAY_EN clears. A poisoned/incomplete earlier
			 * write leaves the request pending until poll timeout.
			 */
			if (!(value & BIT(6)) ||
			    (!(cfg[0x200 / 4] & BIT(6)) &&
			     !(cfg[0x234 / 4] & BIT(5))))
				cfg[0x228 / 4] |= value;
			else
				cfg[0x228 / 4] |= value & ~BIT(6);
			if (test_restore_si2_on_wr && value == BIT(6))
				cfg[0x234 / 4] |= BIT(5);
			break;
		case 0x2a4: /* axi/WR protect clear, no clear-ACK wait */
			cfg[0x220 / 4] &= ~value;
			cfg[0x228 / 4] &= ~value;
			break;
		case 0x3bc: /* SI0 WAY off, completion stays high */
			assert(value == BIT(6));
			cfg[0x200 / 4] &= ~value;
			break;
		case 0x3b8: /* SI0 WAY on */
			assert(value == BIT(6));
			cfg[0x200 / 4] |= value;
			break;
		case 0x234: /* SI2 WAY RMW: reserved bits are preserved */
			cfg[0x234 / 4] = value;
			break;
		default:
			assert(0 && "unexpected CFG write");
		}
		break;
	case SMI:
		if (off == 0x3c4) { /* clamp set */
			/* Reserved bit 5 must not be included in the poll. */
			smi[0x3c0 / 4] |= value & 0xdfu;
		} else if (off == 0x3c8) { /* WR_IGN clamp clear */
			assert(value == MT6785_MM_POWER_PROT_CLAMP);
			smi[0x3c0 / 4] &= ~value;
		} else {
			assert(0 && "unexpected SMI write");
		}
		break;
	case SPM:
		assert(off == 0x30c);
		spm[off / 4] = value;
		if (value & BIT(8))
			value |= BIT(12);
		else
			value &= ~BIT(12);
		spm[off / 4] = value;
		if ((value & BIT(2)) && (value & BIT(3))) {
			spm[0x160 / 4] |= BIT(3);
			spm[0x164 / 4] |= BIT(3);
		} else if (!(value & BIT(2)) && !(value & BIT(3))) {
			spm[0x160 / 4] &= ~BIT(3);
			spm[0x164 / 4] &= ~BIT(3);
		}
		break;
	default:
		assert(0 && "write to read-only mock page");
	}
}

struct fixture {
	struct mt6785_mm_power power;
};

static void reset(struct fixture *f)
{
	memset(cfg, 0, sizeof(cfg));
	memset(status, 0, sizeof(status));
	memset(smi, 0, sizeof(smi));
	memset(spm, 0, sizeof(spm));
	memset(journal, 0, sizeof(journal));
	memset(f, 0, sizeof(*f));
	writes_n = accesses_n = ignore_write_at = test_restore_si2_on_wr = 0;
	test_poll_limit = 3;

	/* Running vendor MM domain with bus protections released. The MM
	 * acknowledgement is intentionally sticky, as C174 observed.
	 */
	spm[0x30c / 4] = 0x0800000d;
	spm[0x160 / 4] = BIT(3) | BIT(15);
	spm[0x164 / 4] = BIT(3) | BIT(12);
	cfg[0x200 / 4] = BIT(6) | BIT(9);
	cfg[0x234 / 4] = BIT(5) | BIT(12);
	cfg[0x2ec / 4] = MT6785_MM_POWER_PROT_MM | BIT(8) | BIT(13);
	status[0] = BIT(24) | BIT(1);
	status[0x28 / 4] = BIT(14) | BIT(2);
}

static void check_down_journal(void)
{
	static const struct {
		enum mock_page page;
		u32 offset;
	} first[13] = {
		{ CFG, 0x2d4 }, { SMI, 0x3c4 }, { CFG, 0x2a8 },
		{ CFG, 0x2a0 }, { CFG, 0x3bc }, { CFG, 0x234 },
		{ CFG, 0x2a0 }, { SPM, 0x30c }, { SPM, 0x30c },
		{ SPM, 0x30c }, { SPM, 0x30c }, { SPM, 0x30c },
		{ SPM, 0x30c },
	};
	u32 i;

	for (i = 0; i < 13; i++) {
		assert(journal[i].page == first[i].page);
		assert(journal[i].offset == first[i].offset);
	}
}

static void check_up_journal(void)
{
	static const struct {
		enum mock_page page;
		u32 offset;
	} last[13] = {
		{ SPM, 0x30c }, { SPM, 0x30c }, { SPM, 0x30c },
		{ SPM, 0x30c }, { SPM, 0x30c }, { SPM, 0x30c },
		{ CFG, 0x2a4 }, { CFG, 0x234 }, { CFG, 0x3b8 },
		{ CFG, 0x2a4 }, { CFG, 0x2ac }, { SMI, 0x3c8 },
		{ CFG, 0x2d8 },
	};
	u32 i;

	for (i = 0; i < 13; i++) {
		assert(journal[13 + i].page == last[i].page);
		assert(journal[13 + i].offset == last[i].offset);
	}
}

static void test_success_and_repeat(void)
{
	struct fixture f;
	int rc, prev_writes;

	reset(&f);
	rc = mt6785_mm_power_down(&f.power, spm, cfg, status, smi);
	assert(rc == 0);
	assert(f.power.phase == MT6785_MM_POWER_OFF);
	assert(f.power.writes == 13 && writes_n == 13);
	assert(f.power.asserted == MT6785_MM_POWER_ASSERT_ALL);
	assert(f.power.released == 0);
	assert(f.power.ctl_before == 0x0800000d);
	assert(f.power.mm_ack_before == MT6785_MM_POWER_PROT_MM);
	assert((f.power.ctl_off & MT6785_MM_POWER_CTL_MASK) ==
	       MT6785_MM_POWER_CTL_OFF);
	assert(!(f.power.sta_off & BIT(3)) && !(f.power.sta2_off & BIT(3)));
	assert(f.power.way_before == 0x60 && f.power.way_off == 0);
	assert(f.power.clamp_off == MT6785_MM_POWER_PROT_CLAMP);
	assert(f.power.axi_req_off ==
	       (MT6785_MM_POWER_PROT_AXI | MT6785_MM_POWER_PROT_WR));
	assert(f.power.ext_req_off == MT6785_MM_POWER_PROT_EXT);
	assert(f.power.isolate_fail == 0);
	assert(f.power.mm_req_after == MT6785_MM_POWER_PROT_MM);
	assert(f.power.clamp_after == MT6785_MM_POWER_PROT_CLAMP);
	assert(!(f.power.si0_cfg_after & BIT(6)));
	assert(!(f.power.si2_cfg_after & BIT(5)));
	assert(f.power.si0_sta_after & BIT(24));
	assert(f.power.si2_sta_after & BIT(14));
	assert((cfg[0x200 / 4] & BIT(9)) && (cfg[0x234 / 4] & BIT(12)));
	check_down_journal();

	prev_writes = writes_n;
	rc = mt6785_mm_power_down(&f.power, spm, cfg, status, smi);
	assert(rc == -EALREADY && writes_n == prev_writes);
	assert(f.power.phase == MT6785_MM_POWER_OFF);

	rc = mt6785_mm_power_up(&f.power, spm, cfg, status, smi);
	assert(rc == 0);
	assert(f.power.phase == MT6785_MM_POWER_ON);
	assert(f.power.writes == 26 && writes_n == 26);
	assert(f.power.released == MT6785_MM_POWER_RELEASE_ALL);
	assert((f.power.ctl_on & MT6785_MM_POWER_CTL_MASK) ==
	       MT6785_MM_POWER_CTL_ON);
	assert((f.power.sta_on & BIT(3)) && (f.power.sta2_on & BIT(3)));
	assert(f.power.way_on == 0x60);
	assert(f.power.clamp_on == 0);
	assert(f.power.error == 0);
	assert(!(cfg[0x220 / 4] & (GENMASK(11, 10) | BIT(6))));
	assert(!(cfg[0x250 / 4] & GENMASK(17, 16)));
	assert(!(cfg[0x2d0 / 4] & MT6785_MM_POWER_PROT_MM));
	assert((cfg[0x2ec / 4] & MT6785_MM_POWER_PROT_MM) ==
	       MT6785_MM_POWER_PROT_MM);
	assert((cfg[0x200 / 4] & BIT(9)) && (cfg[0x234 / 4] & BIT(12)));
	check_up_journal();

	prev_writes = writes_n;
	rc = mt6785_mm_power_up(&f.power, spm, cfg, status, smi);
	assert(rc == -EALREADY && writes_n == prev_writes);
}

static void test_reuse_and_cycle(void)
{
	struct fixture f;
	int rc;

	reset(&f);
	rc = mt6785_mm_power_cycle(&f.power, spm, cfg, status, smi);
	assert(rc == 0 && f.power.phase == MT6785_MM_POWER_ON);
	assert(f.power.writes == 26);

	/* A completed cycle leaves the object reusable, with new writes. */
	memset(&f.power, 0, sizeof(f.power));
	writes_n = 0;
	rc = mt6785_mm_power_cycle(&f.power, spm, cfg, status, smi);
	assert(rc == 0 && f.power.phase == MT6785_MM_POWER_ON);
	assert(f.power.writes == 26 && writes_n == 26);
	assert((cfg[0x2ec / 4] & MT6785_MM_POWER_PROT_MM) ==
	       MT6785_MM_POWER_PROT_MM);
}

static void test_refusals(void)
{
	struct fixture f;
	int rc;

	reset(&f);
	assert(mt6785_mm_power_up(&f.power, spm, cfg, status, smi) == -EALREADY);
	assert(writes_n == 0);

	/* Each precondition fails before a single write. */
	reset(&f);
	spm[0x30c / 4] &= ~BIT(3);
	rc = mt6785_mm_power_down(&f.power, spm, cfg, status, smi);
	assert(rc == -EBUSY && writes_n == 0);
	assert(f.power.phase == MT6785_MM_POWER_IDLE && !f.power.error);

	reset(&f);
	spm[0x164 / 4] &= ~BIT(3);
	assert(mt6785_mm_power_down(&f.power, spm, cfg, status, smi) == -EBUSY);
	assert(writes_n == 0);

	reset(&f);
	cfg[0x200 / 4] &= ~BIT(6);
	assert(mt6785_mm_power_down(&f.power, spm, cfg, status, smi) == -EBUSY);
	assert(writes_n == 0);

	reset(&f);
	cfg[0x2d0 / 4] = BIT(0);
	assert(mt6785_mm_power_down(&f.power, spm, cfg, status, smi) == -EBUSY);
	assert(writes_n == 0);

	reset(&f);
	smi[0x3c0 / 4] = BIT(0);
	assert(mt6785_mm_power_down(&f.power, spm, cfg, status, smi) == -EBUSY);
	assert(writes_n == 0);

	reset(&f);
	assert(mt6785_mm_power_down(&f.power, spm, cfg, status, cfg) == -EINVAL);
	assert(mt6785_mm_power_down(NULL, spm, cfg, status, smi) == -EINVAL);
	assert(writes_n == 0);
}

static void test_down_failure_latches(void)
{
	struct fixture f;
	int rc, at, prev_writes;

	for (at = 1; at <= 13; at++) {
		reset(&f);
		ignore_write_at = at;
		rc = mt6785_mm_power_down(&f.power, spm, cfg, status, smi);
		assert(rc < 0);
		assert(f.power.error == rc);
		assert(f.power.phase == MT6785_MM_POWER_ERROR);
		assert(f.power.phase != MT6785_MM_POWER_OFF);
		prev_writes = writes_n;
		assert(mt6785_mm_power_down(&f.power, spm, cfg, status, smi) == rc);
		assert(writes_n == prev_writes);
		assert(mt6785_mm_power_up(&f.power, spm, cfg, status, smi) == rc);
		assert(writes_n == prev_writes);
	}
}

static void test_up_failure_latches(void)
{
	struct fixture f;
	int rc, at, prev_writes;

	for (at = 14; at <= 26; at++) {
		reset(&f);
		assert(mt6785_mm_power_down(&f.power, spm, cfg, status, smi) == 0);
		ignore_write_at = at;
		rc = mt6785_mm_power_up(&f.power, spm, cfg, status, smi);
		if (rc >= 0)
			fprintf(stderr, "undetected up fault at write %d\n", at);
		assert(rc < 0);
		assert(f.power.error == rc);
		assert(f.power.phase == MT6785_MM_POWER_ERROR);
		assert(f.power.phase != MT6785_MM_POWER_ON);
		prev_writes = writes_n;
		assert(mt6785_mm_power_up(&f.power, spm, cfg, status, smi) == rc);
		assert(writes_n == prev_writes);
		assert(mt6785_mm_power_down(&f.power, spm, cfg, status, smi) == rc);
		assert(writes_n == prev_writes);
	}
}

static void test_off_invariant_and_poll_timeout(void)
{
	struct fixture f;
	int rc;

	reset(&f);
	assert(mt6785_mm_power_down(&f.power, spm, cfg, status, smi) == 0);
	/* An unprotected island must never be woken by this state machine. */
	cfg[0x220 / 4] &= ~BIT(10);
	rc = mt6785_mm_power_up(&f.power, spm, cfg, status, smi);
	assert(rc == -EBUSY && f.power.phase == MT6785_MM_POWER_ERROR);
	assert(f.power.error == -EBUSY);

	/* One-step poll budget is enough for an already-set ack; zero-modelled
	 * changes are covered by the ignored-write cases above.
	 */
	reset(&f);
	test_poll_limit = 1;
	assert(mt6785_mm_power_cycle(&f.power, spm, cfg, status, smi) == 0);
}

static void test_isolate_only(void)
{
	struct fixture f;
	const u32 ctl_before = 0x0800000d;
	int i, rc;

	reset(&f);
	rc = mt6785_mm_power_isolate(&f.power, spm, cfg, status, smi);
	assert(rc == 0 && f.power.phase == MT6785_MM_POWER_ISOLATED);
	assert(f.power.error == 0 && writes_n == 7 && f.power.writes == 7);
	assert(f.power.asserted == MT6785_MM_POWER_ASSERT_ALL);
	assert(f.power.released == 0 && f.power.isolate_fail == 0);
	assert(spm[0x30c / 4] == ctl_before);
	for (i = 0; i < 7; i++)
		assert(journal[i].page != SPM);

	/* No retry, no implicit SPM continuation, no rollback. */
	assert(mt6785_mm_power_isolate(&f.power, spm, cfg, status, smi) ==
	       -EALREADY);
	assert(mt6785_mm_power_down(&f.power, spm, cfg, status, smi) ==
	       -EALREADY);
	assert(mt6785_mm_power_up(&f.power, spm, cfg, status, smi) ==
	       -EALREADY);
	assert(writes_n == 7 && spm[0x30c / 4] == ctl_before);
	assert(f.power.phase == MT6785_MM_POWER_ISOLATED);
}

static void test_final_invariant_snapshot(void)
{
	struct fixture f;
	int rc;

	reset(&f);
	test_restore_si2_on_wr = 1;
	rc = mt6785_mm_power_isolate(&f.power, spm, cfg, status, smi);
	if (rc != -EIO)
		fprintf(stderr, "snapshot failure rc=%d errno=%d writes=%u asserted=%x fail=%x si2=%08x/%08x\n",
			rc, f.power.error, f.power.writes, f.power.asserted,
			f.power.isolate_fail, f.power.si2_cfg_after,
			f.power.si2_sta_after);
	assert(rc == -EIO && f.power.error == -EIO);
	assert(f.power.phase == MT6785_MM_POWER_ERROR);
	assert(f.power.writes == 7 && writes_n == 7);
	assert(f.power.asserted == MT6785_MM_POWER_ASSERT_ALL);
	assert(f.power.isolate_fail == MT6785_MM_POWER_ISOLATE_SI2);
	assert(f.power.mm_req_after == MT6785_MM_POWER_PROT_MM);
	assert((f.power.mm_ack_after & MT6785_MM_POWER_PROT_MM) ==
	       MT6785_MM_POWER_PROT_MM);
	assert(f.power.clamp_after == MT6785_MM_POWER_PROT_CLAMP);
	assert((f.power.ext_req_after & f.power.ext_ack_after &
		MT6785_MM_POWER_PROT_EXT) == MT6785_MM_POWER_PROT_EXT);
	assert((f.power.axi_req_after & f.power.axi_ack_after &
		(MT6785_MM_POWER_PROT_AXI | MT6785_MM_POWER_PROT_WR)) ==
	       (MT6785_MM_POWER_PROT_AXI | MT6785_MM_POWER_PROT_WR));
	assert(!(f.power.si0_cfg_after & BIT(6)));
	assert(f.power.si2_cfg_after & BIT(5));
	assert(f.power.si2_sta_after & BIT(14));
	assert(spm[0x30c / 4] == 0x0800000d);
	rc = mt6785_mm_power_isolate(&f.power, spm, cfg, status, smi);
	assert(rc == -EIO && writes_n == 7);
	assert(mt6785_mm_power_down(&f.power, spm, cfg, status, smi) == -EIO);
	assert(writes_n == 7);
}

int main(void)
{
	test_success_and_repeat();
	test_reuse_and_cycle();
	test_refusals();
	test_down_failure_latches();
	test_up_failure_latches();
	test_off_invariant_and_poll_timeout();
	test_isolate_only();
	test_final_invariant_snapshot();
	printf("PASS mm_power_host cases=8 fault-writes=26 writes/cycle=26 isolate-writes=7 phases=11\n");
	return 0;
}
