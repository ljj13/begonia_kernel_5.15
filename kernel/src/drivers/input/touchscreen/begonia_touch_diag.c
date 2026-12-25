// SPDX-License-Identifier: GPL-2.0-only
/*
 * begonia_touch_diag.c - independent touch input diagnostic interface.
 *
 * Registers a passive input_handler that opens matching multitouch input
 * devices and records coordinates/trail plus Novatek driver binding and
 * firmware status.  It never changes the touch driver's behaviour and
 * exposes a read-only /proc/begonia_touch_diag view.
 */
#include <linux/bitops.h>
#include <linux/input.h>
#include <linux/kernel.h>
#include <linux/module.h>
#include <linux/proc_fs.h>
#include <linux/seq_file.h>
#include <linux/slab.h>
#include <linux/spinlock.h>
#include <linux/string.h>
#include <linux/timekeeping.h>

#include <linux/begonia_touch_diag.h>

struct begonia_touch_ctx {
	spinlock_t lock;
	struct input_handle *handle;
	struct begonia_touch_diag_info info;
	bool handler_registered;
	int handler_rc;
};

static DEFINE_SPINLOCK(btd_lock);
static struct begonia_touch_ctx btd;

static void btd_reset_touch_locked(void)
{
	int i;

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

	spin_lock_irqsave(&btd_lock, flags);
	if (!btd.info.diag_initialized) {
		nvt_trace_init(&btd.info.trace, now);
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

static void btd_event(struct input_handle *handle, unsigned int type,
		      unsigned int code, int value)
{
	unsigned long flags;
	bool record = false;
	int x = 0, y = 0;

	if (type != EV_KEY && type != EV_ABS && type != EV_SYN)
		return;
	spin_lock_irqsave(&btd_lock, flags);
	if (!btd.handle) {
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
			btd.info.touching = false;
		}
	} else if (type == EV_ABS && (code == ABS_MT_POSITION_X ||
				      code == ABS_MT_POSITION_Y)) {
		btd.info.event_count++;
		if (code == ABS_MT_POSITION_X)
			btd.info.last_x = value;
		else
			btd.info.last_y = value;
		btd.info.have_coord = true;
	} else if (type == EV_SYN && code == SYN_REPORT) {
		if (btd.info.touching && btd.info.have_coord) {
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
	if (btd.handle == handle)
		btd.handle = NULL;
	btd_reset_touch_locked();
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

static int btd_show(struct seq_file *m, void *v)
{
	struct begonia_touch_diag_info *pinfo;
	int i;

	pinfo = kmalloc(sizeof(*pinfo), GFP_KERNEL);
	if (!pinfo)
		return -ENOMEM;
	begonia_touch_diag_get(pinfo);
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
