/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef BEGONIA_E9_H
#define BEGONIA_E9_H
/* Fixed labels only. Neither launch nor a reboot request implies completion. */
static const struct { const char *path, *label; } e9_names[] = {
	{ "/init", "root_init" },
	{ "/system/bin/init", "system_init" },
	{ "/system/bin/servicemanager", "servicemanager" },
	{ "/system/bin/hwservicemanager", "hwservicemanager" },
	{ "/system/bin/vold", "vold" },
	{ "/system/bin/apexd", "apexd" },
	{ "/system/bin/app_process", "app_process" },
	{ "/system/bin/app_process32", "app_process32" },
	{ "/system/bin/app_process64", "app_process64" },
	{ "/system/bin/surfaceflinger", "surfaceflinger" },
	{ "/vendor/bin/hw/android.hardware.health@2.0-service", "health20" },
	{ "/vendor/bin/hw/android.hardware.health@2.1-service", "health21" },
	{ "/vendor/bin/hw/android.hardware.health-service.example", "health_aidl" },
	{ "/vendor/bin/hw/android.hardware.keymaster@4.0-service", "keymaster40" },
	{ "/vendor/bin/hw/android.hardware.keymaster@4.1-service", "keymaster41" },
};

static inline int e9_index(const char *path)
{
	unsigned int i;

	for (i = 0; path && i < ARRAY_SIZE(e9_names); i++)
		if (!strcmp(path, e9_names[i].path))
			return i;
	return -1;
}

static inline const char *e9_label(const char *path)
{
	int id = e9_index(path);

	return id >= 0 ? e9_names[id].label : NULL;
}

/* Same label, not necessarily same task. Order under aobs_lock rather
 * than comparing timestamps: two callbacks can see the same ns value.
 */
struct e9_launch {
	u64 count, first_ns, last_ns, after_failure;
	bool pending;
};

static inline bool e9_launch_update(struct e9_launch *row, u64 ns)
{
	bool first = !row->count;

	if (first)
		row->first_ns = ns;
	if (row->count != ~(u64)0)
		row->count++;
	if (row->pending && row->after_failure != ~(u64)0)
		row->after_failure++;
	row->pending = false;
	row->last_ns = ns;
	return first;
}

struct e9_failure {
	u64 count, first_ns, last_ns, past_commit;
	int first_rc, last_rc;
};

static inline bool e9_fail_update(struct e9_failure *row, int rc, bool fatal, u64 ns)
{
	bool first = !row->count;

	if (rc >= 0)
		return false;
	if (first) {
		row->first_rc = rc;
		row->first_ns = ns;
	}
	if (row->count != ~(u64)0)
		row->count++;
	if (fatal && row->past_commit != ~(u64)0)
		row->past_commit++;
	row->last_ns = ns;
	row->last_rc = rc;
	return first;
}
static inline const char *e9_reason(const char *s)
{
	if (!s || !*s)
		return "unspecified";
	if (!strcmp(s, "recovery"))
		return "recovery";
	if (!strcmp(s, "bootloader"))
		return "bootloader";
	if (!strcmp(s, "userspace"))
		return "userspace";
	return "other";
}
#endif
