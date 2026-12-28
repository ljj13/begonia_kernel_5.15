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
