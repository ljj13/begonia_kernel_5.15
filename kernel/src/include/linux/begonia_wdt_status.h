#ifndef _LINUX_BEGONIA_WDT_STATUS_H
#define _LINUX_BEGONIA_WDT_STATUS_H

/*
 * Pure status mapping shared by mtk_wdt's read-only proc provider and its
 * host tests.  This file intentionally performs no register access and no
 * watchdog start/stop/ping.  A value is REAL only when its source supplied
 * it; an absent watchdog_device or unsupported callback is never mapped to 0.
 */
#ifdef BEGONIA_HOST_TEST
#include <stdbool.h>
#include <stdio.h>
#include <stddef.h>
#else
#include <linux/types.h>
#include <linux/kernel.h>
#endif

enum begonia_wdt_value_state {
	BEGONIA_WDT_REAL = 0,
	BEGONIA_WDT_UNKNOWN,
	BEGONIA_WDT_UNAVAILABLE,
};

struct begonia_wdt_status_input {
	bool registered;
	bool hw_running;
	bool active;
	unsigned int timeout_sec;
	unsigned int pretimeout_sec;
	bool pings_supported;
	unsigned int ping_count;
	bool last_ping_supported;
	bool last_ping_seen;
	unsigned long long last_ping_ms;
	bool get_timeleft_present;
	unsigned int timeleft_sec;
};

struct begonia_wdt_status {
	enum begonia_wdt_value_state binding;
	bool registered;
	unsigned int registered_count;
	enum begonia_wdt_value_state timeout_state;
	unsigned int timeout_sec;
	enum begonia_wdt_value_state timeleft_state;
	unsigned int timeleft_sec;
	enum begonia_wdt_value_state count_state;
	unsigned int ping_count;
	enum begonia_wdt_value_state last_ping_state;
	unsigned long long last_ping_ms;
	bool hw_running;
	bool active;
	unsigned int pretimeout_sec;
};

static inline void begonia_wdt_status_map(
	const struct begonia_wdt_status_input *in,
	struct begonia_wdt_status *out)
{
	out->registered = in->registered;
	out->registered_count = in->registered ? 1u : 0u;
	out->binding = in->registered ? BEGONIA_WDT_REAL : BEGONIA_WDT_UNAVAILABLE;
	out->hw_running = in->registered && in->hw_running;
	out->active = in->registered && in->active;
	out->pretimeout_sec = in->registered ? in->pretimeout_sec : 0u;
	out->timeout_state = BEGONIA_WDT_UNAVAILABLE;
	out->timeout_sec = 0u;
	out->timeleft_state = BEGONIA_WDT_UNAVAILABLE;
	out->timeleft_sec = 0u;
	out->count_state = BEGONIA_WDT_UNAVAILABLE;
	out->ping_count = 0u;
	out->last_ping_state = BEGONIA_WDT_UNAVAILABLE;
	out->last_ping_ms = 0u;
	if (!in->registered)
		return;
	if (in->timeout_sec) {
		out->timeout_state = BEGONIA_WDT_REAL;
		out->timeout_sec = in->timeout_sec;
	} else {
		/* An unset watchdog_device.timeout is unknown, not a 0 s timeout. */
		out->timeout_state = BEGONIA_WDT_UNKNOWN;
	}
	if (in->get_timeleft_present) {
		out->timeleft_state = BEGONIA_WDT_REAL;
		out->timeleft_sec = in->timeleft_sec;
	} else {
		out->timeleft_state = BEGONIA_WDT_UNKNOWN;
	}
	if (in->pings_supported) {
		out->count_state = BEGONIA_WDT_REAL;
		out->ping_count = in->ping_count;
	} else {
		out->count_state = BEGONIA_WDT_UNKNOWN;
	}
	if (in->last_ping_supported && in->last_ping_seen) {
		out->last_ping_state = BEGONIA_WDT_REAL;
		out->last_ping_ms = in->last_ping_ms;
	} else if (in->pings_supported) {
		out->last_ping_state = BEGONIA_WDT_UNKNOWN;
	} else {
		out->last_ping_state = BEGONIA_WDT_UNKNOWN;
	}
}

static inline int begonia_wdt_status_format(const struct begonia_wdt_status *s,
					    char *buf, size_t len)
{
	if (s->binding != BEGONIA_WDT_REAL)
		return snprintf(buf, len,
			"begonia-wdt-diag v1 readonly=1 source=mtk_wdt_driver binding=unavailable registered_count=0 timeout=unknown timeout_reason=not_registered timeleft=unknown timeleft_reason=not_registered count=unknown count_reason=not_registered last_ping=unknown\n");
	return snprintf(buf, len,
		"begonia-wdt-diag v1 readonly=1 source=mtk_wdt_driver binding=registered registered_count=%u state=%s active=%u timeout_s=%s timeout_source=watchdog_device pretimeout_s=%u timeleft=%s timeleft_source=%s count=%s count_source=begonia_boot_state last_ping=%s\n",
		s->registered_count,
		s->hw_running ? "running" : "stopped",
		s->active ? 1u : 0u,
		s->timeout_state == BEGONIA_WDT_REAL ? "real" : "unknown",
		s->pretimeout_sec,
		s->timeleft_state == BEGONIA_WDT_REAL ? "real" : "unknown",
		s->timeleft_state == BEGONIA_WDT_REAL ? "watchdog_ops_get_timeleft" : "no_get_timeleft_callback",
		s->count_state == BEGONIA_WDT_REAL ? "real" : "unknown",
		s->last_ping_state == BEGONIA_WDT_REAL ? "real" : "unknown");
}

/* Numeric companion form avoids emitting ambiguous real/unknown labels. */
static inline int begonia_wdt_status_format_values(
	const struct begonia_wdt_status *s, char *buf, size_t len)
{
	if (s->binding != BEGONIA_WDT_REAL)
		return snprintf(buf, len,
			"begonia-wdt-values v1 readonly=1 registered_count=0 timeout_s=UNKNOWN timeleft_s=UNKNOWN pings=UNKNOWN hw_running=UNKNOWN active=UNKNOWN\n");
	return snprintf(buf, len,
		"begonia-wdt-values v1 readonly=1 registered_count=%u timeout_s=%s%u timeleft_s=%s%u pings=%s%u hw_running=%u active=%u pretimeout_s=%u last_ping_ms=%s%llu\n",
		s->registered_count,
		s->timeout_state == BEGONIA_WDT_REAL ? "" : "UNKNOWN:",
		s->timeout_state == BEGONIA_WDT_REAL ? s->timeout_sec : 0u,
		s->timeleft_state == BEGONIA_WDT_REAL ? "" : "UNKNOWN:",
		s->timeleft_state == BEGONIA_WDT_REAL ? s->timeleft_sec : 0u,
		s->count_state == BEGONIA_WDT_REAL ? "" : "UNKNOWN:",
		s->count_state == BEGONIA_WDT_REAL ? s->ping_count : 0u,
		s->hw_running ? 1u : 0u, s->active ? 1u : 0u,
		s->pretimeout_sec,
		s->last_ping_state == BEGONIA_WDT_REAL ? "" : "UNKNOWN:",
		s->last_ping_state == BEGONIA_WDT_REAL ? s->last_ping_ms : 0ull);
}

#endif /* _LINUX_BEGONIA_WDT_STATUS_H */
