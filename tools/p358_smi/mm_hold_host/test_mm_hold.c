#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "mt6785-mm-hold.h"

static u32 regs[0x400 / 4];
static u32 writes[8];
static int writes_n;
static int live_calls;
static int fail_live_at;
static int corrupt_after_write;
static int clear_status_after_write;
int test_poll_limit = 3;

u32 test_readl(const volatile void *addr)
{
	uintptr_t off = (uintptr_t)addr - (uintptr_t)regs;

	assert((off & 3) == 0 && off < sizeof(regs));
	return regs[off / 4];
}

void test_writel(u32 value, volatile void *addr)
{
	uintptr_t off = (uintptr_t)addr - (uintptr_t)regs;

	assert(off == 0x30c && writes_n < (int)(sizeof(writes) / sizeof(writes[0])));
	writes[writes_n++] = value;
	regs[off / 4] = value;
	if (corrupt_after_write == writes_n)
		regs[off / 4] &= ~BIT(2);
	if (clear_status_after_write == writes_n) {
		regs[0x160 / 4] = 0;
		regs[0x164 / 4] = 0;
	}
}

static int live_check(void *unused)
{
	(void)unused;
	live_calls++;
	return live_calls == fail_live_at ? -EIO : 0;
}

struct fixture {
	struct mt6785_mm_hold hold;
	void *spm;
};

static void reset(struct fixture *f, u32 ctl)
{
	memset(regs, 0, sizeof(regs));
	regs[0x30c / 4] = ctl;
	regs[0x160 / 4] = BIT(3) | BIT(15);
	regs[0x164 / 4] = BIT(3) | BIT(12);
	memset(f, 0, sizeof(*f));
	f->spm = regs;
	memset(writes, 0, sizeof(writes));
	writes_n = live_calls = fail_live_at = corrupt_after_write = 0;
	clear_status_after_write = 0;
	test_poll_limit = 3;
}

static int run(struct fixture *f)
{
	return mt6785_mm_hold_inherited(&f->hold, f->spm, live_check, NULL);
}

int main(void)
{
	struct fixture f;
	int rc, cases = 0;

	/* Already-requested DIS: two preserving writes, live checked before/after. */
	reset(&f, 0x8000000d);
	rc = run(&f);
	assert(rc == 0);
	assert(f.hold.phase == MT6785_MM_HOLD_HELD);
	assert(writes_n == 2 && writes[0] == 0x8000000d && writes[1] == 0x8000000d);
	assert(regs[0x30c / 4] == 0x8000000d);
	assert(live_calls == 2);
	assert(f.hold.ctl_before == 0x8000000d && f.hold.ctl_after == 0x8000000d);
	assert(f.hold.sta == (BIT(3) | BIT(15)) && f.hold.sta2 == (BIT(3) | BIT(12)));
	rc = run(&f);
	assert(rc == -EALREADY && writes_n == 2 && live_calls == 2);
	cases++;

	/* Invalid controls or non-ACKed status never reach the first write. */
	reset(&f, 0x9);
	assert(run(&f) == -EHOSTDOWN);
	assert(f.hold.phase == MT6785_MM_HOLD_IDLE && writes_n == 0 && live_calls == 1);
	cases++;
	reset(&f, 0xd);
	regs[0x160 / 4] = BIT(3);
	regs[0x164 / 4] = 0;
	assert(run(&f) == -EHOSTDOWN);
	assert(f.hold.phase == MT6785_MM_HOLD_IDLE && writes_n == 0);
	cases++;

	/* Failed clock ownership check never reaches SPM. */
	reset(&f, 0xd);
	fail_live_at = 1;
	assert(run(&f) == -EIO);
	assert(f.hold.phase == MT6785_MM_HOLD_IDLE && writes_n == 0 && live_calls == 1);
	cases++;

	/* Any error after a write is latched and never retried by this object. */
	reset(&f, 0xd);
	corrupt_after_write = 2;
	rc = run(&f);
	assert(rc == -EIO && f.hold.phase == MT6785_MM_HOLD_ERROR && f.hold.error == -EIO);
	assert(writes_n == 2 && live_calls == 1);
	regs[0x30c / 4] = 0xd;
	assert(run(&f) == -EIO && writes_n == 2 && live_calls == 1);
	cases++;

	reset(&f, 0xd);
	clear_status_after_write = 2;
	rc = run(&f);
	assert(rc == -ETIMEDOUT && f.hold.phase == MT6785_MM_HOLD_ERROR);
	assert(f.hold.error == -ETIMEDOUT && writes_n == 2);
	assert(run(&f) == -ETIMEDOUT && writes_n == 2);
	cases++;

	reset(&f, 0xd);
	fail_live_at = 2;
	rc = run(&f);
	assert(rc == -EIO && f.hold.phase == MT6785_MM_HOLD_ERROR);
	assert(f.hold.error == -EIO && writes_n == 2 && live_calls == 2);
	assert(run(&f) == -EIO && writes_n == 2 && live_calls == 2);
	cases++;

	/* Argument rejection does not mutate state or registers. */
	reset(&f, 0xd);
	assert(mt6785_mm_hold_inherited(NULL, f.spm, live_check, NULL) == -EINVAL);
	assert(mt6785_mm_hold_inherited(&f.hold, NULL, live_check, NULL) == -EINVAL);
	assert(mt6785_mm_hold_inherited(&f.hold, f.spm, NULL, NULL) == -EINVAL);
	assert(writes_n == 0 && live_calls == 0);
	cases++;

	printf("PASS mm_hold_host cases=%d writes=0x%08x/0x%08x phase=held\n",
	       cases, 0x8000000dU, 0x8000000dU);
	return 0;
}
