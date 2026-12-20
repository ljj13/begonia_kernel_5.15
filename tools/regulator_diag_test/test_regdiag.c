/* Host tests for begonia regulator late-cleanup diagnostics. */
#include <linux/begonia_regulator_diag.h>
#include <linux/regulator/driver.h>
#include <linux/printk.h>
#include <stdio.h>
#include <string.h>
#include <stdlib.h>

char rdt_log[65536];
size_t rdt_log_len;
static s64 fake_ms = 1000;
static int failures;

#define CHECK(x) do { \
	if (!(x)) { \
		printf("  FAIL %s:%d: %s\n", __FILE__, __LINE__, #x); \
		failures++; \
	} \
} while (0)

ktime_t ktime_get(void)
{
	return fake_ms;
}

int begonia_reg_diag_rdev_is_enabled(struct regulator_dev *rdev)
{
	if (!rdev)
		return 0;
	return rdev->use_count ? 1 : 0;
}

static void init_rdev(struct regulator_dev *r, const char *name,
		      unsigned int use_count, unsigned int always_on)
{
	static struct regulator_desc descs[16];
	static struct regulation_constraints cons[16];
	static int n;

	r->desc = &descs[n];
	descs[n].name = name;
	r->dev.of_node = NULL;
	cons[n].valid_ops_mask = 1;
	cons[n].always_on = always_on;
	cons[n].boot_on = 1;
	r->constraints = &cons[n];
	r->use_count = use_count;
	n++;
}

static bool log_has(const char *s)
{
	return strstr(rdt_log, s) != NULL;
}

int main(void)
{
	struct regulator_dev vs1, vs2, vcore, vpu, vproc2;
	struct begonia_regulator_diag_status st;
	bool audit = begonia_reg_diag_audit_mode();

	init_rdev(&vs1, "vs1", 0, 1);
	init_rdev(&vs2, "VS2", 1, 0);
	init_rdev(&vcore, "vcore", 0, 0);
	init_rdev(&vpu, "vpu", 0, 0);
	init_rdev(&vproc2, "vproc2", 0, 0);

	begonia_reg_diag_register(&vs1, 1);
	begonia_reg_diag_register(&vs2, 2);
	begonia_reg_diag_register(&vcore, 1);
	begonia_reg_diag_register(&vpu, 0);
	begonia_reg_diag_register(&vproc2, 4);
	begonia_reg_diag_init_scheduled(30000);
	begonia_reg_diag_get(&st);
	CHECK(st.registered == 5);
	CHECK(st.always_on == 1);
	CHECK(st.consumers == 8);
	CHECK(st.cleanup_pending == true);
	CHECK(st.cleanup_scheduled_ms == 31000);
	CHECK(log_has("REG00 regulator core initialized registered=5 always_on=1 consumers=8 uptime=1000 ms"));
	CHECK(log_has("REG01 late cleanup scheduled delay_ms=30000 uptime=1000 ms"));

	fake_ms = 31000;
	begonia_reg_diag_cleanup_enter();
	begonia_reg_diag_get(&st);
	CHECK(st.cleanup_started == true);
	CHECK(st.cleanup_pending == false);
	CHECK(st.cleanup_started_ms == 31000);
	CHECK(log_has("REG02 late cleanup entered registered=5 uptime=31000 ms"));

	/* always-on is skipped by core before examine; other candidates */
	begonia_reg_diag_skip(&vs1, "always_on");
	{
		bool skip = begonia_reg_diag_examine(&vs2, 1);
		CHECK(skip == audit);
		if (skip)
			begonia_reg_diag_skip(&vs2, "audit_mode");
	}
	{
		bool skip = begonia_reg_diag_examine(&vcore, 0);
		CHECK(skip == audit);
		if (!skip) {
			begonia_reg_diag_disable_requested(&vcore);
			begonia_reg_diag_disable_returned(&vcore, 0);
		}
	}
	CHECK(log_has("REG03 candidate examined name=VS2 use_count=1 enabled=1 constraints_valid=1 always_on=0 boot_on=1"));
	CHECK(log_has("REG04 disable requested name=vcore use_count=0") == !audit);
	CHECK(log_has("REG05 disable returned name=vcore rc=0") == !audit);

	fake_ms = 31500;
	begonia_reg_diag_cleanup_exit();
	begonia_reg_diag_get(&st);
	CHECK(st.cleanup_completed == true);
	CHECK(st.cleanup_completed_ms == 31500);
	if (audit) {
		CHECK(log_has("REG06 protected regulator skipped name=vs1 reason=always_on"));
		CHECK(log_has("REG06 protected regulator skipped name=VS2 reason=audit_mode"));
		CHECK(log_has("REG07 late cleanup completed candidates=2 skipped=2 disabled=0 failed=0 elapsed_ms=500 uptime=31500 ms"));
		CHECK(st.last_rc == 0);
	} else {
		CHECK(log_has("REG07 late cleanup completed candidates=2 skipped=1 disabled=1 failed=0 elapsed_ms=500 uptime=31500 ms"));
		CHECK(st.last_rc == 0);
		CHECK(strcmp(st.last_action, "cleanup completed") == 0);
	}

	/* snapshot: names case-insensitive, enabled derived from rdev state */
	CHECK(st.vs1_present && st.vs1_enabled == false);
	CHECK(st.vs2_present && st.vs2_enabled == true);
	CHECK(st.vcore_present && st.vcore_enabled == false);
	CHECK(st.enabled == 1);
	CHECK(strcmp(st.last_action, "cleanup completed") == 0);

	/* failed disable counter */
	begonia_reg_diag_cleanup_enter();
	begonia_reg_diag_disable_returned(&vpu, -22);
	begonia_reg_diag_cleanup_exit();
	begonia_reg_diag_get(&st);
	if (audit)
		CHECK(log_has("REG07 late cleanup completed candidates=0 skipped=0 disabled=0 failed=1"));
	else
		CHECK(log_has("REG07 late cleanup completed candidates=0 skipped=0 disabled=0 failed=1"));
	CHECK(st.last_rc == -22);

	printf("regulator_diag host (%s): %d checks, %d failures\n",
	       audit ? "audit" : "normal",
	       audit ? 33 : 33, failures);
	printf("%s\n", failures ? "REGTEST_FAIL" : "REGTEST_PASS");
	return failures ? 1 : 0;
}
