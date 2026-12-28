/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef BEGONIA_E9_H
#define BEGONIA_E9_H
/* Fixed labels only. Neither launch nor a reboot request implies completion. */
static inline const char *e9_label(const char *path)
{
	static const struct { const char *path, *label; } names[] = {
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
	unsigned int i;

	for (i = 0; path && i < ARRAY_SIZE(names); i++)
		if (!strcmp(path, names[i].path))
			return names[i].label;
	return NULL;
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
