// SPDX-License-Identifier: GPL-2.0-only
static int switch_count, drift_at, sibling;

static int switch_with_drift(struct clk *c, struct clk *parent)
{
	int rc = clk_set_parent(c, parent);

	if (++switch_count == drift_at)
		parent->hz += 1000;
	return rc;
}

static int write_with_drift(struct regulator *r, int v, int hi)
{
	int rc = regulator_set_voltage(r, v, hi);

	if (sibling && !rc) {
		/* Both rails still satisfy the margin despite a lost vote. */
		assert(r == &rail[1]);
		rail[0].voltage += 6250;
		sibling = 0;
		check();
	}
	return rc;
}

#define clk_set_parent switch_with_drift
#define regulator_set_voltage write_with_drift
/* production callbacks */

int main(void)
{
	init(0, 1);
	drift_at = 2;
	assert(b43_target(&p, 2) == -EIO);
	verify(0);
	assert(switch_count == 4);

	init(0, 1);
	switch_count = 0;
	drift_at = 1;
	assert(b43_target(&p, 2) == -EIO && c->fault);
	assert(switch_count == 1 && mux.parent == &bridge && !d.lock.held);
	assert(pll.hz == 2000000000UL && rail[0].voltage == 1000000);

	init(1, 1);
	switch_count = drift_at = 0;
	sibling = 1;
	assert(b43_target(&p, 0) == -EIO && !switch_count && !sibling);
	verify(1);
	assert(syncs == 1);
	puts("PASS: PLL drift recovery, bridge drift quarantine, sibling drift resync");
	return 0;
}
