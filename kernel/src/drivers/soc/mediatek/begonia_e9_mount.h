// SPDX-License-Identifier: GPL-2.0-only
#ifndef BEGONIA_E9_MOUNT_H
#define BEGONIA_E9_MOUNT_H

/* Only classic path_mount calls by init. No source strings or mount data. */
static const char *const e9_targets[] = {
	"/metadata", "/system", "/system_ext", "/vendor", "/product",
	"/odm", "/data", "/apex", "/vendor_dlkm", "/system_dlkm", "/odm_dlkm",
};

struct e9_mount_row {
	u64 first_ok_ns, first_err_ns, last_ns;
	u64 successes, failures;
	int first_errno, last_rc;
};

static int e9_target(int tgid, const char *point, unsigned long flags)
{
	unsigned int i;

	if (tgid != 1 || !point || (flags & (MS_BIND | MS_MOVE | MS_REMOUNT |
			MS_SHARED | MS_PRIVATE | MS_SLAVE | MS_UNBINDABLE)))
		return -1;
	for (i = 0; i < ARRAY_SIZE(e9_targets); i++)
		if (!strcmp(point, e9_targets[i]))
			return i;
	return -1;
}

/* Caller holds aobs_lock. Emit at most one success and one error per target. */
static bool e9_update(struct e9_mount_row *row, int rc, u64 now)
{
	bool first;

	row->last_ns = now;
	row->last_rc = rc;
	if (rc) {
		first = !row->failures;
		if (first) {
			row->first_errno = rc;
			row->first_err_ns = now;
		}
		if (row->failures != ~(u64)0)
			row->failures++;
	} else {
		first = !row->successes;
		if (first)
			row->first_ok_ns = now;
		if (row->successes != ~(u64)0)
			row->successes++;
	}
	return first;
}
#endif
