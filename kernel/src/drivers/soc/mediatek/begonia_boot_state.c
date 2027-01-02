/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * begonia_boot_state.c - unified boot status framework for the Xiaomi MT6785
 * begonia GKI port (P3-C.9.3).
 *
 * The state table and message ring are fixed-size static objects protected by
 * one spinlock.  Updates format into small stack buffers and sanitize the
 * text before taking the lock, so the locked section is a bounded copy.  No
 * function in the update path calls printk.  The text layout is documented in
 * include/linux/begonia_boot_state.h.
 */
#include <linux/begonia_boot_state.h>
#include <linux/compiler.h>
#include <linux/cpumask.h>
#include <linux/errno.h>
#include <linux/export.h>
#include <linux/init.h>
#include <linux/kernel.h>
#include <linux/ktime.h>
#include <linux/mm.h>
#include <linux/printk.h>
#include <linux/spinlock.h>
#include <linux/stdarg.h>
#include <linux/string.h>

#ifdef CONFIG_PROC_FS
#include <linux/proc_fs.h>
#include <linux/seq_file.h>
#ifdef CONFIG_BEGONIA_DIS_SAMPLE
#include "mt6785-dis-sample.h"
#include "mt6785-dis-pll.h"
#ifdef CONFIG_BEGONIA_DIS_INHERIT_PIN
#include "mt6785-dis-controller.h"
#endif

static void mt6785_dis_pll_show(struct seq_file *m)
{
	struct of_phandle_args args = { .args_count = 1, .args = { TOP_MUX_MM } };
	struct dis_pll_sample s = {};
	struct resource res;
	struct clk *mm;
	u32 cells;
	int ret = -ENODEV;

	if (!capable(CAP_SYS_RAWIO))
		return;
	args.np = of_find_compatible_node(NULL, NULL, "mediatek,mt6785-topckgen");
	if (!args.np) {
		args.np = of_find_node_by_path("/topckgen@10000000");
		if (!args.np || !of_device_is_compatible(args.np, "mediatek,topckgen"))
			goto out;
	}
	ret = -EINVAL;
	if (!of_device_is_available(args.np) ||
	    of_property_count_u32_elems(args.np, "#clock-cells") != 1 ||
	    of_property_read_u32(args.np, "#clock-cells", &cells) || cells != 1 ||
	    of_address_to_resource(args.np, 0, &res) || res.start != 0x10000000 ||
	    resource_type(&res) != IORESOURCE_MEM || resource_size(&res) != 0x1000)
		goto out;
	mm = of_clk_get_from_provider(&args);
	if (IS_ERR(mm)) {
		ret = PTR_ERR(mm);
		goto out;
	}
	ret = dis_pll_check(mm, &s);
	clk_put(mm);
out:
	of_node_put(args.np);
	seq_printf(m, "dis_pll_v1 rc=%d en=%u power=%u pcw=%x div=%u votes=%u ",
		   ret, s.en, s.power, s.pcw, s.div, s.votes);
	seq_printf(m, "input=%lu programmed=%lu ccf=%lu\n", s.input, s.programmed, s.ccf);
}
#endif
#endif

static const char * const begonia_boot_subsys_names[BEGONIA_BOOT_SUBSYS_COUNT] = {
	[BEGONIA_BOOT_SUBSYS_CPU_SMP] = "cpu_smp",
	[BEGONIA_BOOT_SUBSYS_MEMORY] = "memory",
	[BEGONIA_BOOT_SUBSYS_PINCTRL] = "pinctrl",
	[BEGONIA_BOOT_SUBSYS_PMIC] = "pmic",
	[BEGONIA_BOOT_SUBSYS_REGULATOR] = "regulator",
	[BEGONIA_BOOT_SUBSYS_WATCHDOG] = "watchdog",
	[BEGONIA_BOOT_SUBSYS_UFS_PHY] = "ufs_phy",
	[BEGONIA_BOOT_SUBSYS_UFS_LINK] = "ufs_link",
	[BEGONIA_BOOT_SUBSYS_UFS_LUN] = "ufs_lun",
	[BEGONIA_BOOT_SUBSYS_GPT] = "gpt",
	[BEGONIA_BOOT_SUBSYS_USB_PHY] = "usb_phy",
	[BEGONIA_BOOT_SUBSYS_MTU3] = "mtu3",
	[BEGONIA_BOOT_SUBSYS_UDC] = "udc",
	[BEGONIA_BOOT_SUBSYS_DISPLAY] = "display",
	[BEGONIA_BOOT_SUBSYS_ANDROID_INIT] = "android_init",
	[BEGONIA_BOOT_SUBSYS_UART] = "uart",
	[BEGONIA_BOOT_SUBSYS_DT_FIXUP] = "dt_fixup",
};

static const char * const begonia_boot_state_names[] = {
	[BEGONIA_BOOT_NOT_STARTED] = "NOT_STARTED",
	[BEGONIA_BOOT_INITIALIZING] = "INITIALIZING",
	[BEGONIA_BOOT_READY] = "READY",
	[BEGONIA_BOOT_DEFERRED] = "DEFERRED",
	[BEGONIA_BOOT_FAILED] = "FAILED",
	[BEGONIA_BOOT_UNVERIFIED] = "UNVERIFIED",
};

static struct begonia_boot_wdt_status begonia_wdt_status = {
	.last_ping_ms = ~(u64)0,
};

struct begonia_boot_state_data {
	u32 event_seq;
	u32 msg_seq;
	u32 stage_id;
	u32 wdt_ping_count;
	u64 stage_ts_ms;
	int last_errno;
	struct begonia_boot_record records[BEGONIA_BOOT_SUBSYS_MAX];
	struct begonia_boot_message messages[BEGONIA_BOOT_MSG_MAX];
};

static DEFINE_SPINLOCK(begonia_boot_state_lock);
static struct begonia_boot_state_data begonia_boot_state;

/*
 * Set exactly once by timekeeping_init() after CLOCK_MONOTONIC is readable.
 * setup_arch() runs begonia_dt_compat_early_fixup() - and therefore the first
 * boot_state updates - before timekeeping_init(); at that point
 * tk_core.timekeeper.tkr_mono.clock is still NULL and ktime_get() would
 * dereference it in tk_clock_read().  Early events are therefore timestamped
 * BEGONIA_BOOT_TS_UNKNOWN and the clocksource is not touched at all until the
 * gate below has been opened by the timekeeping core.
 */
static bool begonia_boot_time_ready;

void begonia_boot_state_time_ready(void)
{
	smp_store_release(&begonia_boot_time_ready, true);
}
EXPORT_SYMBOL_GPL(begonia_boot_state_time_ready);

bool begonia_boot_state_time_is_ready(void)
{
	return smp_load_acquire(&begonia_boot_time_ready);
}
EXPORT_SYMBOL_GPL(begonia_boot_state_time_is_ready);

u64 begonia_boot_now_ms(void)
{
	if (!begonia_boot_state_time_is_ready())
		return BEGONIA_BOOT_TS_UNKNOWN;
	return (u64)ktime_to_ms(ktime_get());
}
EXPORT_SYMBOL_GPL(begonia_boot_now_ms);

/* Keep every stored string single-line and printable ASCII. */
static void begonia_boot_sanitize(char *s)
{
	unsigned char *p = (unsigned char *)s;

	for (; *p; p++) {
		if (*p < 0x20 || *p > 0x7e)
			*p = ' ';
	}
}

static void begonia_boot_vformat(char *dst, size_t len, const char *fmt,
				 va_list ap)
{
	if (!len)
		return;
	/*
	 * Records and messages are copied as fixed-size objects.  Clear the
	 * whole destination first so bytes after the terminator are always
	 * deterministic zeroes and never stale stack contents.
	 */
	memset(dst, 0, len);
	if (!fmt)
		return;
	vscnprintf(dst, len, fmt, ap);
	begonia_boot_sanitize(dst);
}

unsigned int begonia_boot_state_subsys_count(void)
{
	return BEGONIA_BOOT_SUBSYS_COUNT;
}
EXPORT_SYMBOL_GPL(begonia_boot_state_subsys_count);

const char *begonia_boot_state_subsys_name(enum begonia_boot_subsystem subsystem)
{
	if ((unsigned int)subsystem >= BEGONIA_BOOT_SUBSYS_COUNT)
		return "unknown";
	return begonia_boot_subsys_names[subsystem];
}
EXPORT_SYMBOL_GPL(begonia_boot_state_subsys_name);

const char *begonia_boot_state_state_name(enum begonia_boot_state_value state)
{
	if ((unsigned int)state >= ARRAY_SIZE(begonia_boot_state_names))
		return "UNKNOWN";
	return begonia_boot_state_names[state];
}
EXPORT_SYMBOL_GPL(begonia_boot_state_state_name);

const char *begonia_boot_state_stage_name(u32 stage_id)
{
	switch (stage_id) {
	case BEGONIA_BOOT_STAGE_NONE:
		return "none";
	case BEGONIA_BOOT_STAGE_EARLY:
		return "early";
	case BEGONIA_BOOT_STAGE_CORE:
		return "core";
	case BEGONIA_BOOT_STAGE_POSTCORE:
		return "postcore";
	case BEGONIA_BOOT_STAGE_ARCH:
		return "arch";
	case BEGONIA_BOOT_STAGE_SUBSYS:
		return "subsys";
	case BEGONIA_BOOT_STAGE_FS:
		return "fs";
	case BEGONIA_BOOT_STAGE_DEVICE:
		return "device";
	case BEGONIA_BOOT_STAGE_LATE:
		return "late";
	case BEGONIA_BOOT_STAGE_INIT_EXEC:
		return "init_exec";
	case BEGONIA_BOOT_STAGE_ANDROID_INIT:
		return "android_init";
	default:
		return "unknown";
	}
}
EXPORT_SYMBOL_GPL(begonia_boot_state_stage_name);

void begonia_boot_state_set(enum begonia_boot_subsystem subsystem,
			    enum begonia_boot_state_value state, int err,
			    const char *fmt, ...)
{
	char detail[BEGONIA_BOOT_DETAIL_LEN];
	struct begonia_boot_record *rec;
	unsigned long flags;
	va_list ap;
	u64 ts;

	if ((unsigned int)subsystem >= BEGONIA_BOOT_SUBSYS_COUNT)
		return;

	va_start(ap, fmt);
	begonia_boot_vformat(detail, sizeof(detail), fmt, ap);
	va_end(ap);

	if ((unsigned int)state > BEGONIA_BOOT_UNVERIFIED) {
		state = BEGONIA_BOOT_UNVERIFIED;
		if (!err)
			err = -EINVAL;
	}
	/* A green row always has to be error-free. */
	if (state == BEGONIA_BOOT_READY && err)
		state = BEGONIA_BOOT_FAILED;

	ts = begonia_boot_now_ms();
	spin_lock_irqsave(&begonia_boot_state_lock, flags);
	rec = &begonia_boot_state.records[subsystem];
	rec->subsystem = subsystem;
	rec->state = state;
	rec->stage_id = begonia_boot_state.stage_id;
	rec->err = err;
	rec->timestamp_ms = ts;
	rec->recorded = true;
	memcpy(rec->detail, detail, sizeof(rec->detail));
	if (err)
		begonia_boot_state.last_errno = err;
	begonia_boot_state.event_seq++;
	spin_unlock_irqrestore(&begonia_boot_state_lock, flags);
}
EXPORT_SYMBOL_GPL(begonia_boot_state_set);

void begonia_boot_state_stage(u32 stage_id)
{
	unsigned long flags;
	u64 ts = begonia_boot_now_ms();

	spin_lock_irqsave(&begonia_boot_state_lock, flags);
	begonia_boot_state.stage_id = stage_id;
	begonia_boot_state.stage_ts_ms = ts;
	begonia_boot_state.event_seq++;
	spin_unlock_irqrestore(&begonia_boot_state_lock, flags);
}
EXPORT_SYMBOL_GPL(begonia_boot_state_stage);

void begonia_boot_state_msg(const char *fmt, ...)
{
	char text[BEGONIA_BOOT_MSG_LEN];
	struct begonia_boot_message *msg;
	unsigned long flags;
	va_list ap;
	u32 seq;
	u64 ts;

	va_start(ap, fmt);
	begonia_boot_vformat(text, sizeof(text), fmt, ap);
	va_end(ap);

	ts = begonia_boot_now_ms();
	spin_lock_irqsave(&begonia_boot_state_lock, flags);
	seq = ++begonia_boot_state.msg_seq;
	if (!seq)
		seq = begonia_boot_state.msg_seq = 1;
	msg = &begonia_boot_state.messages[(seq - 1) % BEGONIA_BOOT_MSG_MAX];
	msg->seq = seq;
	msg->timestamp_ms = ts;
	memcpy(msg->text, text, sizeof(msg->text));
	begonia_boot_state.event_seq++;
	spin_unlock_irqrestore(&begonia_boot_state_lock, flags);
}
EXPORT_SYMBOL_GPL(begonia_boot_state_msg);

int begonia_boot_state_get(enum begonia_boot_subsystem subsystem,
			   struct begonia_boot_record *out)
{
	struct begonia_boot_record *rec;
	unsigned long flags;

	if (!out || (unsigned int)subsystem >= BEGONIA_BOOT_SUBSYS_COUNT)
		return -EINVAL;

	memset(out, 0, sizeof(*out));
	out->subsystem = subsystem;
	out->state = BEGONIA_BOOT_NOT_STARTED;

	spin_lock_irqsave(&begonia_boot_state_lock, flags);
	rec = &begonia_boot_state.records[subsystem];
	if (rec->recorded)
		*out = *rec;
	spin_unlock_irqrestore(&begonia_boot_state_lock, flags);
	out->subsystem = subsystem;
	return 0;
}
EXPORT_SYMBOL_GPL(begonia_boot_state_get);

static u32 begonia_boot_message_count_locked(void)
{
	if (begonia_boot_state.msg_seq > BEGONIA_BOOT_MSG_MAX)
		return BEGONIA_BOOT_MSG_MAX;
	return begonia_boot_state.msg_seq;
}

int begonia_boot_state_get_message(unsigned int index,
				   struct begonia_boot_message *out)
{
	struct begonia_boot_message *msg;
	unsigned long flags;
	u32 count, oldest, slot;

	if (!out)
		return -EINVAL;

	spin_lock_irqsave(&begonia_boot_state_lock, flags);
	count = begonia_boot_message_count_locked();
	if (index >= count) {
		spin_unlock_irqrestore(&begonia_boot_state_lock, flags);
		return -ENOENT;
	}
	oldest = begonia_boot_state.msg_seq - count + 1;
	slot = (oldest - 1 + index) % BEGONIA_BOOT_MSG_MAX;
	msg = &begonia_boot_state.messages[slot];
	*out = *msg;
	spin_unlock_irqrestore(&begonia_boot_state_lock, flags);
	return 0;
}
EXPORT_SYMBOL_GPL(begonia_boot_state_get_message);

unsigned int begonia_boot_state_message_count(void)
{
	unsigned long flags;
	u32 count;

	spin_lock_irqsave(&begonia_boot_state_lock, flags);
	count = begonia_boot_message_count_locked();
	spin_unlock_irqrestore(&begonia_boot_state_lock, flags);
	return count;
}
EXPORT_SYMBOL_GPL(begonia_boot_state_message_count);

void begonia_boot_state_get_meta(struct begonia_boot_meta *out)
{
	unsigned long flags;

	if (!out)
		return;
	memset(out, 0, sizeof(*out));
	spin_lock_irqsave(&begonia_boot_state_lock, flags);
	out->event_seq = begonia_boot_state.event_seq;
	out->msg_seq = begonia_boot_state.msg_seq;
	out->stage_id = begonia_boot_state.stage_id;
	out->stage_ts_ms = begonia_boot_state.stage_ts_ms;
	out->message_count = begonia_boot_message_count_locked();
	out->last_errno = begonia_boot_state.last_errno;
	out->wdt_ping_count = begonia_boot_state.wdt_ping_count;
	spin_unlock_irqrestore(&begonia_boot_state_lock, flags);
}
EXPORT_SYMBOL_GPL(begonia_boot_state_get_meta);

u32 begonia_boot_state_event_seq(void)
{
	unsigned long flags;
	u32 seq;

	spin_lock_irqsave(&begonia_boot_state_lock, flags);
	seq = begonia_boot_state.event_seq;
	spin_unlock_irqrestore(&begonia_boot_state_lock, flags);
	return seq;
}
EXPORT_SYMBOL_GPL(begonia_boot_state_event_seq);

void begonia_boot_state_wdt_ping(void)
{
	struct begonia_boot_record *rec;
	unsigned long flags;
	u64 ts = begonia_boot_now_ms();

	spin_lock_irqsave(&begonia_boot_state_lock, flags);
	begonia_wdt_status.last_ping_ms = ts;
	begonia_wdt_status.last_result = 0;
	begonia_wdt_status.active = true;
	strscpy(begonia_wdt_status.worker, "hrtimer+worker pinging",
		sizeof(begonia_wdt_status.worker));
	begonia_boot_state.wdt_ping_count++;
	if (begonia_boot_state.wdt_ping_count == 0)
		begonia_boot_state.wdt_ping_count = 1;
	rec = &begonia_boot_state.records[BEGONIA_BOOT_SUBSYS_WATCHDOG];
	if (!rec->recorded || rec->state != BEGONIA_BOOT_READY) {
		rec->subsystem = BEGONIA_BOOT_SUBSYS_WATCHDOG;
		rec->state = BEGONIA_BOOT_READY;
		rec->stage_id = begonia_boot_state.stage_id;
		rec->err = 0;
		rec->timestamp_ms = ts;
		rec->recorded = true;
		memset(rec->detail, 0, sizeof(rec->detail));
		scnprintf(rec->detail, sizeof(rec->detail),
			  "ping ok (#%u)", begonia_boot_state.wdt_ping_count);
		begonia_boot_state.event_seq++;
	}
	spin_unlock_irqrestore(&begonia_boot_state_lock, flags);
}
EXPORT_SYMBOL_GPL(begonia_boot_state_wdt_ping);

void begonia_boot_state_wdt_update(bool hw_running, u32 timeout_ms,
				   u32 max_hw_heartbeat_ms, int last_result,
				   const char *worker)
{
	unsigned long flags;

	spin_lock_irqsave(&begonia_boot_state_lock, flags);
	begonia_wdt_status.hw_running = hw_running;
	begonia_wdt_status.timeout_ms = timeout_ms;
	begonia_wdt_status.max_hw_heartbeat_ms = max_hw_heartbeat_ms;
	begonia_wdt_status.last_result = last_result;
	begonia_wdt_status.active = timeout_ms != 0;
	if (worker)
		strscpy(begonia_wdt_status.worker, worker, sizeof(begonia_wdt_status.worker));
	begonia_boot_state.event_seq++;
	spin_unlock_irqrestore(&begonia_boot_state_lock, flags);
}
EXPORT_SYMBOL_GPL(begonia_boot_state_wdt_update);

void begonia_boot_state_get_wdt(struct begonia_boot_wdt_status *out)
{
	unsigned long flags;

	if (!out)
		return;
	spin_lock_irqsave(&begonia_boot_state_lock, flags);
	*out = begonia_wdt_status;
	out->ping_count = begonia_boot_state.wdt_ping_count;
	spin_unlock_irqrestore(&begonia_boot_state_lock, flags);
}
EXPORT_SYMBOL_GPL(begonia_boot_state_get_wdt);

u64 begonia_boot_state_last_wdt_ping_ms(void)
{
	return READ_ONCE(begonia_wdt_status.last_ping_ms);
}
EXPORT_SYMBOL_GPL(begonia_boot_state_last_wdt_ping_ms);


static int begonia_boot_format_record(char *buf, size_t size,
				      const struct begonia_boot_record *rec)
{
	return scnprintf(buf, size, "subsystem %s %s %d %llu %u %s\n",
			 begonia_boot_state_subsys_name(rec->subsystem),
			 begonia_boot_state_state_name(rec->state),
			 rec->err, (unsigned long long)rec->timestamp_ms,
			 rec->stage_id, rec->detail);
}

static int begonia_boot_format_message(char *buf, size_t size,
				       const struct begonia_boot_message *msg)
{
	return scnprintf(buf, size, "message %u %llu %s\n", msg->seq,
			 (unsigned long long)msg->timestamp_ms, msg->text);
}

static int begonia_boot_format_meta(char *buf, size_t size,
				    const struct begonia_boot_meta *meta)
{
	return scnprintf(buf, size,

			 "meta event_seq=%u msg_seq=%u stage_id=%u stage=%s stage_ts_ms=%llu last_errno=%d wdt_pings=%u\n",
			 meta->event_seq, meta->msg_seq, meta->stage_id,
			 begonia_boot_state_stage_name(meta->stage_id),
			 (unsigned long long)meta->stage_ts_ms,
			 meta->last_errno, meta->wdt_ping_count);
}

int begonia_boot_state_format(char *buf, size_t size)
{
	struct begonia_boot_meta meta;
	struct begonia_boot_record rec;
	struct begonia_boot_message msg;
	unsigned int i, count;
	size_t pos = 0;
	int n;

	if (!buf || !size)
		return 0;
	buf[0] = '\0';

#define BEGONIA_BOOT_APPEND(...)					\
	do {								\
		if (pos + 1 < size) {					\
			n = scnprintf(buf + pos, size - pos, __VA_ARGS__);	\
			if (n > 0)					\
				pos += n;				\
		}							\
	} while (0)

	begonia_boot_state_get_meta(&meta);
	BEGONIA_BOOT_APPEND("# begonia-boot-state v1\n");
	n = begonia_boot_format_meta(buf + pos, size - pos, &meta);
	if (n > 0)
		pos += n;

	count = begonia_boot_state_subsys_count();
	for (i = 0; i < count && pos + 1 < size; i++) {
		if (begonia_boot_state_get(i, &rec))
			continue;
		n = begonia_boot_format_record(buf + pos, size - pos, &rec);
		if (n > 0)
			pos += n;
	}
	for (i = 0; i < meta.message_count && pos + 1 < size; i++) {
		if (begonia_boot_state_get_message(i, &msg))
			break;
		n = begonia_boot_format_message(buf + pos, size - pos, &msg);
		if (n > 0)
			pos += n;
	}
#undef BEGONIA_BOOT_APPEND
	return (int)strlen(buf);
}
EXPORT_SYMBOL_GPL(begonia_boot_state_format);

#ifdef CONFIG_PROC_FS
static int begonia_boot_state_proc_show(struct seq_file *m, void *v)
{
	struct begonia_boot_meta meta;
	struct begonia_boot_record rec;
	struct begonia_boot_message msg;
	unsigned int i, count;

	begonia_boot_state_get_meta(&meta);
	seq_puts(m, "# begonia-boot-state v1\n");
	seq_printf(m,

		   "meta event_seq=%u msg_seq=%u stage_id=%u stage=%s stage_ts_ms=%llu last_errno=%d wdt_pings=%u\n",
		   meta.event_seq, meta.msg_seq, meta.stage_id,
		   begonia_boot_state_stage_name(meta.stage_id),
		   (unsigned long long)meta.stage_ts_ms, meta.last_errno,
		   meta.wdt_ping_count);

	count = begonia_boot_state_subsys_count();
	for (i = 0; i < count; i++) {
		if (begonia_boot_state_get(i, &rec))
			continue;
		seq_printf(m, "subsystem %s %s %d %llu %u %s\n",
			   begonia_boot_state_subsys_name(rec.subsystem),
			   begonia_boot_state_state_name(rec.state),
			   rec.err, (unsigned long long)rec.timestamp_ms,
			   rec.stage_id, rec.detail);
	}
	for (i = 0; i < meta.message_count; i++) {
		if (begonia_boot_state_get_message(i, &msg))
			break;
		seq_printf(m, "message %u %llu %s\n", msg.seq,
			   (unsigned long long)msg.timestamp_ms, msg.text);
	}
#ifdef CONFIG_BEGONIA_DIS_SAMPLE
	mt6785_dis_sample_show(m);
	mt6785_dis_pll_show(m);
#ifdef CONFIG_BEGONIA_DIS_INHERIT_PIN
	seq_printf(m, "dis_pin_v1 rc=%d\n", mt6785_dis_inherit_result());
	mt6785_mm_hold_show(m);
	mt6785_mm_bus_show(m);
#ifdef CONFIG_BEGONIA_MM_SMI_GATE
	mt6785_mm_clk_show(m);
	mt6785_mm_power_show(m);
	mt6785_mm_smi_show(m);
#endif
#endif
#endif
	return 0;
}
#endif

static unsigned int begonia_boot_state_count(enum begonia_boot_state_value *states)
{
	struct begonia_boot_record rec;
	unsigned int i, n = 0;

	for (i = 0; i < BEGONIA_BOOT_SUBSYS_COUNT; i++) {
		if (begonia_boot_state_get(i, &rec) || !rec.recorded)
			continue;
		if ((unsigned int)rec.state < BEGONIA_BOOT_UNVERIFIED + 1)
			states[rec.state]++;
		n++;
	}
	return n;
}

void begonia_boot_state_dump_printk(void)
{
	struct begonia_boot_meta meta;
	struct begonia_boot_record rec;
	struct begonia_boot_message msg;
	unsigned int i, count;

	begonia_boot_state_get_meta(&meta);
	pr_info("begonia-boot-state: v1 event_seq=%u stage=%s(%u) stage_ts_ms=%llu last_errno=%d wdt_pings=%u msgs=%u\n",
		meta.event_seq, begonia_boot_state_stage_name(meta.stage_id),
		meta.stage_id, (unsigned long long)meta.stage_ts_ms,
		meta.last_errno, meta.wdt_ping_count, meta.message_count);

	count = begonia_boot_state_subsys_count();
	for (i = 0; i < count; i++) {
		if (begonia_boot_state_get(i, &rec) || !rec.recorded)
			continue;
		pr_info("begonia-boot-state: subsystem %s %s errno=%d ts_ms=%llu stage=%u%s%.*s\n",
			begonia_boot_state_subsys_name(rec.subsystem),
			begonia_boot_state_state_name(rec.state), rec.err,
			(unsigned long long)rec.timestamp_ms, rec.stage_id,
			rec.detail[0] ? " " : "", BEGONIA_BOOT_DETAIL_LEN - 1,
			rec.detail);
	}
	for (i = 0; i < meta.message_count; i++) {
		if (begonia_boot_state_get_message(i, &msg))
			break;
		pr_info("begonia-boot-state: message %u ts_ms=%llu%s%.*s\n",
			msg.seq, (unsigned long long)msg.timestamp_ms,
			msg.text[0] ? " " : "", BEGONIA_BOOT_MSG_LEN - 1,
			msg.text);
	}
}
EXPORT_SYMBOL_GPL(begonia_boot_state_dump_printk);

static const char *begonia_boot_unverified_detail(unsigned int subsys)
{
	switch (subsys) {
	case BEGONIA_BOOT_SUBSYS_GPT:
		return "GPT partition scan not observed";
	case BEGONIA_BOOT_SUBSYS_USB_PHY:
		return "no USB PHY evidence";
	case BEGONIA_BOOT_SUBSYS_MTU3:
		return "no MTU3 probe evidence";
	case BEGONIA_BOOT_SUBSYS_UDC:
		return "no UDC probe evidence";
	case BEGONIA_BOOT_SUBSYS_ANDROID_INIT:
		return "userspace init not observed";
	case BEGONIA_BOOT_SUBSYS_UART:
		return "UART probe not observed";
	default:
		return "not observed by kernel";
	}
}

/*
 * Record the two evidence rows the framework can sample directly at
 * late_initcall time: SMP bring-up and managed memory availability.
 */
static void __init begonia_boot_sample_resources(void)
{
	unsigned int online = num_online_cpus();
	unsigned int possible = nr_cpu_ids;
	unsigned long total_pages = totalram_pages();
	long avail_pages = si_mem_available();
	unsigned long long total_mb;
	unsigned long long avail_mb;

	if (possible > 0 && online >= possible) {
		begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_CPU_SMP,
				       BEGONIA_BOOT_READY, 0,
				       "%u/%u CPUs online", online, possible);
	} else if (online > 0) {
		begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_CPU_SMP,
				       BEGONIA_BOOT_DEFERRED, 0,
				       "%u/%u CPUs online (partial)",
				       online, possible);
	} else {
		begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_CPU_SMP,
				       BEGONIA_BOOT_FAILED, -ENODEV,
				       "no online CPU reported");
	}

	total_mb = ((unsigned long long)total_pages * PAGE_SIZE) >> 20;
	if (!total_pages) {
		begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_MEMORY,
				       BEGONIA_BOOT_FAILED, -ENOMEM,
				       "totalram_pages reports no managed RAM");
	} else if (avail_pages <= 0) {
		begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_MEMORY,
				       BEGONIA_BOOT_DEFERRED, 0,
				       "total %llu MiB, available 0 MiB",
				       total_mb);
	} else {
		avail_mb = ((unsigned long long)avail_pages * PAGE_SIZE) >> 20;
		begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_MEMORY,
				       BEGONIA_BOOT_READY, 0,
				       "total %llu MiB, available %llu MiB",
				       total_mb, avail_mb);
	}
}

static void __init begonia_boot_mark_unverified(void)
{
	struct begonia_boot_record *rec;
	unsigned long flags;
	unsigned int i;
	bool changed = false;
	u64 ts = begonia_boot_now_ms();

	spin_lock_irqsave(&begonia_boot_state_lock, flags);
	for (i = 0; i < BEGONIA_BOOT_SUBSYS_COUNT; i++) {
		rec = &begonia_boot_state.records[i];
		if (rec->recorded)
			continue;
		rec->subsystem = i;
		rec->state = BEGONIA_BOOT_UNVERIFIED;
		rec->stage_id = begonia_boot_state.stage_id;
		rec->err = 0;
		rec->timestamp_ms = ts;
		rec->recorded = true;
		scnprintf(rec->detail, sizeof(rec->detail), "%s",
			  begonia_boot_unverified_detail(i));
		changed = true;
	}
	if (changed)
		begonia_boot_state.event_seq++;
	spin_unlock_irqrestore(&begonia_boot_state_lock, flags);
}

static int __init begonia_boot_state_late_init(void)
{
	enum begonia_boot_state_value states[BEGONIA_BOOT_UNVERIFIED + 1] = { 0 };
	struct begonia_boot_meta meta;
	unsigned int recorded;

	begonia_boot_sample_resources();
	begonia_boot_mark_unverified();
#ifdef CONFIG_PROC_FS
	proc_create_single("begonia_boot_state", 0444, NULL,
			   begonia_boot_state_proc_show);
#endif
	recorded = begonia_boot_state_count(states);
	begonia_boot_state_get_meta(&meta);
	pr_info("begonia-boot-state: summary recorded=%u/%u ready=%u deferred=%u failed=%u unverified=%u msgs=%u stage=%s last_errno=%d wdt_pings=%u\n",
		recorded, BEGONIA_BOOT_SUBSYS_COUNT,
		states[BEGONIA_BOOT_READY], states[BEGONIA_BOOT_DEFERRED],
		states[BEGONIA_BOOT_FAILED], states[BEGONIA_BOOT_UNVERIFIED],
		meta.message_count, begonia_boot_state_stage_name(meta.stage_id),
		meta.last_errno, meta.wdt_ping_count);
	return 0;
}
late_initcall(begonia_boot_state_late_init);
