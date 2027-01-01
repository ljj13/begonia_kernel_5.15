/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef BEGONIA_E9_H
#define BEGONIA_E9_H
#include "begonia_android_lineage.h"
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

/* Android may keep the last TASK_COMM_LEN-1 bytes of a dotted name.
 * Do not accept the ambiguous prefix com.android.sys or arbitrary suffixes.
 * Even a positive match is only a rename hint, not package authentication.
 */
static inline bool e9_ui_name(const char *name)
{
	return name && (!strcmp(name, "com.android.systemui") ||
			!strcmp(name, "ndroid.systemui"));
}

static inline bool e9_ui_parent(struct al_table *t, struct al_id parent,
			       bool inherited_image)
{
	struct al_root *root = al_lookup(t, parent);

	/* Unlike system_server, SystemUI normally follows root->matched. */
	return inherited_image && root && root->zygote;
}

static inline bool e9_sf_exec(int ppid, const char *path)
{
	return ppid == 1 && path && !strcmp(path, "/system/bin/surfaceflinger");
}

struct e9_display_stats {
	struct e9_launch starts, exits;
	u64 dropped, elapsed_ns;
	int last_raw;
};

struct e9_display {
	struct e9_display_stats stats;
	struct al_id live[4];
	u64 since[4];
};

/* Serialized by aobs_lock. A new image cancels the old correlation, even
 * if exec came from a different thread. A rename alone never cancels it.
 */
static inline void e9_display_forget(struct e9_display *d, int pid)
{
	unsigned int i;

	for (i = 0; i < ARRAY_SIZE(d->live); i++)
		if (d->live[i].pid == pid)
			d->live[i] = (struct al_id){ 0 };
}

static inline bool e9_display_start(struct e9_display *d, struct al_id id, u64 now)
{
	unsigned int i;

	if (id.pid <= 0)
		return false;
	for (i = 0; i < ARRAY_SIZE(d->live); i++)
		if (al_same(id, d->live[i]))
			return false;
	e9_display_forget(d, id.pid);
	for (i = 0; i < ARRAY_SIZE(d->live); i++) {
		if (d->live[i].pid)
			continue;
		d->live[i] = id;
		d->since[i] = now;
		e9_launch_update(&d->stats.starts, now);
		return true;
	}
	if (d->stats.dropped != ~(u64)0)
		d->stats.dropped++;
	return false;
}

static inline bool e9_display_exit(struct e9_display *d, struct al_id id,
				   int raw, u64 now)
{
	unsigned int i;

	for (i = 0; i < ARRAY_SIZE(d->live); i++) {
		if (!al_same(id, d->live[i]))
			continue;
		d->live[i] = (struct al_id){ 0 };
		e9_launch_update(&d->stats.exits, now);
		d->stats.last_raw = raw;
		d->stats.elapsed_ns = now - d->since[i];
		return true;
	}
	return false;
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
