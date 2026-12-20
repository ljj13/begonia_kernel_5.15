/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef _LINUX_BEGONIA_REGULATOR_DIAG_H
#define _LINUX_BEGONIA_REGULATOR_DIAG_H

#include <linux/types.h>

/* P3-C.15: regulator late-cleanup observability for the Begonia bring-up. */
#define BEGONIA_REG_DIAG_MAX	128
#define BEGONIA_REG_NAME_LEN	32

struct regulator_dev;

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
};

#ifdef CONFIG_BEGONIA_REGULATOR_DIAG

void begonia_reg_diag_register(struct regulator_dev *rdev,
			       unsigned int consumers);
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
