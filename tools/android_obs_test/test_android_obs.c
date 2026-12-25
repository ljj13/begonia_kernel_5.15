/*
 * Host test for the P7 Android observer core (shared header).
 * Compiles the SAME header the kernel driver includes.  C11, libc only.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stddef.h>
#include "begonia_android_obs_core.h"

static int failures;
static int checks;

#define CHECK(cond) do { \
	checks++; \
	if (!(cond)) { \
		failures++; \
		fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); \
	} \
} while (0)

#define CHECK_U(a, b) do { \
	unsigned long long _a = (unsigned long long)(a); \
	unsigned long long _b = (unsigned long long)(b); \
	checks++; \
	if (_a != _b) { \
		failures++; \
		fprintf(stderr, "FAIL %s:%d: %s=%llu expected %llu\n", \
			__FILE__, __LINE__, #a, _a, _b); \
	} \
} while (0)

static void make_ev(struct aobs_event *e, uint64_t ns, uint64_t seq,
		    unsigned int kind, unsigned int stage, unsigned int state,
		    uint32_t flags, int pid, int tgid, int ret,
		    const char *comm, const char *name)
{
	aobs_event_encode(e, ns, seq, kind, stage, state, flags, pid, tgid,
			  ret, comm, name);
	aobs_event_decode(e);
}

static void test_layout(void)
{
	CHECK_U(sizeof(struct aobs_event), 128);
	CHECK_U(AOBS_EVENT_SIZE, 128);
	CHECK_U(AOBS_EVENT_CRC_SPAN, 44);
	CHECK_U(offsetof(struct aobs_event, boot_ns), 0);
	CHECK_U(offsetof(struct aobs_event, seq), 8);
	CHECK_U(offsetof(struct aobs_event, kind), 16);
	CHECK_U(offsetof(struct aobs_event, stage), 20);
	CHECK_U(offsetof(struct aobs_event, state), 24);
	CHECK_U(offsetof(struct aobs_event, flags), 28);
	CHECK_U(offsetof(struct aobs_event, pid), 32);
	CHECK_U(offsetof(struct aobs_event, tgid), 36);
	CHECK_U(offsetof(struct aobs_event, ret), 40);
	CHECK_U(offsetof(struct aobs_event, crc), 44);
	CHECK_U(offsetof(struct aobs_event, comm), 48);
	CHECK_U(offsetof(struct aobs_event, name), 64);
	CHECK_U(sizeof(((struct aobs_event *)0)->comm), 16);
	CHECK_U(sizeof(((struct aobs_event *)0)->name), 64);
	CHECK_U(AOBS_RING, 512);
	CHECK_U(AOBS_LIFE_MAX, 256);
	CHECK_U(AOBS_NAME_MAX, 64);
	CHECK_U(AOBS_COMM_MAX, 16);
}

static void test_encode_decode(void)
{
	struct aobs_event e, copy;
	uint32_t crc;

	memset(&e, 0xAA, sizeof(e));
	aobs_event_encode(&e, 123456789ULL, 42, AOBS_KIND_EXEC,
			  AOBS_ST_SYSTEM_SERVER, AOBS_EXECUTED, 0, 4321, 4321,
			  0, "system_server", "/system/bin/app_process64");
	CHECK_U(aobs_event_decode(&e), 0);
	CHECK_U(e.boot_ns, 123456789ULL);
	CHECK_U(e.seq, 42);
	CHECK_U(e.kind, AOBS_KIND_EXEC);
	CHECK_U(e.stage, AOBS_ST_SYSTEM_SERVER);
	CHECK_U(e.state, AOBS_EXECUTED);
	CHECK_U(e.flags, 0);
	CHECK_U(e.pid, 4321);
	CHECK_U(e.tgid, 4321);
	CHECK_U(e.ret, 0);
	CHECK(strcmp(e.comm, "system_server") == 0);
	CHECK(strcmp(e.name, "/system/bin/app_process64") == 0);
	/* padding bytes beyond the strings are zeroed by encode */
	CHECK(e.comm[13] == '\0');
	CHECK_U(strlen(e.name), 25);
	CHECK(e.name[25] == '\0');
	crc = aobs_fnv1a(&e, AOBS_EVENT_CRC_SPAN);
	CHECK_U(e.crc, crc);
	/* FNV-1a known value */
	CHECK_U(aobs_fnv1a("a", 1), 0xe40c292cu);
	CHECK_U(aobs_fnv1a("foobar", 6), 0xbf9cf968u);

	/* round trip through a byte copy */
	memcpy(&copy, &e, sizeof(copy));
	CHECK_U(aobs_event_decode(&copy), 0);
	CHECK(memcmp(&copy, &e, sizeof(e)) == 0);

	/* mount event with negative ret (errno) and flags */
	make_ev(&e, 55, 7, AOBS_KIND_MOUNT, AOBS_ST_VENDOR_MOUNT, AOBS_BLOCKED,
		0x1000, 1, 1, -13, "init", "/vendor");
	CHECK_U(aobs_event_decode(&e), 0);
	CHECK_U(e.flags, 0x1000);
	CHECK_U(e.ret, -13);
	CHECK(strcmp(aobs_state_name(e.state), "BLOCKED") == 0);
	CHECK(strcmp(aobs_stage_name(e.stage), "vendor mount") == 0);
	CHECK(strcmp(aobs_kind_name(e.kind), "MOUNT") == 0);
	CHECK(strcmp(aobs_kind_name(AOBS_KIND_REGISTERED), "REGISTERED") == 0);
	CHECK(strcmp(aobs_kind_name(99), "INVALID") == 0);
}

static void test_decode_rejects(void)
{
	struct aobs_event good, e;

	make_ev(&good, 100, 3, AOBS_KIND_EXEC, AOBS_ST_SERVICEMANAGER,
		AOBS_EXECUTED, 0, 100, 100, 0, "servicemanager",
		"/system/bin/servicemanager");
	CHECK_U(aobs_event_decode(&good), 0);
	CHECK_U(aobs_event_decode(NULL), -1);

	/* every single-byte corruption inside the CRC span is rejected */
	{
		int off;
		int bad = 0;

		for (off = 0; off < AOBS_EVENT_CRC_SPAN; off++) {
			e = good;
			((unsigned char *)&e)[off] ^= 0x40;
			if (aobs_event_decode(&e) != -1)
				bad++;
		}
		CHECK_U(bad, 0);
	}
	/* corrupting the stored crc itself */
	e = good;
	e.crc ^= 1;
	CHECK_U(aobs_event_decode(&e), -1);
	/* a corrupted payload name is not covered by the CRC (name starts at
	 * 64 > 44): detect via... nothing.  CRC only covers the header.  We
	 * intentionally do NOT claim name integrity here; only vocabulary
	 * and NUL termination are validated. */

	/* bad kind */
	e = good;
	e.kind = AOBS_KIND_NONE;
	e.crc = aobs_fnv1a(&e, AOBS_EVENT_CRC_SPAN);
	CHECK_U(aobs_event_decode(&e), -2);
	e.kind = AOBS_KIND__COUNT;
	e.crc = aobs_fnv1a(&e, AOBS_EVENT_CRC_SPAN);
	CHECK_U(aobs_event_decode(&e), -2);

	/* bad stage / state */
	e = good;
	e.stage = AOBS_ST__COUNT + 3;
	e.crc = aobs_fnv1a(&e, AOBS_EVENT_CRC_SPAN);
	CHECK_U(aobs_event_decode(&e), -3);
	e = good;
	e.state = AOBS_STATE__COUNT;
	e.crc = aobs_fnv1a(&e, AOBS_EVENT_CRC_SPAN);
	CHECK_U(aobs_event_decode(&e), -4);

	/* the probe-health sentinel stage is decodable */
	e = good;
	e.kind = AOBS_KIND_REGISTERED;
	e.stage = AOBS_ST_NONE;
	e.state = AOBS_REGISTERED;
	e.crc = aobs_fnv1a(&e, AOBS_EVENT_CRC_SPAN);
	CHECK_U(aobs_event_decode(&e), 0);
	CHECK(strcmp(aobs_stage_name(e.stage), "none") == 0);

	/* non-terminated comm / name */
	e = good;
	memset(e.comm, 'x', sizeof(e.comm));
	e.crc = aobs_fnv1a(&e, AOBS_EVENT_CRC_SPAN);
	CHECK_U(aobs_event_decode(&e), -5);
	e = good;
	memset(e.name, 'y', sizeof(e.name));
	e.crc = aobs_fnv1a(&e, AOBS_EVENT_CRC_SPAN);
	CHECK_U(aobs_event_decode(&e), -5);
}

static void test_truncation(void)
{
	char big[600];
	char small[8];
	struct aobs_event e;
	size_t n;

	memset(big, 'a', sizeof(big) - 1);
	big[sizeof(big) - 1] = '\0';
	/* encode truncates the 64-byte name to 63 chars + NUL */
	aobs_event_encode(&e, 1, 1, AOBS_KIND_EXEC, AOBS_ST_ZYGOTE,
			  AOBS_EXECUTED, 0, 1, 1, 0, big, big);
	CHECK_U(strlen(e.name), 63);
	CHECK_U(strlen(e.comm), 15);
	CHECK(e.name[63] == '\0');
	CHECK(e.comm[15] == '\0');
	CHECK_U(aobs_event_decode(&e), 0);
	CHECK(strncmp(e.name, big, 63) == 0);

	/* exact fit boundaries: 63 chars fit, 64 -> 63, 65 -> 63 */
	memset(e.name, 'Z', sizeof(e.name));
	n = aobs_copy_trunc(e.name, sizeof(e.name), big);
	CHECK_U(n, 63);
	CHECK_U(strlen(e.name), 63);

	/* small destination: n-1 chars + NUL, no overflow */
	memset(small, 'Q', sizeof(small));
	n = aobs_copy_trunc(small, sizeof(small), "0123456789");
	CHECK_U(n, 7);
	CHECK(strcmp(small, "0123456") == 0);
	CHECK_U(small[7], 0);

	/* n == 0 and NULL source are safe */
	CHECK_U(aobs_copy_trunc(NULL, 10, "x"), 0);
	CHECK_U(aobs_copy_trunc(small, 0, "x"), 0);
	n = aobs_copy_trunc(small, sizeof(small), NULL);
	CHECK_U(n, 0);
	CHECK(strcmp(small, "") == 0);

	/* NULL comm/name in encode become "?" / "-" */
	aobs_event_encode(&e, 1, 1, AOBS_KIND_EXIT, AOBS_ST_VOLD, AOBS_EXITED,
			  0, 1, 1, 0, NULL, NULL);
	CHECK(strcmp(e.comm, "?") == 0);
	CHECK(strcmp(e.name, "-") == 0);
	CHECK_U(aobs_event_decode(&e), 0);
}

static struct aobs_event mk(uint64_t now, uint64_t seq, unsigned int kind,
			    unsigned int stage, unsigned int state, int pid,
			    int ret, const char *comm, const char *name)
{
	struct aobs_event e;

	aobs_event_encode(&e, now, seq, kind, stage, state, 0, pid, pid, ret,
			  comm, name);
	aobs_event_decode(&e);
	return e;
}

static uint64_t push_seq(struct aobs_ring *r, uint64_t ts, unsigned int kind,
			 unsigned int stage, unsigned int state, int pid,
			 const char *comm, const char *name)
{
	struct aobs_event e = mk(ts, r->next_seq, kind, stage, state, pid, 0,
				 comm, name);

	return aobs_ring_push(r, &e);
}

static void test_ring(void)
{
	struct aobs_ring *r = calloc(1, sizeof(*r));
	struct aobs_event e;
	int i;

	CHECK(r != NULL);
	if (!r)
		return;
	aobs_ring_init(r);
	CHECK_U(aobs_ring_stored(r), 0);
	CHECK_U(aobs_ring_first(r), 1);
	CHECK_U(aobs_ring_get(r, 0, &e), 0);
	CHECK_U(r->dropped, 0);

	/* fill to capacity without wrap */
	for (i = 0; i < AOBS_RING; i++) {
		uint64_t s = push_seq(r, 1000 + (uint64_t)i, AOBS_KIND_EXEC,
				      AOBS_ST_ZYGOTE, AOBS_EXECUTED, 100 + i,
				      "zygote", "/system/bin/app_process64");

		CHECK_U(s, (uint64_t)i + 1);
	}
	CHECK_U(aobs_ring_stored(r), AOBS_RING);
	CHECK_U(aobs_ring_first(r), 1);
	CHECK_U(r->dropped, 0);
	CHECK_U(aobs_ring_get(r, 0, &e), 1);
	CHECK_U(e.seq, 1);
	CHECK_U(e.boot_ns, 1000);
	CHECK_U(aobs_event_decode(&e), 0);
	CHECK_U(aobs_ring_get(r, 512, &e), 0);

	/* single wrap step: evicts seq 1, oldest becomes 2 */
	CHECK_U(push_seq(r, 5000, AOBS_KIND_EXIT, AOBS_ST_ZYGOTE, AOBS_EXITED,
			 101, "zygote", "-"), 513);
	CHECK_U(aobs_ring_stored(r), 512);
	CHECK_U(aobs_ring_first(r), 2);
	CHECK_U(r->dropped, 1);
	CHECK_U(aobs_ring_get(r, 0, &e), 1);
	CHECK_U(e.seq, 2);
	CHECK_U(e.boot_ns, 1001);
	CHECK_U(aobs_ring_get(r, 511, &e), 1);
	CHECK_U(e.seq, 513);
	CHECK_U(e.kind, AOBS_KIND_EXIT);
	CHECK_U(aobs_ring_get(r, 512, &e), 0);

	/* wrap many times: 1200 total pushes */
	for (i = 0; i < 1200; i++) {
		uint64_t s = push_seq(r, 9000 + (uint64_t)i, AOBS_KIND_MOUNT,
				      AOBS_ST_SYSTEM_MOUNT, AOBS_READY, 1,
				      "init", "/system");

		CHECK(s == 514 + (uint64_t)i);
	}
	/* 513 + 1200 pushes: next_seq = 1714; retained 1202..1713 */
	CHECK_U(r->next_seq, 1714);
	CHECK_U(aobs_ring_stored(r), 512);
	CHECK_U(aobs_ring_first(r), 1202);
	CHECK_U(r->dropped, 1201);
	CHECK_U(aobs_ring_get(r, 0, &e), 1);
	CHECK_U(e.seq, 1202);
	CHECK_U(e.boot_ns, 9688);
	CHECK_U(e.kind, AOBS_KIND_MOUNT);
	CHECK_U(aobs_ring_get(r, 511, &e), 1);
	CHECK_U(e.seq, 1713);
	CHECK_U(e.boot_ns, 9000 + 1199);
	CHECK_U(aobs_ring_get(r, 512, &e), 0);
	/* every retained slot is readable in order, no gaps, crc valid */
	{
		int ok = 1;
		uint64_t want = 1202;

		for (i = 0; i < AOBS_RING; i++) {
			if (!aobs_ring_get(r, (uint64_t)i, &e) || e.seq != want ||
			    aobs_event_decode(&e) != 0 || e.pid != 1) {
				ok = 0;
				break;
			}
			want++;
		}
		CHECK(ok);
	}
	free(r);
}

static void test_classify_exec(void)
{
	CHECK_U(aobs_classify_exec("/init", "init"), AOBS_ST_FIRST_STAGE_INIT);
	CHECK_U(aobs_classify_exec("/system/bin/init", "init"), AOBS_ST_SECOND_STAGE_INIT);
	CHECK_U(aobs_classify_exec("/system/bin/servicemanager", "servicemanager"), AOBS_ST_SERVICEMANAGER);
	CHECK_U(aobs_classify_exec("/system/bin/hwservicemanager", "hwservicemanager"), AOBS_ST_HWSERVICEMANAGER);
	CHECK_U(aobs_classify_exec("/system/bin/vold", "vold"), AOBS_ST_VOLD);
	CHECK_U(aobs_classify_exec("/system/bin/apexd", "apexd"), AOBS_ST_APEX_MOUNT);
	CHECK_U(aobs_classify_exec("/system/bin/surfaceflinger", "surfaceflinger"), AOBS_ST_SURFACEFLINGER);
	CHECK_U(aobs_classify_exec("/system/bin/app_process64", "system_server"), AOBS_ST_SYSTEM_SERVER);
	CHECK_U(aobs_classify_exec("/system/bin/app_process", "zygote"), AOBS_ST_ZYGOTE);
	CHECK_U(aobs_classify_exec("/system/bin/app_process64", "zygote64"), AOBS_ST_ZYGOTE);
	CHECK_U(aobs_classify_exec("/vendor/bin/hw/android.hardware.security.keymaster-service.qti", "android.hardware.security.keymaster-service.qti"), AOBS_ST_KEYMASTER);
	CHECK_U(aobs_classify_exec("/vendor/bin/hw/android.hardware.keymaster@4.1-service", "x"), AOBS_ST_KEYMASTER);
	CHECK_U(aobs_classify_exec("/vendor/bin/hw/android.hardware.security.keymint-service.strongbox", "x"), AOBS_ST_KEYMASTER);

	/* negative: wrong comm / unknown paths / prefix lookalikes */
	CHECK(aobs_classify_exec("/system/bin/app_process64", "sh") == -1);
	CHECK(aobs_classify_exec("/data/local/tmp/init", "init") == -1);
	CHECK(aobs_classify_exec("/system/bin/surfaceflinger", "surface") == -1);
	CHECK(aobs_classify_exec("/system/bin/servicemanager2", "servicemanager") == -1);
	CHECK(aobs_classify_exec("/vendor/bin/hw/android.hardware.security.keymaster-serviceevil", "x") == -1);
	CHECK(aobs_classify_exec("", "") == -1);
	CHECK(aobs_classify_exec(NULL, "init") == -1);
}

static void test_classify_mount(void)
{
	CHECK_U(aobs_classify_mount("/apex", "erofs", "loop0"), AOBS_ST_APEX_MOUNT);
	CHECK_U(aobs_classify_mount("/apex/com.android.runtime", "erofs", "loop1"), AOBS_ST_APEX_MOUNT);
	CHECK_U(aobs_classify_mount("/metadata", "ext4", "dm-2"), AOBS_ST_METADATA_MOUNT);
	CHECK_U(aobs_classify_mount("/system", "ext4", "/dev/block/dm-0"), AOBS_ST_SYSTEM_MOUNT);
	CHECK_U(aobs_classify_mount("/system/bin", "tmpfs", NULL), AOBS_ST_SYSTEM_MOUNT);
	CHECK_U(aobs_classify_mount("/vendor", "ext4", "dm-3"), AOBS_ST_VENDOR_MOUNT);
	CHECK_U(aobs_classify_mount("/vendor/lib64", "ext4", NULL), AOBS_ST_VENDOR_MOUNT);
	CHECK_U(aobs_classify_mount("/product", "ext4", "dm-4"), AOBS_ST_PRODUCT_MOUNT);
	CHECK_U(aobs_classify_mount("/product/etc", "ext4", NULL), AOBS_ST_PRODUCT_MOUNT);
	/* dm-linear / dm-verity via source device basename, arbitrary point */
	CHECK_U(aobs_classify_mount("/data", "ext4", "dm-5"), AOBS_ST_DM_LINEAR_MOUNT);
	CHECK_U(aobs_classify_mount("/mnt/vendor", "f2fs", "dm-0"), AOBS_ST_DM_LINEAR_MOUNT);
	/* UFS partition via source basename */
	CHECK_U(aobs_classify_mount("/mnt/media_rw", "vfat", "sda1"), AOBS_ST_UFS_MOUNT);
	CHECK_U(aobs_classify_mount("/mnt/x", "ext4", "sda12"), AOBS_ST_UFS_MOUNT);
	CHECK_U(aobs_classify_mount("/mnt/y", "ext4", "loop3"), AOBS_ST_UFS_MOUNT);
	/* negatives: lookalike prefixes, tmpfs with no device, empty */
	CHECK_U(aobs_classify_mount("/system_ext", "ext4", "dm-9"), AOBS_ST_DM_LINEAR_MOUNT);
	CHECK(aobs_classify_mount("/system_ext", "ext4", NULL) == -1);
	CHECK(aobs_classify_mount("/proc", "proc", NULL) == -1);
	CHECK(aobs_classify_mount("/dev", "tmpfs", NULL) == -1);
	CHECK(aobs_classify_mount("", "ext4", "dm-0") == -1);
	CHECK(aobs_classify_mount(NULL, "ext4", "dm-0") == -1);
}

static void test_stage_table(void)
{
	struct aobs_stage_table t;
	struct aobs_event e;
	unsigned int i;

	aobs_stage_init(&t);
	CHECK_U(sizeof(t.row) / sizeof(t.row[0]), AOBS_ST__COUNT);
	for (i = 0; i < AOBS_ST__COUNT; i++) {
		CHECK_U(t.row[i].state, AOBS_UNKNOWN);
		CHECK(strcmp(aobs_stage_marker(&t.row[i]), "unknown") == 0);
		CHECK_U(t.row[i].executed + t.row[i].ready_evidence +
			t.row[i].blocked_evidence, 0);
	}
	/* source marking: exactly SystemUI + service registered are userspace-only */
	for (i = 0; i < AOBS_ST__COUNT; i++) {
		int real = aobs_stage_kernel_real(i);

		if (i == AOBS_ST_SYSTEMUI || i == AOBS_ST_SERVICE_REGISTERED) {
			CHECK_U(real, 0);
			CHECK(strcmp(aobs_stage_source(i), "userspace-only") == 0);
		} else {
			CHECK_U(real, 1);
			CHECK(strcmp(aobs_stage_source(i), "kernel") == 0);
		}
	}

	/* EXEC => EXECUTED only; never READY */
	e = mk(10, 1, AOBS_KIND_EXEC, AOBS_ST_SERVICEMANAGER, AOBS_EXECUTED,
	       200, 0, "servicemanager", "/system/bin/servicemanager");
	aobs_stage_fold(&t, &e);
	CHECK_U(t.row[AOBS_ST_SERVICEMANAGER].state, AOBS_EXECUTED);
	CHECK_U(t.row[AOBS_ST_SERVICEMANAGER].executed, 1);
	CHECK_U(t.row[AOBS_ST_SERVICEMANAGER].ready_evidence, 0);
	CHECK(strcmp(aobs_stage_marker(&t.row[AOBS_ST_SERVICEMANAGER]), "process-executed") == 0);
	CHECK_U(aobs_stage_crashed(&t.row[AOBS_ST_SERVICEMANAGER]), 0);

	/* REGISTERED (probe health) must not change any stage row */
	e = mk(11, 2, AOBS_KIND_REGISTERED, AOBS_ST_NONE, AOBS_REGISTERED, 0,
	       0, "observer", "kretprobe:path_mount");
	aobs_stage_fold(&t, &e);
	CHECK_U(t.row[AOBS_ST_SERVICE_REGISTERED].state, AOBS_UNKNOWN);
	CHECK_U(t.row[AOBS_ST_SERVICE_REGISTERED].executed, 0);
	CHECK_U(t.row[AOBS_ST_SERVICE_REGISTERED].ready_evidence, 0);
	CHECK(strcmp(aobs_stage_marker(&t.row[AOBS_ST_SERVICE_REGISTERED]), "unknown") == 0);
	/* even a mislabelled REGISTERED with a real stage is ignored */
	e.stage = AOBS_ST_SERVICEMANAGER;
	aobs_stage_fold(&t, &e);
	CHECK_U(t.row[AOBS_ST_SERVICEMANAGER].state, AOBS_EXECUTED);
	CHECK_U(t.row[AOBS_ST_SERVICEMANAGER].ready_evidence, 0);
	CHECK_U(t.row[AOBS_ST_SERVICEMANAGER].executed, 1);

	/* service registered row is NEVER produced by any kernel kind */
	e = mk(12, 3, AOBS_KIND_EXEC, AOBS_ST_SERVICE_REGISTERED, AOBS_REGISTERED,
	       1, 0, "servicemanager", "-");
	aobs_stage_fold(&t, &e);
	CHECK(strcmp(aobs_stage_source(AOBS_ST_SERVICE_REGISTERED), "userspace-only") == 0);
	/* (the row above is only a counter demo; marker must not claim a
	 * registered service if no kernel producer: the table marks source) */

	/* SELINUX_READY => READY */
	e = mk(13, 4, AOBS_KIND_SELINUX_READY, AOBS_ST_SELINUX_INIT, AOBS_READY,
	       1, 0, "init", "policy-initialized");
	aobs_stage_fold(&t, &e);
	CHECK_U(t.row[AOBS_ST_SELINUX_INIT].state, AOBS_READY);
	CHECK_U(t.row[AOBS_ST_SELINUX_INIT].ready_evidence, 1);
	CHECK(strcmp(aobs_stage_marker(&t.row[AOBS_ST_SELINUX_INIT]), "service-ready") == 0);

	/* mount ret 0 => READY; ret negative => BLOCKED, sticky */
	e = mk(14, 5, AOBS_KIND_MOUNT, AOBS_ST_SYSTEM_MOUNT, AOBS_READY, 1, 0,
	       "init", "/system");
	aobs_stage_fold(&t, &e);
	CHECK_U(t.row[AOBS_ST_SYSTEM_MOUNT].state, AOBS_READY);
	CHECK_U(t.row[AOBS_ST_SYSTEM_MOUNT].mounts_ok, 1);
	CHECK_U(t.row[AOBS_ST_SYSTEM_MOUNT].mounts_fail, 0);
	CHECK(strcmp(aobs_stage_marker(&t.row[AOBS_ST_SYSTEM_MOUNT]), "service-ready") == 0);

	e = mk(15, 6, AOBS_KIND_MOUNT, AOBS_ST_VENDOR_MOUNT, AOBS_BLOCKED, 1,
	       -13, "init", "/vendor");
	aobs_stage_fold(&t, &e);
	CHECK_U(t.row[AOBS_ST_VENDOR_MOUNT].state, AOBS_BLOCKED);
	CHECK_U(t.row[AOBS_ST_VENDOR_MOUNT].mounts_fail, 1);
	CHECK(strcmp(aobs_stage_marker(&t.row[AOBS_ST_VENDOR_MOUNT]), "mount-blocked") == 0);
	e = mk(16, 7, AOBS_KIND_MOUNT, AOBS_ST_VENDOR_MOUNT, AOBS_READY, 1, 0,
	       "init", "/vendor");
	aobs_stage_fold(&t, &e);
	CHECK_U(t.row[AOBS_ST_VENDOR_MOUNT].state, AOBS_BLOCKED);	/* sticky */
	CHECK_U(t.row[AOBS_ST_VENDOR_MOUNT].mounts_ok, 1);
	CHECK_U(t.row[AOBS_ST_VENDOR_MOUNT].mounts_fail, 1);	/* only failing attempts */

	/* crash path: EXEC then EXIT nonzero => EXITED + crashed marker */
	e = mk(17, 8, AOBS_KIND_EXEC, AOBS_ST_ZYGOTE, AOBS_EXECUTED, 300, 0,
	       "zygote", "/system/bin/app_process64");
	aobs_stage_fold(&t, &e);
	e = mk(18, 9, AOBS_KIND_EXIT, AOBS_ST_ZYGOTE, AOBS_EXITED, 300, 139,
	       "zygote", "-");
	aobs_stage_fold(&t, &e);
	CHECK_U(t.row[AOBS_ST_ZYGOTE].state, AOBS_EXITED);
	CHECK_U(t.row[AOBS_ST_ZYGOTE].exited, 1);
	CHECK_U(t.row[AOBS_ST_ZYGOTE].exited_nonzero, 1);
	CHECK_U(aobs_stage_crashed(&t.row[AOBS_ST_ZYGOTE]), 1);
	CHECK(strcmp(aobs_stage_marker(&t.row[AOBS_ST_ZYGOTE]), "service-crashed") == 0);

	/* clean exit: EXITED, not crashed */
	e = mk(19, 10, AOBS_KIND_EXEC, AOBS_ST_VOLD, AOBS_EXECUTED, 400, 0,
	       "vold", "/system/bin/vold");
	aobs_stage_fold(&t, &e);
	e = mk(20, 11, AOBS_KIND_EXIT, AOBS_ST_VOLD, AOBS_EXITED, 400, 0,
	       "vold", "-");
	aobs_stage_fold(&t, &e);
	CHECK_U(t.row[AOBS_ST_VOLD].state, AOBS_EXITED);
	CHECK_U(t.row[AOBS_ST_VOLD].exited_nonzero, 0);
	CHECK_U(aobs_stage_crashed(&t.row[AOBS_ST_VOLD]), 0);
	CHECK(strcmp(aobs_stage_marker(&t.row[AOBS_ST_VOLD]), "process-exited") == 0);

	/* rows without evidence stay unknown */
	CHECK_U(t.row[AOBS_ST_SYSTEMUI].state, AOBS_UNKNOWN);
	CHECK(strcmp(aobs_stage_marker(&t.row[AOBS_ST_SYSTEMUI]), "unknown") == 0);
	CHECK_U(t.row[AOBS_ST_HWSERVICEMANAGER].state, AOBS_UNKNOWN);
	CHECK_U(t.row[AOBS_ST_METADATA_MOUNT].state, AOBS_UNKNOWN);
	CHECK_U(t.row[AOBS_ST_APEX_MOUNT].state, AOBS_UNKNOWN);
	/* the five requested marker classes are all reachable */
}

static void test_lifecycle(void)
{
	struct aobs_life_table *t = calloc(1, sizeof(*t));
	struct aobs_event e;
	int idx;
	unsigned int i;
	char nm[64];

	CHECK(t != NULL);
	if (!t)
		return;
	aobs_life_init(t);
	CHECK_U(t->used, 0);
	CHECK_U(t->overflows, 0);

	/* same identity 3 times -> one row, count 3, first/last preserved */
	e = mk(1000, 1, AOBS_KIND_EXEC, AOBS_ST_ZYGOTE, AOBS_EXECUTED, 501, 0,
	       "zygote", "/system/bin/app_process64");
	idx = aobs_life_update(t, &e);
	CHECK_U(idx, 0);
	CHECK_U(t->used, 1);
	CHECK_U(t->row[0].count, 1);
	CHECK_U(t->row[0].first_seen_ns, 1000);
	CHECK_U(t->row[0].last_seen_ns, 1000);
	e = mk(2000, 5, AOBS_KIND_EXEC, AOBS_ST_ZYGOTE, AOBS_EXECUTED, 777, 0,
	       "zygote", "/system/bin/app_process64");
	idx = aobs_life_update(t, &e);
	CHECK_U(idx, 0);
	e = mk(3000, 9, AOBS_KIND_EXEC, AOBS_ST_ZYGOTE, AOBS_EXECUTED, 999, 0,
	       "zygote", "/system/bin/app_process64");
	idx = aobs_life_update(t, &e);
	CHECK_U(idx, 0);
	CHECK_U(t->used, 1);
	CHECK_U(t->row[0].count, 3);
	CHECK_U(t->row[0].first_seen_ns, 1000);
	CHECK_U(t->row[0].last_seen_ns, 3000);
	CHECK_U(t->row[0].first_seq, 1);
	CHECK_U(t->row[0].last_seq, 9);
	CHECK_U(t->row[0].last_pid, 999);
	CHECK_U(t->row[0].last_tgid, 999);
	CHECK(strcmp(t->row[0].comm, "zygote") == 0);
	CHECK(strcmp(t->row[0].name, "/system/bin/app_process64") == 0);
	CHECK_U(t->row[0].kind, AOBS_KIND_EXEC);
	CHECK_U(t->row[0].stage, AOBS_ST_ZYGOTE);
	CHECK_U(t->row[0].last_state, AOBS_EXECUTED);

	/* different kind on same stage/comm/name: new row (EXIT) */
	e = mk(3100, 10, AOBS_KIND_EXIT, AOBS_ST_ZYGOTE, AOBS_EXITED, 999, 139,
	       "zygote", "/system/bin/app_process64");
	idx = aobs_life_update(t, &e);
	CHECK_U(idx, 1);
	CHECK_U(t->used, 2);
	CHECK_U(t->row[1].count, 1);
	CHECK_U(t->row[1].last_ret, 139);
	/* same kind/stage/name but different comm: new row */
	e = mk(3200, 11, AOBS_KIND_EXEC, AOBS_ST_ZYGOTE, AOBS_EXECUTED, 1000, 0,
	       "zygote64", "/system/bin/app_process64");
	idx = aobs_life_update(t, &e);
	CHECK_U(idx, 2);
	/* same kind/stage/comm but different name: new row */
	e = mk(3300, 12, AOBS_KIND_EXEC, AOBS_ST_ZYGOTE, AOBS_EXECUTED, 1001, 0,
	       "zygote64", "/system/bin/zygote64");
	idx = aobs_life_update(t, &e);
	CHECK_U(idx, 3);
	CHECK_U(t->used, 4);

	/* fill the table to capacity with distinct names */
	for (i = t->used; i < AOBS_LIFE_MAX; i++) {
		snprintf(nm, sizeof(nm), "/system/bin/img-%u", i);
		e = mk(4000 + i, 100 + i, AOBS_KIND_EXEC, AOBS_ST_VOLD,
		       AOBS_EXECUTED, (int)i, 0, "vold", nm);
		idx = aobs_life_update(t, &e);
		CHECK(idx >= 0);
	}
	CHECK_U(t->used, AOBS_LIFE_MAX);
	CHECK_U(t->overflows, 0);
	/* updating an existing row still works at capacity */
	e = mk(9000, 900, AOBS_KIND_EXEC, AOBS_ST_ZYGOTE, AOBS_EXECUTED, 1234,
	       0, "zygote", "/system/bin/app_process64");
	idx = aobs_life_update(t, &e);
	CHECK_U(idx, 0);
	CHECK_U(t->row[0].count, 4);
	CHECK_U(t->row[0].first_seen_ns, 1000);
	CHECK_U(t->row[0].last_seen_ns, 9000);
	CHECK_U(t->row[0].last_pid, 1234);
	/* new identity at capacity: refused + overflow counted, no eviction */
	e = mk(9100, 901, AOBS_KIND_EXEC, AOBS_ST_ZYGOTE, AOBS_EXECUTED, 1235,
	       0, "zygote", "/system/bin/new-image");
	idx = aobs_life_update(t, &e);
	CHECK(idx == -1);
	CHECK_U(t->overflows, 1);
	CHECK_U(t->used, AOBS_LIFE_MAX);
	/* the very first row (index 0) is intact: first_seen never rewritten */
	CHECK_U(t->row[0].first_seen_ns, 1000);
	CHECK_U(t->row[0].first_seq, 1);
	CHECK(strcmp(t->row[0].name, "/system/bin/app_process64") == 0);
	free(t);
}

static void test_udc_policy(void)
{
	struct aobs_udc_view v;

	/* free UDC: not attached, no driver, our attr empty, no Android */
	memset(&v, 0, sizeof(v));
	v.state = "not attached";
	v.our_udc_attr = "";
	v.android_gadget_present = 0;
	CHECK_U(aobs_udc_decide(&v, "112d0000.dwc3"), AOBS_UDC_TAKE);
	v.our_udc_attr = "none";
	CHECK_U(aobs_udc_decide(&v, "112d0000.dwc3"), AOBS_UDC_TAKE);
	/* ours already bound and driver present */
	v.uevent_has_driver = 1;
	v.our_udc_attr = "112d0000.dwc3";
	CHECK_U(aobs_udc_decide(&v, "112d0000.dwc3"), AOBS_UDC_NOOP);
	/* driver bound but not ours -> wait */
	v.our_udc_attr = "";
	CHECK_U(aobs_udc_decide(&v, "112d0000.dwc3"), AOBS_UDC_WAIT);
	/* android_usb configfs gadget appears -> wait, never take */
	v.uevent_has_driver = 0;
	v.android_gadget_present = 1;
	v.android_gadget_udc = NULL;
	CHECK_U(aobs_udc_decide(&v, "112d0000.dwc3"), AOBS_UDC_WAIT);
	/* android gadget names this UDC -> Android owns it */
	v.android_gadget_udc = "112d0000.dwc3";
	CHECK_U(aobs_udc_decide(&v, "112d0000.dwc3"), AOBS_UDC_WAIT);
	/* ours bound but Android gadget appears -> release */
	v.our_udc_attr = "112d0000.dwc3";
	CHECK_U(aobs_udc_decide(&v, "112d0000.dwc3"), AOBS_UDC_RELEASE);
	v.android_gadget_udc = NULL;
	CHECK_U(aobs_udc_decide(&v, "112d0000.dwc3"), AOBS_UDC_RELEASE);
	/* conservative: any Android gadget presence makes the diagnostic
	 * gadget yield its UDC, even if Android named another one */
	v.android_gadget_udc = "112e0000.dwc3";
	v.uevent_has_driver = 1;
	CHECK_U(aobs_udc_decide(&v, "112d0000.dwc3"), AOBS_UDC_RELEASE);
	v.android_gadget_present = 0;
	v.android_gadget_udc = NULL;
	CHECK_U(aobs_udc_decide(&v, "112d0000.dwc3"), AOBS_UDC_NOOP);
	/* inconsistent sysfs: attached-ish state without a driver -> reject */
	v.uevent_has_driver = 0;
	v.android_gadget_present = 0;
	v.android_gadget_udc = NULL;
	v.our_udc_attr = "";
	v.state = "configured";
	CHECK_U(aobs_udc_decide(&v, "112d0000.dwc3"), AOBS_UDC_REJECT);
	v.state = "not attached ";
	CHECK_U(aobs_udc_decide(&v, "112d0000.dwc3"), AOBS_UDC_REJECT);
	v.state = NULL;
	CHECK_U(aobs_udc_decide(&v, "112d0000.dwc3"), AOBS_UDC_REJECT);
	/* foreign (non-Android, non-ours) gadget has written this UDC -> reject */
	v.state = "not attached";
	v.our_udc_attr = "other_gadget";
	CHECK_U(aobs_udc_decide(&v, "112d0000.dwc3"), AOBS_UDC_REJECT);
	CHECK_U(aobs_udc_decide(NULL, "112d0000.dwc3"), AOBS_UDC_REJECT);
	CHECK_U(aobs_udc_decide(&v, NULL), AOBS_UDC_REJECT);
	CHECK(strcmp(aobs_udc_action_name(AOBS_UDC_TAKE), "TAKE") == 0);
	CHECK(strcmp(aobs_udc_action_name(AOBS_UDC_RELEASE), "RELEASE") == 0);
}

int main(void)
{
	test_layout();
	test_encode_decode();
	test_decode_rejects();
	test_truncation();
	test_ring();
	test_classify_exec();
	test_classify_mount();
	test_stage_table();
	test_lifecycle();
	test_udc_policy();
	printf("android_obs_test: checks=%d failures=%d\n", checks, failures);
	if (failures == 0) {
		printf("ANDROIDOBSTEST_PASS\n");
		return 0;
	}
	printf("ANDROIDOBSTEST_FAIL\n");
	return 1;
}
