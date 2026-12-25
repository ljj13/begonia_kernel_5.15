// SPDX-License-Identifier: GPL-2.0-only
/* Host unit tests against the actual shared kernel/user evidence header. */
#include <stdio.h>
#include <string.h>
#include "begonia_android_diag_core.h"

static int failures;
#define CHECK(x) do { if (!(x)) { fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #x); failures++; } } while (0)

static void test_states(void)
{
	struct adiag_core c;
	struct adiag_milestone_track *t;

	adiag_core_init(&c);
	t = &c.track[ADIAG_M_SERVICEMANAGER];
	CHECK(t->status == ADIAG_UNKNOWN);
	CHECK(strcmp(adiag_state_name(t->status), "UNKNOWN") == 0);
	CHECK(adiag_core_exec(&c, ADIAG_M_SERVICEMANAGER, 123) == ADIAG_EXECUTED);
	CHECK(t->status == ADIAG_EXECUTED && t->executed == 1 && t->ready_evidence == 0);
	CHECK(strcmp(adiag_state_name(t->status), "EXECUTED") == 0);
	CHECK(strcmp(adiag_state_name(ADIAG_REGISTERED), "REGISTERED") == 0);
	CHECK(ADIAG_REGISTERED != ADIAG_EXECUTED && ADIAG_READY != ADIAG_REGISTERED);
	CHECK(adiag_core_exit(&c, ADIAG_M_SERVICEMANAGER, 999, 0) == 0);
	CHECK(t->status == ADIAG_EXECUTED);
	CHECK(adiag_core_exit(&c, ADIAG_M_SERVICEMANAGER, 123, 1) == 1);
	CHECK(t->status == ADIAG_EXITED && t->exited == 1 && t->exited_nonzero == 1);
	CHECK(t->ready_evidence == 0);
	CHECK(adiag_core_exit(&c, ADIAG_M_SERVICEMANAGER, 123, 1) == 0);
	CHECK(adiag_core_exec(&c, ADIAG_M_SERVICEMANAGER, 222) == ADIAG_EXECUTED);
	CHECK(t->exited == 1 && t->active_count == 1 && t->last_pid == 222);
	/* A same-PID re-exec replaces image without double-counting active PID. */
	CHECK(adiag_core_exec(&c, ADIAG_M_SERVICEMANAGER, 222) == ADIAG_EXECUTED);
	CHECK(t->executed == 3 && t->active_count == 1);
	CHECK(adiag_core_exit(&c, ADIAG_M_SERVICEMANAGER, 222, 0) == 1);
	CHECK(t->status == ADIAG_EXITED && t->active_count == 0);

	/* Exec-only is never positive readiness; only trusted hook does this. */
	CHECK(adiag_core_exec(&c, ADIAG_M_SELINUX_INIT, 1) == ADIAG_EXECUTED);
	CHECK(c.track[ADIAG_M_SELINUX_INIT].ready_evidence == 0);
	CHECK(adiag_core_selinux_ready(&c) == ADIAG_READY);
	CHECK(c.track[ADIAG_M_SELINUX_INIT].ready_evidence == 1);
	CHECK(adiag_core_exit(&c, ADIAG_M_SELINUX_INIT, 1, 0) == 1);
	CHECK(c.track[ADIAG_M_SELINUX_INIT].status == ADIAG_READY);
}

static void test_mounts_and_boundary(void)
{
	struct adiag_core c;
	struct adiag_milestone_track *t;

	adiag_core_init(&c);
	CHECK(adiag_core_mount_eligible(&c, 1, "init") == 1);
	CHECK(adiag_core_mount_eligible(&c, 100, "init") == 0);
	CHECK(adiag_core_mount_eligible(&c, 1, "vold") == 0);
	t = &c.track[ADIAG_M_FIRST_STAGE_MOUNT];
	CHECK(adiag_core_mount_result(&c, -13) == ADIAG_BLOCKED);
	CHECK(t->blocked_evidence == 1 && t->ready_evidence == 0 && t->last_ret == -13);
	/* Another mount succeeding does not erase an observed denial. */
	CHECK(adiag_core_mount_result(&c, 0) == ADIAG_BLOCKED);
	CHECK(t->ready_evidence == 1 && t->blocked_evidence == 1);
	adiag_core_init(&c);
	t = &c.track[ADIAG_M_FIRST_STAGE_MOUNT];
	CHECK(adiag_core_mount_result(&c, 0) == ADIAG_READY);
	CHECK(t->status == ADIAG_READY && t->last_ret == 0 && t->executed == 0);
	CHECK(adiag_core_exec(&c, ADIAG_M_SECOND_STAGE_INIT, 1) == ADIAG_EXECUTED);
	CHECK(adiag_core_mount_eligible(&c, 1, "init") == 0);
	CHECK(adiag_core_mount_result(&c, 0) == ADIAG_READY);
	adiag_core_init(&c);
	CHECK(adiag_core_selinux_ready(&c) == ADIAG_READY);
	CHECK(adiag_core_mount_eligible(&c, 1, "init") == 0);
	/* A negative mount alone never turns an unrelated service READY. */
	CHECK(c.track[ADIAG_M_SERVICEMANAGER].status == ADIAG_UNKNOWN);
	adiag_core_init(&c);
	CHECK(adiag_core_mount_result(&c, -1) == ADIAG_BLOCKED);
	CHECK(adiag_core_mount_result(&c, 0) == ADIAG_BLOCKED);
	CHECK(c.track[ADIAG_M_FIRST_STAGE_MOUNT].status == ADIAG_BLOCKED);
}

static void test_capacity(void)
{
	struct adiag_core c;
	struct adiag_milestone_track *t = &c.track[ADIAG_M_VOLD];
	int pid;

	adiag_core_init(&c);
	for (pid = 100; pid < 100 + ADIAG_ACTIVE_MAX + 1; pid++)
		CHECK(adiag_core_exec(&c, ADIAG_M_VOLD, pid) == ADIAG_EXECUTED);
	CHECK(t->active_count == ADIAG_ACTIVE_MAX);
	CHECK(t->capacity_evictions == 1 && c.tracking_overflows == 1);
	for (pid = 100; pid < 100 + ADIAG_ACTIVE_MAX; pid++)
		CHECK(adiag_core_exit(&c, ADIAG_M_VOLD, pid, 0) == 1);
	/* One live candidate was not trackable, so do not claim all EXITED. */
	CHECK(t->status == ADIAG_UNKNOWN && t->exited == ADIAG_ACTIVE_MAX);
	CHECK(strcmp(adiag_state_name(t->status), "UNKNOWN") == 0);
}

static void test_classifier_and_privacy(void)
{
	CHECK(adiag_classify_exec("/init", "init") == ADIAG_M_FIRST_STAGE_INIT);
	CHECK(adiag_classify_exec("/system/bin/init", "init") == ADIAG_M_SECOND_STAGE_INIT);
	CHECK(adiag_classify_exec("/system/bin/servicemanager", "servicemanager") == ADIAG_M_SERVICEMANAGER);
	CHECK(adiag_classify_exec("/system/bin/hwservicemanager", "hwservicemanager") == ADIAG_M_HWSERVICEMANAGER);
	CHECK(adiag_classify_exec("/system/bin/vold", "vold") == ADIAG_M_VOLD);
	CHECK(adiag_classify_exec("/system/bin/keystore2", "keystore2") == ADIAG_M_KEYSTORE2);
	CHECK(adiag_classify_exec("/system/bin/apexd", "apexd") == ADIAG_M_APEX);
	CHECK(adiag_classify_exec("/system/bin/app_process64", "zygote64") == ADIAG_M_ZYGOTE);
	CHECK(adiag_classify_exec("/system/bin/app_process64", "app_process64") == -1);
	CHECK(adiag_classify_exec("/system/bin/app_process64", "system_server") == ADIAG_M_SYSTEM_SERVER);
	CHECK(adiag_classify_exec("/system/bin/surfaceflinger", "surfaceflinger") == ADIAG_M_SURFACEFLINGER);
	CHECK(adiag_classify_exec("/system/bin/surfaceflinger", "renamed") == -1);
	CHECK(adiag_classify_exec("/vendor/bin/hw/android.hardware.security.keymaster-service-qti", "android.hardware") == ADIAG_M_KEYMASTER_HAL);
	CHECK(adiag_classify_exec("/vendor/bin/hw/android.hardware.security.keymaster-serviceevil", "x") == -1);
	CHECK(adiag_classify_exec("/system/bin/android.hardware.security.keymint-service-qti", "x") == -1);
	CHECK(adiag_classify_exec("/data/local/tmp/tool --token=SECRET", "tool") == -1);
	CHECK(adiag_classify_exec("/system/bin/echo", "sh") == -1);
	CHECK(strcmp(adiag_safe_comm("my secret task name"), "unclassified") == 0);
	CHECK(strcmp(adiag_safe_comm("system_server"), "system_server") == 0);
	CHECK(strcmp(adiag_safe_mount_type("/data/user/private"), "other") == 0);
	CHECK(strcmp(adiag_safe_mount_type("erofs"), "erofs") == 0);
	/* Every retained token is fixed, printable, and contains no whitespace. */
	for (unsigned int m = 0; m < ADIAG_M__COUNT; m++) {
		const char *tok = adiag_milestone_token(m);
		const char *comm = adiag_milestone_comm(m);
		CHECK(strstr(tok, " ") == NULL && strchr(tok, '\t') == NULL);
		CHECK(strchr(comm, ' ') == NULL && strchr(comm, '\t') == NULL);
		CHECK(strlen(comm) < 16);
	}
}

static void test_udc_policy(void)
{
	struct adiag_udc_snapshot s = { "a600000.dwc3", "diag-udc", ADIAG_UDC_UNKNOWN, 1 };

	/* udc-core's own udc_lock prevents same-driver double probe and exact-name
	 * busy. The policy here adds intent/reservation; it is NOT wired. */
	CHECK(adiag_udc_decide(ADIAG_UDC_DIAG_CONFIGFS, &s) == ADIAG_UDC_REJECT_NOT_RESERVED);
	s.udc = "diag-udc";
	CHECK(adiag_udc_decide(ADIAG_UDC_DIAG_CONFIGFS, &s) == ADIAG_UDC_ALLOW_DIAG_BIND);
	s.current_owner = ADIAG_UDC_ANDROID_GADGET;
	CHECK(adiag_udc_decide(ADIAG_UDC_DIAG_CONFIGFS, &s) == ADIAG_UDC_REJECT_OCCUPIED);
	CHECK(adiag_udc_decide(ADIAG_UDC_ANDROID_GADGET, &s) == ADIAG_UDC_REJECT_OCCUPIED);
	s.current_owner = ADIAG_UDC_ANDROID_UDC_DRIVER;
	CHECK(adiag_udc_decide(ADIAG_UDC_DIAG_CONFIGFS, &s) == ADIAG_UDC_REJECT_OCCUPIED);
	s.current_owner = ADIAG_UDC_UNKNOWN;
	s.configfs_udc_attr_empty = 0;
	CHECK(adiag_udc_decide(ADIAG_UDC_DIAG_CONFIGFS, &s) == ADIAG_UDC_REJECT_OCCUPIED);
	s.configfs_udc_attr_empty = 1;
	s.reserved_diag_udc = NULL;
	CHECK(adiag_udc_decide(ADIAG_UDC_DIAG_CONFIGFS, &s) == ADIAG_UDC_REJECT_NOT_RESERVED);
	s.reserved_diag_udc = "diag-udc";
	CHECK(adiag_udc_decide(ADIAG_UDC_UNKNOWN, &s) == ADIAG_UDC_NOOP);
	CHECK(adiag_udc_decide(ADIAG_UDC_ANDROID_UDC_DRIVER, &s) == ADIAG_UDC_NOOP);
	CHECK(adiag_udc_decide(ADIAG_UDC_DIAG_CONFIGFS, NULL) == ADIAG_UDC_REJECT_NOT_RESERVED);
}

int main(void)
{
	test_states();
	test_mounts_and_boundary();
	test_capacity();
	test_classifier_and_privacy();
	test_udc_policy();
	if (failures) {
		fprintf(stderr, "P6 core: %d failure(s)\n", failures);
		return 1;
	}
	puts("P6 core: all assertions passed (states, mount boundary, overflow, privacy, unwired UDC policy)");
	return 0;
}
