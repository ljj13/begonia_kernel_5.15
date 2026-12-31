// SPDX-License-Identifier: GPL-2.0-only
/*
 * begonia_touch_diag.c - independent touch input diagnostic interface.
 *
 * Registers a passive input_handler that opens matching multitouch input
 * devices and records coordinates/trail plus Novatek driver binding and
 * firmware status.  It never changes the touch driver's behaviour and
 * exposes a read-only /proc/begonia_touch_diag view.
 */
#include <linux/begonia_bus_record.h>
#include <linux/bitops.h>
#include <linux/input.h>
#include <linux/input/mt.h>
#include <linux/kernel.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/proc_fs.h>
#include <linux/seq_file.h>
#include <linux/slab.h>
#include <linux/spi/spi.h>
#include <linux/spinlock.h>
#include <linux/string.h>
#include <linux/timekeeping.h>

#include <linux/begonia_touch_diag.h>

struct begonia_touch_ctx {
	spinlock_t lock;
	struct input_handle *handle;
	int tracking_id;
	struct begonia_touch_diag_info info;
	bool handler_registered;
	int handler_rc;
};

static DEFINE_SPINLOCK(btd_lock);
static struct begonia_touch_ctx btd;

/* Task ladder timestamps are monotonic and include suspend time. */
static u64 btd_boottime_ns(void)
{
	return ktime_get_boottime_ns();
}

static void btd_reset_touch_locked(void)
{
	int i;

	btd.tracking_id = -1;
	btd.info.touching = false;
	btd.info.have_coord = false;
	btd.info.last_x = 0;
	btd.info.last_y = 0;
	btd.info.trail_count = 0;
	for (i = 0; i < BEGONIA_TOUCH_TRAIL_MAX; i++) {
		btd.info.trail_x[i] = 0;
		btd.info.trail_y[i] = 0;
	}
	btd.info.event_count = 0;
	btd.info.point_count = 0;
	btd.info.down_count = 0;
	btd.info.up_count = 0;
}

void begonia_touch_diag_set_driver(const char *name, int rc, bool registered)
{
	unsigned long flags;

	spin_lock_irqsave(&btd_lock, flags);
	if (name)
		strscpy(btd.info.driver, name, sizeof(btd.info.driver));
	btd.info.driver_rc = rc;
	btd.info.driver_bound = (rc == 0);
	btd.info.input_registered = (rc == 0) && registered;
	spin_unlock_irqrestore(&btd_lock, flags);
}
EXPORT_SYMBOL_GPL(begonia_touch_diag_set_driver);

void begonia_touch_diag_set_firmware(const char *name, int rc)
{
	unsigned long flags;

	spin_lock_irqsave(&btd_lock, flags);
	if (name)
		strscpy(btd.info.firmware, name, sizeof(btd.info.firmware));
	btd.info.fw_tried = true;
	btd.info.fw_rc = rc;
	btd.info.fw_loaded = (rc == 0);
	spin_unlock_irqrestore(&btd_lock, flags);
}
EXPORT_SYMBOL_GPL(begonia_touch_diag_set_firmware);

void begonia_touch_diag_set_board(int reset_gpio, int irq_gpio,
				   bool pinctrl_active, bool pinctrl_suspend,
				   bool vddi, bool avdd,
				   bool reset_claimed, bool irq_claimed)
{
	unsigned long flags;

	spin_lock_irqsave(&btd_lock, flags);
	btd.info.reset_gpio = reset_gpio;
	btd.info.irq_gpio = irq_gpio;
	btd.info.pinctrl_active_selected = pinctrl_active;
	btd.info.pinctrl_suspend_available = pinctrl_suspend;
	btd.info.vddi_present = vddi;
	btd.info.avdd_present = avdd;
	btd.info.reset_gpio_claimed = reset_claimed;
	btd.info.irq_gpio_claimed = irq_claimed;
	btd.info.board_known = 0;
	if (reset_gpio >= 0)
		btd.info.board_known |= BEGONIA_TOUCH_BOARD_RESET_VALID;
	if (irq_gpio >= 0)
		btd.info.board_known |= BEGONIA_TOUCH_BOARD_IRQ_VALID;
	if (reset_claimed)
		btd.info.board_known |= BEGONIA_TOUCH_BOARD_RESET_CLAIMED;
	if (irq_claimed)
		btd.info.board_known |= BEGONIA_TOUCH_BOARD_IRQ_CLAIMED;
	if (pinctrl_active)
		btd.info.board_known |= BEGONIA_TOUCH_BOARD_PINCTRL_ACTIVE;
	if (pinctrl_suspend)
		btd.info.board_known |= BEGONIA_TOUCH_BOARD_PINCTRL_SUSPEND;
	if (vddi)
		btd.info.board_known |= BEGONIA_TOUCH_BOARD_VDDI_HANDLE;
	if (avdd)
		btd.info.board_known |= BEGONIA_TOUCH_BOARD_AVDD_HANDLE;
	spin_unlock_irqrestore(&btd_lock, flags);
}
EXPORT_SYMBOL_GPL(begonia_touch_diag_set_board);

void begonia_touch_diag_set_board_ex(int reset_gpio, int irq_gpio,
				     unsigned int known)
{
	unsigned long flags;

	spin_lock_irqsave(&btd_lock, flags);
	if (known & BEGONIA_TOUCH_BOARD_RESET_VALID)
		btd.info.reset_gpio = reset_gpio;
	if (known & BEGONIA_TOUCH_BOARD_IRQ_VALID)
		btd.info.irq_gpio = irq_gpio;
	btd.info.board_known = known;
	btd.info.reset_gpio_claimed =
		!!(known & BEGONIA_TOUCH_BOARD_RESET_CLAIMED);
	btd.info.irq_gpio_claimed =
		!!(known & BEGONIA_TOUCH_BOARD_IRQ_CLAIMED);
	btd.info.pinctrl_active_selected =
		!!(known & BEGONIA_TOUCH_BOARD_PINCTRL_ACTIVE);
	btd.info.pinctrl_suspend_available =
		!!(known & BEGONIA_TOUCH_BOARD_PINCTRL_SUSPEND);
	btd.info.vddi_present = !!(known & BEGONIA_TOUCH_BOARD_VDDI_HANDLE);
	btd.info.avdd_present = !!(known & BEGONIA_TOUCH_BOARD_AVDD_HANDLE);
	spin_unlock_irqrestore(&btd_lock, flags);
}
EXPORT_SYMBOL_GPL(begonia_touch_diag_set_board_ex);

void begonia_touch_diag_set_chip_id(const u8 id[6], bool valid,
				    unsigned int attempts, int rc)
{
	unsigned long flags;

	spin_lock_irqsave(&btd_lock, flags);
	if (id)
		memcpy(btd.info.chip_id, id, sizeof(btd.info.chip_id));
	btd.info.chip_id_valid = valid;
	btd.info.id_attempts = attempts;
	btd.info.chip_id_rc = rc;
	spin_unlock_irqrestore(&btd_lock, flags);
}
EXPORT_SYMBOL_GPL(begonia_touch_diag_set_chip_id);

void begonia_touch_diag_set_chip_id_ex(const u8 id[6], bool valid,
				       unsigned int attempts, int rc,
				       unsigned int result)
{
	unsigned long flags;

	spin_lock_irqsave(&btd_lock, flags);
	if (id)
		memcpy(btd.info.chip_id, id, sizeof(btd.info.chip_id));
	btd.info.chip_id_valid = valid;
	btd.info.id_attempts = attempts;
	btd.info.chip_id_rc = rc;
	btd.info.chip_id_result = result;
	spin_unlock_irqrestore(&btd_lock, flags);
}
EXPORT_SYMBOL_GPL(begonia_touch_diag_set_chip_id_ex);

void begonia_touch_diag_early_init(void)
{
	unsigned long flags;
	u64 now = ktime_get_ns();
	u64 boot_ns = btd_boottime_ns();

	spin_lock_irqsave(&btd_lock, flags);
	if (!btd.info.diag_initialized) {
		nvt_trace_init(&btd.info.trace, now);
		nvt_ladder_init(&btd.info.ladder, boot_ns);
		memset(&btd.info.runtime, 0, sizeof(btd.info.runtime));
		btd.info.chip_trim_entry = -1;
		btd.info.irq = 0;
		btd.info.fw_cfg_selected = -1;
		btd.info.diag_initialized = true;
	}
	spin_unlock_irqrestore(&btd_lock, flags);
}
EXPORT_SYMBOL_GPL(begonia_touch_diag_early_init);

void begonia_touch_diag_stage_begin(unsigned int stage, const char *detail)
{
	unsigned long flags;
	u64 now = ktime_get_ns();

	spin_lock_irqsave(&btd_lock, flags);
	nvt_trace_begin(&btd.info.trace, stage, now, detail);
	spin_unlock_irqrestore(&btd_lock, flags);
}
EXPORT_SYMBOL_GPL(begonia_touch_diag_stage_begin);

void begonia_touch_diag_stage_result(unsigned int stage, int rc,
				     const char *detail)
{
	unsigned long flags;
	u64 now = ktime_get_ns();

	spin_lock_irqsave(&btd_lock, flags);
	nvt_trace_result(&btd.info.trace, stage, rc, now, detail);
	spin_unlock_irqrestore(&btd_lock, flags);
}
EXPORT_SYMBOL_GPL(begonia_touch_diag_stage_result);

void begonia_touch_diag_stage_state(unsigned int stage, unsigned int state,
				    int rc, const char *detail)
{
	unsigned long flags;
	u64 now = ktime_get_ns();

	spin_lock_irqsave(&btd_lock, flags);
	nvt_trace_set(&btd.info.trace, stage, state, rc, now, detail);
	spin_unlock_irqrestore(&btd_lock, flags);
}
EXPORT_SYMBOL_GPL(begonia_touch_diag_stage_state);

void begonia_touch_diag_reset_stage(unsigned int stage, const char *detail)
{
	unsigned long flags;
	u64 now = ktime_get_ns();

	spin_lock_irqsave(&btd_lock, flags);
	nvt_trace_reset_stage(&btd.info.trace, stage, now, detail);
	spin_unlock_irqrestore(&btd_lock, flags);
}
EXPORT_SYMBOL_GPL(begonia_touch_diag_reset_stage);

void begonia_touch_diag_note_error(unsigned int stage, int rc,
				   const char *detail)
{
	unsigned long flags;
	u64 now = ktime_get_ns();

	spin_lock_irqsave(&btd_lock, flags);
	nvt_trace_note_error(&btd.info.trace, stage, rc, now, detail);
	spin_unlock_irqrestore(&btd_lock, flags);
}
EXPORT_SYMBOL_GPL(begonia_touch_diag_note_error);

void begonia_touch_diag_probe_begin(void)
{
	unsigned long flags;
	u64 now = ktime_get_ns();

	spin_lock_irqsave(&btd_lock, flags);
	nvt_trace_probe_begin(&btd.info.trace, now);
	spin_unlock_irqrestore(&btd_lock, flags);
}
EXPORT_SYMBOL_GPL(begonia_touch_diag_probe_begin);

void begonia_touch_diag_probe_end(int rc)
{
	unsigned long flags;
	u64 now = ktime_get_ns();

	spin_lock_irqsave(&btd_lock, flags);
	nvt_trace_probe_end(&btd.info.trace, rc, now);
	spin_unlock_irqrestore(&btd_lock, flags);
}
EXPORT_SYMBOL_GPL(begonia_touch_diag_probe_end);

void begonia_touch_diag_set_driver_registration(bool registered, int rc)
{
	unsigned long flags;

	spin_lock_irqsave(&btd_lock, flags);
	btd.info.driver_registered = registered;
	btd.info.driver_register_rc = rc;
	spin_unlock_irqrestore(&btd_lock, flags);
}
EXPORT_SYMBOL_GPL(begonia_touch_diag_set_driver_registration);

void begonia_touch_diag_set_ownership(unsigned int controller_bus,
				      unsigned int chip_select,
				      unsigned int claims, int rc)
{
	unsigned long flags;

	spin_lock_irqsave(&btd_lock, flags);
	btd.info.ownership_controller_bus = controller_bus;
	btd.info.ownership_chip_select = chip_select;
	btd.info.ownership_claims = claims;
	btd.info.ownership_rc = rc;
	spin_unlock_irqrestore(&btd_lock, flags);
}
EXPORT_SYMBOL_GPL(begonia_touch_diag_set_ownership);

void begonia_touch_diag_set_transport(unsigned int transfers,
				      unsigned int retries, bool mock)
{
	unsigned long flags;

	spin_lock_irqsave(&btd_lock, flags);
	btd.info.transport_transfers = transfers;
	btd.info.transport_retries = retries;
	btd.info.transport_mock = mock;
	spin_unlock_irqrestore(&btd_lock, flags);
}
EXPORT_SYMBOL_GPL(begonia_touch_diag_set_transport);

void begonia_touch_diag_set_ladder(unsigned int step, unsigned int status,
				   int rc, const char *reason)
{
	unsigned long flags;
	u64 now = btd_boottime_ns();

	spin_lock_irqsave(&btd_lock, flags);
	nvt_ladder_set(&btd.info.ladder, step, status, rc, now, reason);
	spin_unlock_irqrestore(&btd_lock, flags);
}
EXPORT_SYMBOL_GPL(begonia_touch_diag_set_ladder);

static void btd_copy_span(char *dst, size_t cap, const char *src, size_t len)
{
	size_t i;

	if (!dst || !cap)
		return;
	if (!src)
		len = 0;
	for (i = 0; i + 1 < cap && i < len && src[i]; i++)
		dst[i] = src[i];
	dst[i] = '\0';
}

/* Split an OF node full name into its name and unit-address parts. */
static void btd_node_text(const struct device_node *np, char *name,
			  size_t ncap, char *unit, size_t ucap, char *compat,
			  size_t ccap)
{
	const char *full;
	const char *base;
	const char *at;
	const char *cs;

	if (name && ncap)
		name[0] = '\0';
	if (unit && ucap)
		unit[0] = '\0';
	if (compat && ccap)
		compat[0] = '\0';
	if (!np)
		return;
	full = of_node_full_name(np);
	base = kbasename(full ? full : "");
	at = strchr(base, '@');
	if (at) {
		btd_copy_span(name, ncap, base, (size_t)(at - base));
		nvt_copy_text(unit, (unsigned int)ucap, at + 1);
	} else {
		nvt_copy_text(name, (unsigned int)ncap, base);
	}
	cs = of_get_property(np, "compatible", NULL);
	if (cs)
		nvt_copy_text(compat, (unsigned int)ccap, cs);
}

void begonia_touch_diag_set_spi(struct spi_device *spi, unsigned int mode,
				unsigned int max_hz, unsigned int bits_per_word)
{
	struct begonia_touch_spi_info tmp;
	struct device_node *parent = NULL;
	unsigned long flags;

	memset(&tmp, 0, sizeof(tmp));
	if (spi) {
		tmp.valid = true;
		tmp.bus_num = spi->controller ? spi->controller->bus_num : -1;
		tmp.chip_select = spi->chip_select;
		tmp.mode = mode;
		tmp.max_hz = max_hz;
		tmp.bits_per_word = bits_per_word;
		if (spi->dev.of_node) {
			btd_node_text(spi->dev.of_node, tmp.node_name,
				      sizeof(tmp.node_name), tmp.node_unit,
				      sizeof(tmp.node_unit), tmp.compatible,
				      sizeof(tmp.compatible));
			parent = of_get_parent(spi->dev.of_node);
			if (parent) {
				btd_node_text(parent, tmp.ctrl_name,
					      sizeof(tmp.ctrl_name),
					      tmp.ctrl_unit,
					      sizeof(tmp.ctrl_unit),
					      tmp.ctrl_compatible,
					      sizeof(tmp.ctrl_compatible));
				of_node_put(parent);
			}
		}
	}
	spin_lock_irqsave(&btd_lock, flags);
	btd.info.spi = tmp;
	spin_unlock_irqrestore(&btd_lock, flags);
}
EXPORT_SYMBOL_GPL(begonia_touch_diag_set_spi);

void begonia_touch_diag_set_pinctrl(bool acquired, bool active_selected,
				    bool suspend_available)
{
	unsigned long flags;

	spin_lock_irqsave(&btd_lock, flags);
	btd.info.pinctrl_acquired = acquired;
	btd.info.pinctrl_active_selected = active_selected;
	btd.info.pinctrl_suspend_available = suspend_available;
	spin_unlock_irqrestore(&btd_lock, flags);
}
EXPORT_SYMBOL_GPL(begonia_touch_diag_set_pinctrl);

void begonia_touch_diag_set_regulator(unsigned int which, bool present,
				      bool enabled, int rc, int microvolt)
{
	unsigned long flags;

	spin_lock_irqsave(&btd_lock, flags);
	if (which == 0) {
		btd.info.vddi_present = present;
		btd.info.vddi_enabled = present && enabled;
		btd.info.vddi_rc = rc;
		btd.info.vddi_uv = microvolt;
	} else {
		btd.info.avdd_present = present;
		btd.info.avdd_enabled = present && enabled;
		btd.info.avdd_rc = rc;
		btd.info.avdd_uv = microvolt;
	}
	spin_unlock_irqrestore(&btd_lock, flags);
}
EXPORT_SYMBOL_GPL(begonia_touch_diag_set_regulator);

void begonia_touch_diag_set_irq(int irq, unsigned long trigger, bool requested,
				bool enabled)
{
	unsigned long flags;

	spin_lock_irqsave(&btd_lock, flags);
	btd.info.irq = irq;
	btd.info.irq_trigger = trigger;
	btd.info.irq_requested = requested;
	btd.info.irq_enabled = requested && enabled;
	spin_unlock_irqrestore(&btd_lock, flags);
}
EXPORT_SYMBOL_GPL(begonia_touch_diag_set_irq);

void begonia_touch_diag_set_fw_selection(const char *name, const char *reason,
					 int cfg_index, unsigned int nr_cfg)
{
	unsigned long flags;

	spin_lock_irqsave(&btd_lock, flags);
	if (name)
		nvt_copy_text(btd.info.fw_selected,
			      (unsigned int)sizeof(btd.info.fw_selected), name);
	if (reason)
		nvt_copy_text(btd.info.fw_selected_reason,
			      (unsigned int)sizeof(btd.info.fw_selected_reason),
			      reason);
	btd.info.fw_cfg_selected = cfg_index;
	btd.info.fw_nr_cfg = nr_cfg;
	spin_unlock_irqrestore(&btd_lock, flags);
}
EXPORT_SYMBOL_GPL(begonia_touch_diag_set_fw_selection);

void begonia_touch_diag_set_trim_entry(int entry)
{
	unsigned long flags;

	spin_lock_irqsave(&btd_lock, flags);
	btd.info.chip_trim_entry = entry;
	spin_unlock_irqrestore(&btd_lock, flags);
}
EXPORT_SYMBOL_GPL(begonia_touch_diag_set_trim_entry);

void begonia_touch_diag_note_xfer(bool is_read, int rc, unsigned int len,
				  unsigned int actual_len)
{
	unsigned long flags;
	u64 now = btd_boottime_ns();

	spin_lock_irqsave(&btd_lock, flags);
	nvt_record_xfer(&btd.info.ladder, &btd.info.runtime,
			is_read ? 1 : 0, rc, len, actual_len, now);
	spin_unlock_irqrestore(&btd_lock, flags);
}
EXPORT_SYMBOL_GPL(begonia_touch_diag_note_xfer);

void begonia_touch_diag_note_frame(const u8 *raw, unsigned int len,
				   int decode_rc, unsigned int points,
				   unsigned int x, unsigned int y)
{
	unsigned long flags;
	u64 now = btd_boottime_ns();

	spin_lock_irqsave(&btd_lock, flags);
	nvt_record_frame(&btd.info.ladder, &btd.info.runtime, raw, len,
			 decode_rc, points, x, y, now);
	spin_unlock_irqrestore(&btd_lock, flags);
}
EXPORT_SYMBOL_GPL(begonia_touch_diag_note_frame);

void begonia_touch_diag_get(struct begonia_touch_diag_info *info)
{
	unsigned long flags;

	if (!info)
		return;
	spin_lock_irqsave(&btd_lock, flags);
	*info = btd.info;
	info->handler_registered = btd.handler_registered;
	info->handler_rc = btd.handler_rc;
	info->connected = btd.handle != NULL;
	spin_unlock_irqrestore(&btd_lock, flags);
}
EXPORT_SYMBOL_GPL(begonia_touch_diag_get);

static void btd_trail_add_locked(int x, int y)
{
	int i;
	int n = btd.info.trail_count;

	if (n > 0 && btd.info.trail_x[n - 1] == x &&
	    btd.info.trail_y[n - 1] == y)
		return;
	if (n >= BEGONIA_TOUCH_TRAIL_MAX) {
		for (i = 1; i < BEGONIA_TOUCH_TRAIL_MAX; i++) {
			btd.info.trail_x[i - 1] = btd.info.trail_x[i];
			btd.info.trail_y[i - 1] = btd.info.trail_y[i];
		}
		n = BEGONIA_TOUCH_TRAIL_MAX - 1;
	}
	btd.info.trail_x[n] = x;
	btd.info.trail_y[n] = y;
	btd.info.trail_count = n + 1;
}

/* Input core holds dev->event_lock while dispatching SYN_REPORT. Type B
 * reports only changed axes, potentially from different slots. Follow one
 * tracking ID until lift, then choose the first remaining active slot.
 */
static bool btd_sample_mt_locked(struct input_mt *mt)
{
	struct input_mt_slot *selected = NULL;
	int i;

	for (i = 0; i < mt->num_slots; i++) {
		struct input_mt_slot *slot = &mt->slots[i];

		if (!input_mt_is_active(slot))
			continue;
		if (!selected)
			selected = slot;
		if (input_mt_get_value(slot, ABS_MT_TRACKING_ID) == btd.tracking_id) {
			selected = slot;
			break;
		}
	}
	if (!selected) {
		btd.tracking_id = -1;
		return false;
	}
	btd.tracking_id = input_mt_get_value(selected, ABS_MT_TRACKING_ID);
	btd.info.last_x = input_mt_get_value(selected, ABS_MT_POSITION_X);
	btd.info.last_y = input_mt_get_value(selected, ABS_MT_POSITION_Y);
	btd.info.have_coord = true;
	return true;
}

static void btd_event(struct input_handle *handle, unsigned int type,
		      unsigned int code, int value)
{
	unsigned long flags;
	bool record = false;
	int x = 0, y = 0;

	if (type != EV_KEY && type != EV_ABS && type != EV_SYN)
		return;
	spin_lock_irqsave(&btd_lock, flags);
	if (btd.handle != handle) {
		spin_unlock_irqrestore(&btd_lock, flags);
		return;
	}
	if (type == EV_KEY && code == BTN_TOUCH) {
		btd.info.event_count++;
		if (value) {
			btd.info.touching = true;
			btd.info.down_count++;
		} else {
			if (btd.info.touching)
				btd.info.up_count++;
			btd.tracking_id = -1;
			btd.info.touching = false;
		}
	} else if (type == EV_ABS && (code == ABS_MT_POSITION_X ||
				      code == ABS_MT_POSITION_Y)) {
		btd.info.event_count++;
		if (!handle->dev->mt) {
			if (code == ABS_MT_POSITION_X)
				btd.info.last_x = value;
			else
				btd.info.last_y = value;
			btd.info.have_coord = true;
		}
	} else if (type == EV_SYN && code == SYN_REPORT) {
		if (btd.info.touching && (handle->dev->mt ?
		    btd_sample_mt_locked(handle->dev->mt) : btd.info.have_coord)) {
			btd.info.event_count++;
			btd.info.point_count++;
			x = btd.info.last_x;
			y = btd.info.last_y;
			record = true;
		}
	}
	if (record)
		btd_trail_add_locked(x, y);
	spin_unlock_irqrestore(&btd_lock, flags);
}

static bool btd_match(struct input_handler *handler, struct input_dev *dev)
{
	return test_bit(EV_KEY, dev->evbit) &&
	       test_bit(EV_ABS, dev->evbit) &&
	       test_bit(BTN_TOUCH, dev->keybit) &&
	       test_bit(ABS_MT_POSITION_X, dev->absbit) &&
	       test_bit(ABS_MT_POSITION_Y, dev->absbit);
}

static int btd_connect(struct input_handler *handler, struct input_dev *dev,
		       const struct input_device_id *id)
{
	struct input_handle *handle;
	unsigned long flags;
	int ret;

	handle = kzalloc(sizeof(*handle), GFP_KERNEL);
	if (!handle)
		return -ENOMEM;
	handle->dev = dev;
	handle->handler = handler;
	handle->name = "begonia_touch_diag";
	ret = input_register_handle(handle);
	if (ret) {
		kfree(handle);
		return ret;
	}
	ret = input_open_device(handle);
	if (ret) {
		input_unregister_handle(handle);
		kfree(handle);
		return ret;
	}
	spin_lock_irqsave(&btd_lock, flags);
	btd.handle = handle;
	btd_reset_touch_locked();
	spin_unlock_irqrestore(&btd_lock, flags);
	pr_info("begonia_touch_diag: connected to input %s\n", dev->name);
	return 0;
}

static void btd_disconnect(struct input_handle *handle)
{
	unsigned long flags;

	input_close_device(handle);
	input_unregister_handle(handle);
	spin_lock_irqsave(&btd_lock, flags);
	if (btd.handle == handle) {
		btd.handle = NULL;
		btd_reset_touch_locked();
	}
	spin_unlock_irqrestore(&btd_lock, flags);
	kfree(handle);
}

static const struct input_device_id btd_ids[] = {
	{
		.flags = INPUT_DEVICE_ID_MATCH_EVBIT |
			 INPUT_DEVICE_ID_MATCH_KEYBIT |
			 INPUT_DEVICE_ID_MATCH_ABSBIT,
		.evbit = { BIT_MASK(EV_KEY) | BIT_MASK(EV_ABS) },
		.keybit = { [BIT_WORD(BTN_TOUCH)] = BIT_MASK(BTN_TOUCH) },
		.absbit = {
			[BIT_WORD(ABS_MT_POSITION_X)] =
				BIT_MASK(ABS_MT_POSITION_X),
			[BIT_WORD(ABS_MT_POSITION_Y)] =
				BIT_MASK(ABS_MT_POSITION_Y),
		},
	},
	{ }
};
MODULE_DEVICE_TABLE(input, btd_ids);

static struct input_handler btd_handler = {
	.event = btd_event,
	.match = btd_match,
	.connect = btd_connect,
	.disconnect = btd_disconnect,
	.name = "begonia_touch_diag",
	.id_table = btd_ids,
};

static const char *btd_trigger_name(unsigned long trigger)
{
	switch (trigger & 0x0fUL) {
	case 0: return "none";
	case 1: return "edge-rising";
	case 2: return "edge-falling";
	case 3: return "edge-both";
	case 4: return "level-high";
	case 8: return "level-low";
	default: return "other";
	}
}

#ifdef CONFIG_BEGONIA_E6_TRACE
/* Persist through failed probe/devres cleanup. Never output partial DMA. */
static struct {
	int rc, status;
	unsigned int bytes;
	u8 id[6];
} e6_rows[16];
static unsigned int e6_count;
static int e6_park = -ENODATA;

void begonia_e6_trim(int rc, unsigned int bytes, int status, const u8 *id)
{
	unsigned long flags;
	unsigned int i;

	spin_lock_irqsave(&btd_lock, flags);
	i = e6_count;
	if (e6_count != UINT_MAX)
		e6_count++;
	if (i < ARRAY_SIZE(e6_rows)) {
		e6_rows[i].rc = rc;
		e6_rows[i].bytes = bytes;
		e6_rows[i].status = id ? status : -1;
		if (id)
			memcpy(e6_rows[i].id, id, 6);
	}
	spin_unlock_irqrestore(&btd_lock, flags);
}

void begonia_e6_park(int rc)
{
	WRITE_ONCE(e6_park, rc);
}

#ifdef CONFIG_BEGONIA_E71_BUS_TRACE
/* Per-source first observations: no payload, no MMIO, no dynamic allocation.
 * Rows are immutable once published. A read uses one common high water mark.
 */
#define E71_WIDTH 352
struct e71_row {
	u64 ns;
	char text[E71_WIDTH];
};
struct e71_log {
	unsigned int count, lost;
	struct e71_row *row;
	unsigned int capacity;
};
/* GPIO rows hold all seven pads, not one field per slot. SPI includes
 * bootloader resets and page changes as well as the trim transaction. */
static struct e71_row setup_rows[8], trim_rows[16], spi_rows[64],
	pmu_rows[16], outcome_rows[32];
#define E71_BANK(bank) { .row = bank, .capacity = ARRAY_SIZE(bank) }
static struct e71_log e71_log[E71_LANES] = {
	[E71_SETUP] = E71_BANK(setup_rows), [E71_TRIM] = E71_BANK(trim_rows),
	[E71_SPI] = E71_BANK(spi_rows), [E71_PMU] = E71_BANK(pmu_rows),
	[E71_OUTCOME] = E71_BANK(outcome_rows),
};
static const char * const e71_names[] = { "setup", "trim", "spi", "pmu", "outcome" };
static DEFINE_SPINLOCK(e71_lock);
static unsigned int e71_attempt;

void begonia_bus_attempt(unsigned int attempt)
{
	WRITE_ONCE(e71_attempt, attempt);
}

unsigned int begonia_bus_current(void)
{
	return READ_ONCE(e71_attempt);
}

void begonia_bus_record(enum e71_lane lane, const char *fmt, ...)
{
	struct e71_log *log;
	unsigned long flags;
	va_list args;
	int n;

	if ((unsigned int)lane >= E71_LANES)
		return;
	log = &e71_log[lane];
	spin_lock_irqsave(&e71_lock, flags);
	if (log->count < log->capacity) {
		struct e71_row *r = &log->row[log->count];

		r->ns = ktime_get_boottime_ns();
		va_start(args, fmt);
		n = vsnprintf(r->text, E71_WIDTH, fmt, args);
		va_end(args);
		if (n > 0 && n < E71_WIDTH && r->text[n - 1] == '\n') {
			log->count++;
			goto out;
		}
	}
	if (log->lost != UINT_MAX)
		log->lost++;
out:
	spin_unlock_irqrestore(&e71_lock, flags);
}

static void e71_show(struct seq_file *m)
{
	unsigned int count[E71_LANES], lost[E71_LANES], i, j;
	unsigned long flags;

	spin_lock_irqsave(&e71_lock, flags);
	for (i = 0; i < E71_LANES; i++) {
		count[i] = e71_log[i].count;
		lost[i] = e71_log[i].lost;
	}
	spin_unlock_irqrestore(&e71_lock, flags);
	for (i = 0; i < E71_LANES; i++) {
		seq_printf(m, "bus_trace lane=%u retained=%u lost=%u\n", i, count[i], lost[i]);
		for (j = 0; j < count[i]; j++) {
			const struct e71_row *r = &e71_log[i].row[j];

			seq_printf(m, "bus_sample lane=%u seq=%u ns=%llu stage=%s %s",
				   i, j + 1, r->ns, e71_names[i], r->text);
		}
	}
}
#endif

static void e6_show(struct seq_file *m)
{
	typeof(e6_rows) rows;
	unsigned int count, i;
	unsigned long flags;

	spin_lock_irqsave(&btd_lock, flags);
	count = e6_count;
	memcpy(rows, e6_rows, sizeof(rows));
	spin_unlock_irqrestore(&btd_lock, flags);
	seq_printf(m, "e6: id_only=1 split=1 trim_calls=%u park_rc=%d page=ff03ec cs_toggle=1 cmd=4e expected=11\n",
		   count, READ_ONCE(e6_park));
	if (count > ARRAY_SIZE(rows))
		seq_printf(m, "e6_lost=%u\n", count - (unsigned int)ARRAY_SIZE(rows));
	for (i = 0; i < min_t(unsigned int, count, ARRAY_SIZE(rows)); i++) {
		seq_printf(m, "e6_trim: n=%u rc=%d actual=%u ", i + 1, rows[i].rc, rows[i].bytes);
		if (rows[i].status < 0)
			seq_puts(m, "status=NA raw=NA\n");
		else
			seq_printf(m, "status=%02x raw=%6phN\n", rows[i].status, rows[i].id);
	}
}
#endif

static int btd_show(struct seq_file *m, void *v)
{
	struct begonia_touch_diag_info *pinfo;
	int i;

	pinfo = kmalloc(sizeof(*pinfo), GFP_KERNEL);
	if (!pinfo)
		return -ENOMEM;
	begonia_touch_diag_get(pinfo);
#ifdef CONFIG_BEGONIA_E6_TRACE
	e6_show(m);
#ifdef CONFIG_BEGONIA_E71_BUS_TRACE
	e71_show(m);
#endif
#endif
#define info (*pinfo)
	seq_printf(m, "driver: %s\n", info.driver[0] ? info.driver : "none");
	seq_printf(m, "driver_bound: %s (rc=%d)\n",
		   info.driver_bound ? "yes" : "no", info.driver_rc);
	seq_printf(m, "input_registered: %s\n",
		   info.input_registered ? "yes" : "no");
	seq_printf(m, "handler: %s (rc=%d) connected=%s\n",
		   info.handler_registered ? "registered" : "unregistered",
		   info.handler_rc, info.connected ? "yes" : "no");
	if (!info.fw_tried)
		seq_puts(m, "firmware: not requested yet\n");
	else
		seq_printf(m, "firmware: %s (%s rc=%d)\n",
			   info.fw_loaded ? "loaded" : "not loaded",
			   info.firmware[0] ? info.firmware : "no name",
			   info.fw_rc);
	seq_puts(m, "board: reset_gpio=");
	if (info.board_known & BEGONIA_TOUCH_BOARD_RESET_VALID)
		seq_printf(m, "%d", info.reset_gpio);
	else
		seq_puts(m, "unset");
	seq_printf(m, " claimed=%s irq_gpio=",
		   info.reset_gpio_claimed ? "yes" : "no");
	if (info.board_known & BEGONIA_TOUCH_BOARD_IRQ_VALID)
		seq_printf(m, "%d", info.irq_gpio);
	else
		seq_puts(m, "unset");
	seq_printf(m, " claimed=%s\n", info.irq_gpio_claimed ? "yes" : "no");
	seq_printf(m, "power: pinctrl_active=%s pinctrl_suspend=%s vddi=%s avdd=%s\n",
		   info.pinctrl_active_selected ? "selected" : "not_selected",
		   info.pinctrl_suspend_available ? "available" : "absent",
		   info.vddi_present ? "present" : "absent",
		   info.avdd_present ? "present" : "absent");
	if (info.chip_id_valid)
		seq_printf(m, "chip_id: %02X%02X%02X%02X%02X%02X valid=yes attempts=%u rc=%d\n",
			   info.chip_id[0], info.chip_id[1], info.chip_id[2],
			   info.chip_id[3], info.chip_id[4], info.chip_id[5],
			   info.id_attempts, info.chip_id_rc);
	else if (info.id_attempts)
		seq_printf(m, "chip_id: %02X%02X%02X%02X%02X%02X valid=no attempts=%u rc=%d\n",
			   info.chip_id[0], info.chip_id[1], info.chip_id[2],
			   info.chip_id[3], info.chip_id[4], info.chip_id[5],
			   info.id_attempts, info.chip_id_rc);
	else
		seq_puts(m, "chip_id: not_read\n");
	seq_printf(m, "id_gate: result=%s valid=%s attempts=%u rc=%d\n",
		   nvt_id_result_name(info.chip_id_result),
		   info.chip_id_valid ? "yes" : "no", info.id_attempts,
		   info.chip_id_rc);
	seq_printf(m, "touch: %s points=%u events=%u down=%u up=%u\n",
		   info.touching ? "DOWN" : "UP", info.point_count,
		   info.event_count, info.down_count, info.up_count);
	if (info.have_coord)
		seq_printf(m, "position: x=%d y=%d\n", info.last_x, info.last_y);
	else
		seq_puts(m, "position: none\n");
	seq_puts(m, "trail:");
	for (i = 0; i < info.trail_count; i++)
		seq_printf(m, " %d,%d", info.trail_x[i], info.trail_y[i]);
	seq_puts(m, "\n");
	seq_printf(m, "diagnostic: initialized=%s at_ns=%llu\n",
		   info.diag_initialized ? "yes" : "no",
		   info.diag_initialized ? info.trace.initialized_ns : 0ULL);
	seq_printf(m, "driver_registration: registered=%s rc=%d\n",
		   info.driver_registered ? "yes" : "no", info.driver_register_rc);
	seq_printf(m, "ownership: bus=%u chipselect=%u claims=%u rc=%d\n",
		   info.ownership_controller_bus, info.ownership_chip_select,
		   info.ownership_claims, info.ownership_rc);
	seq_printf(m, "transport: transfers=%u retries=%u mock=%s\n",
		   info.transport_transfers, info.transport_retries,
		   info.transport_mock ? "yes" : "no");
	seq_printf(m, "probe: state=%s active=%s attempts=%u rc=%d started_ns=%llu finished_ns=%llu deferred=%u\n",
		   nvt_trace_state_name(info.trace.probe_state),
		   info.trace.probe_active ? "yes" : "no",
		   info.trace.probe_attempts, info.trace.probe_rc,
		   info.trace.probe_started_ns, info.trace.probe_finished_ns,
		   info.trace.deferred_count);
	if (info.trace.error_count)
		seq_printf(m, "pipeline_error: count=%u first_stage=T%02d first_rc=%d first_ns=%llu last_stage=T%02d last_rc=%d last_ns=%llu\n",
			   info.trace.error_count,
			   info.trace.first_error_stage,
			   info.trace.first_error_rc, info.trace.first_error_ns,
			   info.trace.last_error_stage,
			   info.trace.last_error_rc, info.trace.last_error_ns);
	else
		seq_puts(m, "pipeline_error: count=0 first=none last=none\n");
	for (i = 0; i < NVT_TOUCH_STAGE_COUNT; i++) {
		const struct nvt_stage_record *s = &info.trace.stage[i];

		seq_printf(m, "stage T%02d: %s state=%s rc=%d attempts=%u deferred=%u errors=%u first_error=%d last_error=%d at_ns=%llu first_error_ns=%llu last_error_ns=%llu detail=%s\n",
			   i, nvt_stage_name(i), nvt_trace_state_name(s->state),
			   s->rc, s->attempts, s->deferred_count,
			   s->error_count, s->first_error, s->last_error,
			   s->timestamp_ns, s->first_error_ns,
			   s->last_error_ns,
			   s->detail[0] ? s->detail : "none");
	}
	/* P2 task ladder (separate numbering from the legacy "stage Txx"). */
	seq_puts(m, "ladder: task T00..T17 status=PASS|FAIL|SKIP|RUNNING|UNKNOWN timestamps=ktime_get_boottime_ns\n");
	for (i = 0; i < NVT_LADDER_STEP_COUNT; i++) {
		const struct nvt_ladder_step_record *s = &info.ladder.step[i];

		seq_printf(m, "ladder T%02d: %s status=%s errno=%d at_ns=%llu first_ns=%llu reason=%s\n",
			   i, nvt_ladder_step_name(i),
			   nvt_ladder_status_name(s->status), s->rc,
			   s->timestamp_ns, s->first_ns,
			   s->reason[0] ? s->reason : "none");
	}
	seq_printf(m, "ladder_clock: source=ktime_get_boottime_ns initialized_ns=%llu valid=%s\n",
		   info.ladder.initialized_ns,
		   nvt_ladder_valid(&info.ladder) ? "yes" : "no");
	seq_printf(m, "spi: valid=%s controller_bus=%d chip_select=%u mode=0x%x max_frequency=%u bits_per_word=%u node=%s@%s compatible=%s controller_node=%s@%s controller_compatible=%s\n",
		   info.spi.valid ? "yes" : "no", info.spi.bus_num,
		   info.spi.chip_select, info.spi.mode, info.spi.max_hz,
		   info.spi.bits_per_word,
		   info.spi.node_name[0] ? info.spi.node_name : "unset",
		   info.spi.node_unit[0] ? info.spi.node_unit : "unset",
		   info.spi.compatible[0] ? info.spi.compatible : "unset",
		   info.spi.ctrl_name[0] ? info.spi.ctrl_name : "unset",
		   info.spi.ctrl_unit[0] ? info.spi.ctrl_unit : "unset",
		   info.spi.ctrl_compatible[0] ?
			   info.spi.ctrl_compatible : "unset");
	seq_printf(m, "pinctrl: devm_acquired=%s active_state=pmx_ts_active:%s suspend_state=pmx_ts_suspend:%s\n",
		   info.pinctrl_acquired ? "yes" : "no",
		   info.pinctrl_active_selected ? "selected" : "not_selected",
		   info.pinctrl_suspend_available ? "available" : "unavailable");
	seq_printf(m, "regulators: vddi=%s enabled=%s uV=%d rc=%d avdd=%s enabled=%s uV=%d rc=%d\n",
		   info.vddi_present ? "present" : "absent",
		   info.vddi_enabled ? "yes" : "no", info.vddi_uv,
		   info.vddi_rc, info.avdd_present ? "present" : "absent",
		   info.avdd_enabled ? "yes" : "no", info.avdd_uv,
		   info.avdd_rc);
	if (info.board_known & BEGONIA_TOUCH_BOARD_RESET_VALID)
		seq_printf(m, "reset_gpio: gpio=%d claimed=%s polarity=active_low driver=low_assert_high_release\n",
			   info.reset_gpio,
			   info.reset_gpio_claimed ? "yes" : "no");
	else
		seq_puts(m, "reset_gpio: gpio=unset claimed=no polarity=n/a\n");
	seq_printf(m, "irq: number=%d trigger=%s(0x%lx) requested=%s enabled=%s\n",
		   info.irq, btd_trigger_name(info.irq_trigger),
		   info.irq_trigger, info.irq_requested ? "yes" : "no",
		   info.irq_enabled ? "yes" : "no");
	if (info.chip_id_valid || info.id_attempts)
		seq_printf(m, "chip: raw=%02X%02X%02X%02X%02X%02X valid=%s trim_entry=%d id_gate=%s attempts=%u rc=%d\n",
			   info.chip_id[0], info.chip_id[1], info.chip_id[2],
			   info.chip_id[3], info.chip_id[4], info.chip_id[5],
			   info.chip_id_valid ? "yes" : "no",
			   info.chip_trim_entry,
			   nvt_id_result_name(info.chip_id_result),
			   info.id_attempts, info.chip_id_rc);
	else
		seq_puts(m, "chip: raw=not_read valid=no trim_entry=-1 id_gate=not_read attempts=0 rc=0\n");
	seq_printf(m, "firmware_select: name=%s reason=%s cfg_index=%d configs=%u\n",
		   info.fw_selected[0] ? info.fw_selected : "none",
		   info.fw_selected_reason[0] ? info.fw_selected_reason :
						"not_selected",
		   info.fw_cfg_selected, info.fw_nr_cfg);
	seq_printf(m, "firmware_request: name=%s tried=%s loaded=%s rc=%d search=/vendor/firmware,/lib/firmware\n",
		   info.firmware[0] ? info.firmware :
		   (info.fw_selected[0] ? info.fw_selected : "none"),
		   info.fw_tried ? "yes" : "no",
		   info.fw_loaded ? "yes" : "no", info.fw_rc);
	seq_printf(m, "events: frames=%u touches=%u errors=%u crc_errors=%u short_reads=%u timeouts=%u transfers=%u\n",
		   info.runtime.frames, info.runtime.touches,
		   info.runtime.errors, info.runtime.crc_errors,
		   info.runtime.short_reads, info.runtime.timeouts,
		   info.runtime.transfers);
	if (info.runtime.last_frame_valid) {
		unsigned int j;

		seq_printf(m, "last_frame: len=%u hex=",
			   info.runtime.last_frame_len);
		for (j = 0; j < info.runtime.last_frame_len; j++)
			seq_printf(m, "%02x", info.runtime.last_frame[j]);
		seq_printf(m, " decode_ok=%s\n",
			   info.runtime.last_decode_ok ? "yes" : "no");
	} else {
		seq_puts(m, "last_frame: none\n");
	}
	if (info.runtime.last_coord_valid)
		seq_printf(m, "last_coords: x=%u y=%u points=%u\n",
			   info.runtime.last_x, info.runtime.last_y,
			   info.runtime.last_points);
	else
		seq_printf(m, "last_coords: none (last_points=%u)\n",
			   info.runtime.last_points);
	seq_puts(m, "crc_note: point frames carry no CRC field; crc_errors counts only explicit frame CRC rejections (none produced)\n");
#undef info
	kfree(pinfo);
	return 0;
}

static int btd_proc_open(struct inode *inode, struct file *file)
{
	return single_open(file, btd_show, NULL);
}

static const struct proc_ops btd_proc_ops = {
	.proc_open = btd_proc_open,
	.proc_read = seq_read,
	.proc_lseek = seq_lseek,
	.proc_release = single_release,
};

static int __init begonia_touch_diag_init(void)
{
	int ret;

	begonia_touch_diag_early_init();
	btd.handler_rc = 0;
	ret = input_register_handler(&btd_handler);
	btd.handler_registered = (ret == 0);
	btd.handler_rc = ret;
	if (ret) {
		pr_err("begonia_touch_diag: input_register_handler failed: %d\n",
		       ret);
		return ret;
	}
	if (!proc_create("begonia_touch_diag", 0444, NULL, &btd_proc_ops)) {
		pr_warn("begonia_touch_diag: proc entry unavailable\n");
	}
	pr_info("begonia_touch_diag: input handler registered\n");
	return 0;
}
static int __init begonia_touch_diag_early_initcall(void)
{
	begonia_touch_diag_early_init();
	return 0;
}

postcore_initcall(begonia_touch_diag_early_initcall);
module_init(begonia_touch_diag_init);
MODULE_LICENSE("GPL");
