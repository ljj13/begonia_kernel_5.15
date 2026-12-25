/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef _LINUX_BEGONIA_REGULATOR_DIAG_H
#define _LINUX_BEGONIA_REGULATOR_DIAG_H

#include <linux/types.h>

/* P3-C.15: regulator late-cleanup observability for the Begonia bring-up. */
#define BEGONIA_REG_DIAG_MAX	128
#define BEGONIA_REG_NAME_LEN	32

struct regulator_dev;

/* P3 live, read-only core snapshot.  Relations are regulator_list handles
 * actually attached to rdev->consumer_list, not the declaration count in DT. */
#define BEGONIA_REG_DIAG_REL_MAX 24
#define BEGONIA_REG_DIAG_SUPPLY_LEN 64
#define BEGONIA_REG_DIAG_DEVICE_LEN 48
struct begonia_reg_diag_relation {
	char supply[BEGONIA_REG_DIAG_SUPPLY_LEN];
	char device[BEGONIA_REG_DIAG_DEVICE_LEN];
	u32 enable_count;
	bool internal_supply;
};

struct begonia_reg_diag_rdev_snapshot {
	const void *identity; /* comparison only; never exported as text */
	char name[BEGONIA_REG_NAME_LEN];
	char supply_regulator[BEGONIA_REG_NAME_LEN];
	char supply_lookup[BEGONIA_REG_NAME_LEN];
	bool constraints_present;
	bool always_on;
	bool boot_on;
	u32 valid_ops_mask;
	int enabled_rc;
	u32 use_count;
	u32 open_count;
	u32 bypass_count;
	u32 relation_count;
	u32 internal_relation_count;
	u32 external_relation_count;
	u32 relation_shown;
	bool relations_truncated;
	struct begonia_reg_diag_relation relations[BEGONIA_REG_DIAG_REL_MAX];
};

struct begonia_regulator_diag_status {
	u32 registered;
	u32 enabled;
	u32 always_on;
	u32 consumers;
	bool cleanup_pending;
	bool cleanup_started;
	bool cleanup_completed;
	u64 cleanup_scheduled_ms;
	u64 cleanup_started_ms;
	u64 cleanup_completed_ms;
	char last_regulator[BEGONIA_REG_NAME_LEN];
	char last_action[24];
	int last_rc;
	bool vs1_present;
	bool vs1_enabled;
	bool vs2_present;
	bool vs2_enabled;
	bool vcore_present;
	bool vcore_enabled;
	/* Raw _regulator_is_enabled() result per key rail: >0 enabled, 0 disabled,
	 * <0 the errno when the hardware status could not be read (UNKNOWN). */
	int vs1_rc, vs2_rc, vcore_rc;
	/* Uniform rail state (P3-C.28): 0 UNKNOWN (never sampled / rc unreadable),
	 * 1 ENABLED, 2 DISABLED, 3 UNAVAILABLE (rail not registered). */
	u8 vs1_state, vs2_state, vcore_state;
#define BEGONIA_REG_STATE_UNKNOWN	0
#define BEGONIA_REG_STATE_ENABLED	1
#define BEGONIA_REG_STATE_DISABLED	2
#define BEGONIA_REG_STATE_UNAVAILABLE	3
};

/* Text form shared by every consumer (dashboard, proc, USB). */
static inline const char *begonia_reg_diag_state_text(unsigned int state)
{
	switch (state) {
	case BEGONIA_REG_STATE_ENABLED:
		return "ENABLED";
	case BEGONIA_REG_STATE_DISABLED:
		return "DISABLED";
	case BEGONIA_REG_STATE_UNAVAILABLE:
		return "UNAVAILABLE";
	default:
		return "UNKNOWN";
	}
}

#ifdef CONFIG_BEGONIA_REGULATOR_DIAG

void begonia_reg_diag_register(struct regulator_dev *rdev,
			       unsigned int consumers);
void begonia_reg_diag_unregister(struct regulator_dev *rdev);
unsigned int begonia_reg_diag_registered_count(void);
int begonia_reg_diag_rdev_snapshot(unsigned int index,
				   struct begonia_reg_diag_rdev_snapshot *out);
void begonia_reg_diag_init_scheduled(u32 delay_ms);
void begonia_reg_diag_cleanup_enter(void);
void begonia_reg_diag_cleanup_exit(void);
bool begonia_reg_diag_audit_mode(void);
bool begonia_reg_diag_examine(struct regulator_dev *rdev, int enabled);
void begonia_reg_diag_skip(struct regulator_dev *rdev, const char *reason);
void begonia_reg_diag_disable_requested(struct regulator_dev *rdev);
void begonia_reg_diag_disable_returned(struct regulator_dev *rdev, int rc);
void begonia_reg_diag_get(struct begonia_regulator_diag_status *st);
int begonia_reg_diag_rdev_is_enabled(struct regulator_dev *rdev);

#else

static inline void begonia_reg_diag_register(struct regulator_dev *rdev,
					     unsigned int consumers) { }
static inline void begonia_reg_diag_unregister(struct regulator_dev *rdev) { }
static inline unsigned int begonia_reg_diag_registered_count(void) { return 0; }
static inline int begonia_reg_diag_rdev_snapshot(unsigned int index,
				struct begonia_reg_diag_rdev_snapshot *out) { return 0; }
static inline void begonia_reg_diag_init_scheduled(u32 delay_ms) { }
static inline void begonia_reg_diag_cleanup_enter(void) { }
static inline void begonia_reg_diag_cleanup_exit(void) { }
static inline bool begonia_reg_diag_audit_mode(void) { return false; }
static inline bool begonia_reg_diag_examine(struct regulator_dev *rdev,
					    int enabled) { return false; }
static inline void begonia_reg_diag_skip(struct regulator_dev *rdev,
					 const char *reason) { }
static inline void begonia_reg_diag_disable_requested(struct regulator_dev *rdev) { }
static inline void begonia_reg_diag_disable_returned(struct regulator_dev *rdev,
						     int rc) { }
static inline void begonia_reg_diag_get(struct begonia_regulator_diag_status *st) { }

#endif
#endif /* _LINUX_BEGONIA_REGULATOR_DIAG_H */
