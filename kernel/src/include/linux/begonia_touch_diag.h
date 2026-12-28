/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * begonia_touch_diag.h - read-only touch input diagnostic state.
 * Built-in companion to the Novatek NVT-ts driver and the Dashboard.
 */
#ifndef _LINUX_BEGONIA_TOUCH_DIAG_H
#define _LINUX_BEGONIA_TOUCH_DIAG_H

#include <linux/types.h>
#include <linux/string.h>
#include "../../drivers/input/touchscreen/novatek/nvt_ts_protocol.h"
#include "../../drivers/input/touchscreen/novatek/nvt_ts_ladder.h"

#define BEGONIA_TOUCH_TRAIL_MAX 5
#define BEGONIA_TOUCH_NAME_MAX 32
#define BEGONIA_TOUCH_FW_MAX 64
#define BEGONIA_TOUCH_REASON_MAX NVT_LADDER_REASON_MAX
#define BEGONIA_TOUCH_OF_MAX 40

/* Presence bits distinguish an absent GPIO from GPIO number zero. */
#define BEGONIA_TOUCH_BOARD_RESET_VALID	0x0001U
#define BEGONIA_TOUCH_BOARD_IRQ_VALID		0x0002U
#define BEGONIA_TOUCH_BOARD_RESET_CLAIMED	0x0004U
#define BEGONIA_TOUCH_BOARD_IRQ_CLAIMED	0x0008U
#define BEGONIA_TOUCH_BOARD_PINCTRL_ACTIVE	0x0010U
#define BEGONIA_TOUCH_BOARD_PINCTRL_SUSPEND	0x0020U
#define BEGONIA_TOUCH_BOARD_VDDI_HANDLE	0x0040U
#define BEGONIA_TOUCH_BOARD_AVDD_HANDLE	0x0080U

#ifdef CONFIG_BEGONIA_E6_TRACE
void begonia_e6_trim(int rc, unsigned int bytes, int status, const u8 *id);
void begonia_e6_park(int rc);
#endif

struct begonia_touch_diag_info {
	bool driver_bound;
	bool input_registered;
	bool handler_registered;
	bool connected;
	bool touching;
	bool have_coord;
	bool fw_tried;
	bool fw_loaded;
	bool reset_gpio_claimed;
	bool irq_gpio_claimed;
	bool pinctrl_active_selected;
	bool pinctrl_suspend_available;
	bool vddi_present;
	bool avdd_present;
	bool chip_id_valid;
	int reset_gpio;
	int irq_gpio;
	int chip_id_rc;
	unsigned int id_attempts;
	u8 chip_id[6];
	int driver_rc;
	int handler_rc;
	int fw_rc;
	int last_x;
	int last_y;
	int trail_x[BEGONIA_TOUCH_TRAIL_MAX];
	int trail_y[BEGONIA_TOUCH_TRAIL_MAX];
	int trail_count;
	unsigned int event_count;
	unsigned int point_count;
	unsigned int down_count;
	unsigned int up_count;
	char driver[BEGONIA_TOUCH_NAME_MAX];
	char firmware[BEGONIA_TOUCH_FW_MAX];
	/* Extended, append-only fields. Legacy lines retain their keys. */
	struct nvt_trace trace;
	bool diag_initialized;
	unsigned int board_known;
	unsigned int chip_id_result;
	unsigned int ownership_controller_bus;
	unsigned int ownership_chip_select;
	unsigned int ownership_claims;
	int ownership_rc;
	bool driver_registered;
	int driver_register_rc;
	unsigned int transport_transfers;
	unsigned int transport_retries;
	bool transport_mock;
	/* P2 task ladder and runtime counters, append-only. */
	struct nvt_ladder ladder;
	struct nvt_touch_runtime runtime;
	int chip_trim_entry;
	bool pinctrl_acquired;
	int vddi_rc;
	int avdd_rc;
	int vddi_uv;
	int avdd_uv;
	bool vddi_enabled;
	bool avdd_enabled;
	int irq;
	unsigned long irq_trigger;
	bool irq_requested;
	bool irq_enabled;
	char fw_selected[BEGONIA_TOUCH_FW_MAX];
	char fw_selected_reason[BEGONIA_TOUCH_REASON_MAX];
	int fw_cfg_selected;
	unsigned int fw_nr_cfg;
	struct begonia_touch_spi_info {
		bool valid;
		int bus_num;
		unsigned int chip_select;
		unsigned int mode;
		unsigned int max_hz;
		unsigned int bits_per_word;
		char node_name[BEGONIA_TOUCH_NAME_MAX];
		char node_unit[24];
		char compatible[BEGONIA_TOUCH_OF_MAX];
		char ctrl_name[BEGONIA_TOUCH_NAME_MAX];
		char ctrl_unit[24];
		char ctrl_compatible[BEGONIA_TOUCH_OF_MAX];
	} spi;
};

struct spi_device;

#ifdef CONFIG_BEGONIA_TOUCH_DIAG
void begonia_touch_diag_set_driver(const char *name, int rc, bool registered);
void begonia_touch_diag_set_firmware(const char *name, int rc);
void begonia_touch_diag_set_board(int reset_gpio, int irq_gpio,
				   bool pinctrl_active, bool pinctrl_suspend,
				   bool vddi, bool avdd,
				   bool reset_claimed, bool irq_claimed);
void begonia_touch_diag_set_chip_id(const u8 id[6], bool valid,
				    unsigned int attempts, int rc);
void begonia_touch_diag_get(struct begonia_touch_diag_info *info);
void begonia_touch_diag_early_init(void);
void begonia_touch_diag_stage_begin(unsigned int stage, const char *detail);
void begonia_touch_diag_stage_result(unsigned int stage, int rc,
				     const char *detail);
void begonia_touch_diag_stage_state(unsigned int stage, unsigned int state,
				    int rc, const char *detail);
void begonia_touch_diag_reset_stage(unsigned int stage, const char *detail);
void begonia_touch_diag_note_error(unsigned int stage, int rc,
				   const char *detail);
void begonia_touch_diag_probe_begin(void);
void begonia_touch_diag_probe_end(int rc);
void begonia_touch_diag_set_driver_registration(bool registered, int rc);
void begonia_touch_diag_set_ownership(unsigned int controller_bus,
				      unsigned int chip_select,
				      unsigned int claims, int rc);
void begonia_touch_diag_set_board_ex(int reset_gpio, int irq_gpio,
				     unsigned int known);
void begonia_touch_diag_set_chip_id_ex(const u8 id[6], bool valid,
				       unsigned int attempts, int rc,
				       unsigned int result);
void begonia_touch_diag_set_transport(unsigned int transfers,
				      unsigned int retries, bool mock);
void begonia_touch_diag_set_ladder(unsigned int step, unsigned int status,
				   int rc, const char *reason);
void begonia_touch_diag_set_spi(struct spi_device *spi, unsigned int mode,
				unsigned int max_hz,
				unsigned int bits_per_word);
void begonia_touch_diag_set_pinctrl(bool acquired, bool active_selected,
				    bool suspend_available);
void begonia_touch_diag_set_regulator(unsigned int which, bool present,
				      bool enabled, int rc, int microvolt);
void begonia_touch_diag_set_irq(int irq, unsigned long trigger, bool requested,
				bool enabled);
void begonia_touch_diag_set_fw_selection(const char *name, const char *reason,
					 int cfg_index, unsigned int nr_cfg);
void begonia_touch_diag_set_trim_entry(int entry);
void begonia_touch_diag_note_xfer(bool is_read, int rc, unsigned int len,
				  unsigned int actual_len);
void begonia_touch_diag_note_frame(const u8 *raw, unsigned int len,
				   int decode_rc, unsigned int points,
				   unsigned int x, unsigned int y);
#else
static inline void begonia_touch_diag_set_driver(const char *name, int rc,
						 bool registered) { }
static inline void begonia_touch_diag_set_firmware(const char *name, int rc) { }
static inline void begonia_touch_diag_set_board(int reset_gpio, int irq_gpio,
						 bool pinctrl_active, bool pinctrl_suspend,
						 bool vddi, bool avdd,
						 bool reset_claimed, bool irq_claimed) { }
static inline void begonia_touch_diag_set_chip_id(const u8 id[6], bool valid,
						  unsigned int attempts, int rc) { }
static inline void begonia_touch_diag_get(struct begonia_touch_diag_info *info)
{
	memset(info, 0, sizeof(*info));
}
static inline void begonia_touch_diag_early_init(void) { }
static inline void begonia_touch_diag_stage_begin(unsigned int stage,
						   const char *detail) { }
static inline void begonia_touch_diag_stage_result(unsigned int stage, int rc,
						   const char *detail) { }
static inline void begonia_touch_diag_stage_state(unsigned int stage,
						   unsigned int state, int rc,
						   const char *detail) { }
static inline void begonia_touch_diag_note_error(unsigned int stage, int rc,
						 const char *detail) { }
static inline void begonia_touch_diag_reset_stage(unsigned int stage,
						   const char *detail) { }
static inline void begonia_touch_diag_probe_begin(void) { }
static inline void begonia_touch_diag_probe_end(int rc) { }
static inline void begonia_touch_diag_set_driver_registration(bool registered,
							    int rc) { }
static inline void begonia_touch_diag_set_ownership(unsigned int bus,
						    unsigned int cs,
						    unsigned int claims,
						    int rc) { }
static inline void begonia_touch_diag_set_board_ex(int reset_gpio, int irq_gpio,
						   unsigned int known) { }
static inline void begonia_touch_diag_set_chip_id_ex(const u8 id[6], bool valid,
						     unsigned int attempts,
						     int rc,
						     unsigned int result) { }
static inline void begonia_touch_diag_set_transport(unsigned int transfers,
						    unsigned int retries,
						    bool mock) { }
static inline void begonia_touch_diag_set_ladder(unsigned int step,
						 unsigned int status, int rc,
						 const char *reason) { }
static inline void begonia_touch_diag_set_spi(struct spi_device *spi,
					      unsigned int mode,
					      unsigned int max_hz,
					      unsigned int bits_per_word) { }
static inline void begonia_touch_diag_set_pinctrl(bool acquired,
						  bool active_selected,
						  bool suspend_available) { }
static inline void begonia_touch_diag_set_regulator(unsigned int which,
						    bool present, bool enabled,
						    int rc, int microvolt) { }
static inline void begonia_touch_diag_set_irq(int irq, unsigned long trigger,
					      bool requested, bool enabled) { }
static inline void begonia_touch_diag_set_fw_selection(const char *name,
						       const char *reason,
						       int cfg_index,
						       unsigned int nr_cfg) { }
static inline void begonia_touch_diag_set_trim_entry(int entry) { }
static inline void begonia_touch_diag_note_xfer(bool is_read, int rc,
						unsigned int len,
						unsigned int actual_len) { }
static inline void begonia_touch_diag_note_frame(const u8 *raw,
						 unsigned int len,
						 int decode_rc,
						 unsigned int points,
						 unsigned int x,
						 unsigned int y) { }
#endif

#endif /* _LINUX_BEGONIA_TOUCH_DIAG_H */
