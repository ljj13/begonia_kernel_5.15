/* SPDX-License-Identifier: GPL-2.0 */
#ifndef MT6785_DIS_CONTROLLER_H
#define MT6785_DIS_CONTROLLER_H

struct device_node;
struct mt6785_dis_common;
struct seq_file;

/* Built-in board integration only. claim() must reserve all overlapping
 * protections, SI2 RMW and COMMON access for the rest of this boot, or
 * return an error with nothing reserved. No DT boolean can replace it.
 * Resources and callbacks must outlive device removal, including failures.
 */
struct mt6785_dis_owner {
	struct device_node *topckgen;
	struct device_node *domain;
	void __iomem *top;
	void __iomem *spm;
	void __iomem *cfg;
	void __iomem *status;
	struct mt6785_dis_common *common;
	int (*claim)(const struct mt6785_dis_owner *owner);
};

int mt6785_dis_register(const struct mt6785_dis_owner *owner);

/* Board must serialize against outside power transitions. Clock only:
 * success neither publishes a domain nor permits any MM bus access.
 */
int mt6785_dis_pin_inherited_clock(struct device_node *topckgen,
				   struct device_node *scpsys);

#ifdef CONFIG_BEGONIA_DIS_INHERIT_PIN
/* -EAGAIN until the opt-in late initcall has run. */
int mt6785_dis_inherit_result(void);
int mt6785_mm_hold_result(void);
void mt6785_mm_hold_show(struct seq_file *m);
int mt6785_mm_bus_result(void);
void mt6785_mm_bus_show(struct seq_file *m);
#ifdef CONFIG_BEGONIA_MM_SMI_GATE
int mt6785_mm_clk_result(void);
void mt6785_mm_clk_show(struct seq_file *m);
int mt6785_mm_power_result(void);
void mt6785_mm_power_show(struct seq_file *m);
int mt6785_mm_smi_result(void);
void mt6785_mm_smi_show(struct seq_file *m);
#else
static inline int mt6785_mm_clk_result(void) { return -ENODEV; }
static inline void mt6785_mm_clk_show(struct seq_file *m) {}
static inline int mt6785_mm_power_result(void) { return -ENODEV; }
static inline void mt6785_mm_power_show(struct seq_file *m) {}
static inline int mt6785_mm_smi_result(void) { return -ENODEV; }
static inline void mt6785_mm_smi_show(struct seq_file *m) {}
#endif
#else
static inline int mt6785_dis_inherit_result(void) { return -ENODEV; }
static inline int mt6785_mm_hold_result(void) { return -ENODEV; }
static inline void mt6785_mm_hold_show(struct seq_file *m) {}
static inline int mt6785_mm_bus_result(void) { return -ENODEV; }
static inline void mt6785_mm_bus_show(struct seq_file *m) {}
#endif

#endif
