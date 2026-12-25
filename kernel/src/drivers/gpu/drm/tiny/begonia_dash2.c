// SPDX-License-Identifier: GPL-2.0-only
/*
 * begonia_dash2.c - P3-E.8 Dashboard 2.0 simpledrm glue.
 *
 * Renders the shared pure renderer (dash2_render.c) into simpledrm's generic
 * fbdev XRGB8888 shadow buffer at 1 Hz: the header band (uptime, heartbeat)
 * is redrawn every second, and a full repaint is done only when a state finger-
 * print (any non-time field) changes.  Uses no native DRM, panel or DSI path.
 */
#include <linux/ctype.h>
#include <linux/errno.h>
#include <linux/fb.h>
#include <linux/jiffies.h>
#include <linux/kernel.h>
#include <linux/ktime.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/power_supply.h>
#include <linux/proc_fs.h>
#include <linux/seq_file.h>
#include <linux/slab.h>
#include <linux/spinlock.h>
#include <linux/string.h>
#include <linux/uaccess.h>
#include <linux/utsname.h>
#include <generated/utsrelease.h>
#include <linux/workqueue.h>
#include <drm/drm_device.h>
#include <drm/drm_fb_helper.h>
#include <drm/drm_fourcc.h>
#include <drm/drm_print.h>
#include <linux/math.h>
#include <linux/begonia_boot_state.h>
#include <linux/begonia_regulator_diag.h>
#include "begonia_fbtest.h"
#include "begonia_dash2.h"
#include <linux/begonia_touch_diag.h>

#define DASH2_TICK_MS		1000

#ifdef CONFIG_BEGONIA_BATTERY
extern const char *begonia_battery_probe_stage(void);
#else
static inline const char *begonia_battery_probe_stage(void)
{
	return "BAT disabled (CONFIG_BEGONIA_BATTERY=n)";
}
#endif

struct dash2_usb_slot {
	enum begonia_d2_st st;
	char value[48];
};

struct dash2_ctx {
	struct delayed_work work;
	struct drm_device *dev;
	struct fb_info *info;
	u32 *shadow;
	unsigned int width, height, pitch;
	u32 format;
	bool active;
	u64 heartbeat;
	u32 last_hash;
	bool have_hash;
	struct begonia_d2_state st;
	/* written from proc context under lock */
	struct dash2_usb_slot usb[15];
	char boot_mode[80];
	char milestones[200];
	char blocking[80];
	/* work-context snapshots */
	struct dash2_usb_slot snap[15];
	spinlock_t lock;
};

static struct dash2_ctx dctx;

static void dash2_trim(char *p)
{
	size_t n;
	char *s = p;

	while (*s == ' ' || *s == '\t')
		s++;
	if (s != p)
		memmove(p, s, strlen(s) + 1);
	n = strlen(p);
	while (n && (p[n - 1] == ' ' || p[n - 1] == '\t' || p[n - 1] == '\r' ||
		     p[n - 1] == '\n'))
		p[--n] = 0;
}

static void dash2_append(char *dst, size_t cap, const char *what)
{
	size_t l = strlen(dst);
	char sep[2] = " ";

	if (l && dst[l - 1] == ':')
		sep[0] = 0;
	if (l + strlen(what) + 2 >= cap)
		return;
	if (l)
		strlcat(dst, sep[0] ? sep : "", cap);
	strlcat(dst, what, cap);
}

/* One line command: Dnn STATE text | BM text | M text | E text | B text */
static void dash2_proc_line(char *line)
{
	unsigned int idx;
	char state[24];
	char *p = line, *sp;
	enum begonia_d2_st st;

	dash2_trim(p);
	if (!p[0])
		return;
	if (p[0] == 'D' && isdigit(p[1]) && isdigit(p[2]) && p[3] == ' ') {
		idx = (unsigned int)(p[1] - '0') * 10 + (unsigned int)(p[2] - '0');
		if (idx >= 15)
			return;
		sp = p + 4;
		while (*sp == ' ')
			sp++;
		{
			char *e = sp;

			while (*e && *e != ' ')
				e++;
			if ((size_t)(e - sp) >= sizeof(state))
				return;
			memcpy(state, sp, e - sp);
			state[e - sp] = 0;
			while (*e == ' ')
				e++;
			if (!strcmp(state, "PASS"))
				st = BEGONIA_D2_PASS;
			else if (!strcmp(state, "FAIL"))
				st = BEGONIA_D2_FAIL;
			else if (!strcmp(state, "WAIT") || !strcmp(state, "WAITING"))
				st = BEGONIA_D2_WAIT;
			else if (!strcmp(state, "NOT_ENABLED"))
				st = BEGONIA_D2_NOT_ENABLED;
			else
				st = BEGONIA_D2_UNKNOWN;
			spin_lock(&dctx.lock);
			dctx.usb[idx].st = st;
			strscpy(dctx.usb[idx].value, *e ? e : state,
				sizeof(dctx.usb[idx].value));
			spin_unlock(&dctx.lock);
		}
		return;
	}
	if (!strncmp(p, "BM ", 3)) {
		spin_lock(&dctx.lock);
		strscpy(dctx.boot_mode, p + 3, sizeof(dctx.boot_mode));
		spin_unlock(&dctx.lock);
		return;
	}
	if (!strncmp(p, "M ", 2)) {
		spin_lock(&dctx.lock);
		dash2_append(dctx.milestones, sizeof(dctx.milestones), p + 2);
		spin_unlock(&dctx.lock);
		return;
	}
	if (!strncmp(p, "B ", 2)) {
		spin_lock(&dctx.lock);
		strscpy(dctx.blocking, p + 2, sizeof(dctx.blocking));
		spin_unlock(&dctx.lock);
		return;
	}
	if (!strncmp(p, "E ", 2))
		begonia_boot_state_msg("init: %s", p + 2);
}

static int begonia_dash2_proc_show(struct seq_file *m, void *v)
{
	seq_puts(m, "usb D00..D14 stage states; BM/M/E/B boot mode, milestones, events, blocking\n");
	return 0;
}

static int begonia_dash2_proc_open(struct inode *inode, struct file *file)
{
	return single_open(file, begonia_dash2_proc_show, NULL);
}

static ssize_t begonia_dash2_proc_write(struct file *file, const char __user *ubuf,
					size_t count, loff_t *ppos)
{
	char buf[256];
	char *p, *nl;

	if (count == 0 || count >= sizeof(buf))
		return -EINVAL;
	if (copy_from_user(buf, ubuf, count))
		return -EFAULT;
	buf[count] = 0;
	p = buf;
	while (p && *p) {
		nl = strchrnul(p, '\n');
		if (*nl)
			*nl++ = 0;
		dash2_proc_line(p);
		p = nl;
	}
	return count;
}

static const struct proc_ops begonia_dash2_proc_ops = {
	.proc_open = begonia_dash2_proc_open,
	.proc_read = seq_read,
	.proc_write = begonia_dash2_proc_write,
	.proc_lseek = seq_lseek,
	.proc_release = single_release,
};

static struct proc_dir_entry *dash2_proc;

static const char *state_str(enum begonia_d2_st st)
{
	switch (st) {
	case BEGONIA_D2_PASS: return "PASS";
	case BEGONIA_D2_FAIL: return "FAIL";
	case BEGONIA_D2_WAIT: return "WAIT";
	case BEGONIA_D2_NOT_ENABLED: return "NOT_ENABLED";
	default: return "UNKNOWN";
	}
}

#ifdef CONFIG_BEGONIA_DASH2_UFS
static enum begonia_d2_st sub_state(enum begonia_boot_subsystem sub,
				       enum begonia_d2_st fallback)
{
	struct begonia_boot_record r;

	if (begonia_boot_state_get(sub, &r) || !r.recorded)
		return fallback;
	switch (r.state) {
	case BEGONIA_BOOT_READY: return BEGONIA_D2_PASS;
	case BEGONIA_BOOT_FAILED: return BEGONIA_D2_FAIL;
	case BEGONIA_BOOT_DEFERRED: return BEGONIA_D2_WAIT;
	case BEGONIA_BOOT_INITIALIZING: return BEGONIA_D2_WAIT;
	case BEGONIA_BOOT_UNVERIFIED: return BEGONIA_D2_PASS;
	default: return BEGONIA_D2_UNKNOWN;
	}
}
#endif

static u32 fnv_str(u32 h, const char *s)
{
	if (!s)
		s = "";
	while (*s) {
		h ^= (u8)*s++;
		h *= 16777619u;
	}
	h ^= 0xff;
	h *= 16777619u;
	return h;
}

static u32 fnv_u32(u32 h, u32 v)
{
	int i;

	for (i = 0; i < 4; i++) {
		h ^= (v >> (i * 8)) & 0xff;
		h *= 16777619u;
	}
	return h;
}

/* Fingerprint every field except uptime and heartbeat (which are time). */
static u32 dash2_fingerprint(const struct begonia_d2_state *s)
{
	u32 h = 2166136261u;
	int i;

	h = fnv_str(h, s->image_name); h = fnv_str(h, s->build_id);
	h = fnv_str(h, s->boot_mode); h = fnv_str(h, s->milestones);
	h = fnv_str(h, s->hw_timeout); h = fnv_str(h, s->ping_count);
	h = fnv_str(h, s->last_ping); h = fnv_str(h, s->last_result);
	h = fnv_str(h, s->worker);
	h = fnv_str(h, s->batt_present); h = fnv_str(h, s->batt_voltage);
	h = fnv_str(h, s->batt_current); h = fnv_str(h, s->batt_capacity);
	h = fnv_str(h, s->batt_temp); h = fnv_str(h, s->charger);
	h = fnv_str(h, s->usb_online); h = fnv_str(h, s->batt_probe);
	h = fnv_str(h, s->ufs_phy); h = fnv_str(h, s->ufs_hce);
	h = fnv_str(h, s->ufs_link); h = fnv_str(h, s->ufs_lun);
	h = fnv_str(h, s->ufs_gpt); h = fnv_str(h, s->ufs_block);
	h = fnv_str(h, s->ufs_err);
	h = fnv_str(h, s->usb_phy); h = fnv_str(h, s->usb_mtu3);
	h = fnv_str(h, s->usb_udc); h = fnv_str(h, s->usb_gadget);
	h = fnv_str(h, s->usb_configured); h = fnv_str(h, s->usb_host);
	for (i = 0; i < BEGONIA_DASH2_STAGES; i++)
		h = fnv_str(h, s->stage[i]);
	for (i = 0; i < 8; i++)
		h = fnv_str(h, s->android[i]);
	for (i = 0; i < BEGONIA_DASH2_EVENTS; i++)
		h = fnv_str(h, s->event[i]);
	h = fnv_str(h, s->blocking); h = fnv_str(h, s->last_errno);
	h = fnv_str(h, s->reboot_src); h = fnv_str(h, s->power_err);
	h = fnv_str(h, s->reg_registered); h = fnv_str(h, s->reg_enabled);
	h = fnv_str(h, s->reg_always_on); h = fnv_str(h, s->reg_consumers);
	h = fnv_str(h, s->reg_cleanup_pending); h = fnv_str(h, s->reg_cleanup_started);
	h = fnv_str(h, s->reg_cleanup_completed); h = fnv_str(h, s->reg_last_name);
	h = fnv_str(h, s->reg_last_action); h = fnv_str(h, s->reg_last_rc);
	h = fnv_str(h, s->reg_vs1); h = fnv_str(h, s->reg_vs2); h = fnv_str(h, s->reg_vcore);
	h = fnv_str(h, s->touch_driver); h = fnv_str(h, s->touch_point);
	h = fnv_str(h, s->touch_trail); h = fnv_str(h, s->touch_events);
	h = fnv_u32(h, (u32)s->touch_diag_state);
	h = fnv_u32(h, (u32)s->reg_state); h = fnv_u32(h, (u32)s->reg_vs1_state);
	h = fnv_u32(h, (u32)s->reg_vs2_state); h = fnv_u32(h, (u32)s->reg_vcore_state);
	h = fnv_u32(h, (u32)s->hw_running_state);
	h = fnv_u32(h, (u32)s->active_state);
	h = fnv_u32(h, (u32)s->wdt_state);
	h = fnv_u32(h, (u32)s->batt_state);
	h = fnv_u32(h, (u32)s->ufs_state);
	h = fnv_u32(h, (u32)s->usb_state);
	h = fnv_u32(h, (u32)s->android_state);
	for (i = 0; i < BEGONIA_DASH2_STAGES; i++)
		h = fnv_u32(h, (u32)s->stage_state[i]);
	for (i = 0; i < 8; i++)
		h = fnv_u32(h, (u32)s->android_state_item[i]);
	for (i = 0; i < BEGONIA_DASH2_EVENTS; i++)
		h = fnv_u32(h, (u32)s->event_state[i]);
	h = fnv_u32(h, (u32)s->reboot_state);
	h = fnv_u32(h, (u32)s->power_err_state);
	h = fnv_u32(h, (u32)s->usb_online_state);
	return h;
}

/*
 * Refresh scratch.  dash2_refresh() runs only from the single system_wq work
 * item that also serialises dash2_paint(); nothing else reads these.  The
 * four vendor snapshots used to be ~2.7 KB of stack per refresh tick.
 */
#ifdef CONFIG_BEGONIA_REGULATOR_DIAG
static enum begonia_d2_st begonia_reg_diag_d2_state(unsigned int state)
{
	switch (state) {
	case BEGONIA_REG_STATE_ENABLED:
		return BEGONIA_D2_PASS;
	case BEGONIA_REG_STATE_DISABLED:
		return BEGONIA_D2_WAIT;
	case BEGONIA_REG_STATE_UNAVAILABLE:
		return BEGONIA_D2_NOT_ENABLED;
	default:
		return BEGONIA_D2_UNKNOWN;
	}
}
#endif /* CONFIG_BEGONIA_REGULATOR_DIAG */

static struct {
	struct begonia_boot_meta meta;
	struct begonia_boot_wdt_status w;
	struct begonia_regulator_diag_status rs;
	struct begonia_touch_diag_info ti;
} dash2_refresh_scratch;

static void dash2_refresh(struct dash2_ctx *c)
{
	struct begonia_d2_state *s = &c->st;
	struct begonia_boot_meta *meta = &dash2_refresh_scratch.meta;
	struct begonia_boot_wdt_status *w = &dash2_refresh_scratch.w;
	int i;
	u64 now_ms;
	static char buf_up[40], buf_hb[40], buf_ping[40];
	static char buf_wt[40], buf_lp[40];
	static char buf_mode[96], buf_mile[220], buf_blk[96];
	static char buf_rb[96], buf_errno[40], buf_pwrerr[40];
	static char evbuf[8][96];

	begonia_boot_state_get_meta(meta);
	begonia_boot_state_get_wdt(w);
	begonia_dash2_render_defaults(s);
	s->image_name = "begonia v21";
	snprintf(buf_up, sizeof(buf_up), "build: %s", UTS_RELEASE);
	s->build_id = buf_up;
	now_ms = begonia_boot_now_ms();
	if (now_ms == BEGONIA_BOOT_TS_UNKNOWN) {
		snprintf(buf_up, sizeof(buf_up), "uptime: -- (time not ready)");
		s->uptime = buf_up;
	} else {
		snprintf(buf_up, sizeof(buf_up), "uptime: %llu s", now_ms / 1000);
		s->uptime = buf_up;
	}
	snprintf(buf_hb, sizeof(buf_hb), "heartbeat: %llu", c->heartbeat);
	s->heartbeat = buf_hb;

	spin_lock(&c->lock);
	snprintf(buf_mode, sizeof(buf_mode), "%s",
		 c->boot_mode[0] ? c->boot_mode : "boot: UNKNOWN");
	snprintf(buf_mile, sizeof(buf_mile), "milestones: %s",
		 c->milestones[0] ? c->milestones : "--");
	snprintf(buf_blk, sizeof(buf_blk), "%s", c->blocking);
	memcpy(c->snap, c->usb, sizeof(c->snap));
	spin_unlock(&c->lock);
	s->boot_mode = buf_mode;
	s->milestones = buf_mile;
	s->blocking = buf_blk[0] && strcmp(buf_blk, "none") ? buf_blk : "";

	/* WATCHDOG */
	s->hw_running_state = w->hw_running ? BEGONIA_D2_PASS : BEGONIA_D2_UNKNOWN;
	s->active_state = w->active ? BEGONIA_D2_PASS : BEGONIA_D2_UNKNOWN;
	s->wdt_state = w->timeout_ms ? BEGONIA_D2_PASS : BEGONIA_D2_UNKNOWN;
	snprintf(buf_wt, sizeof(buf_wt), "%u ms / max %u ms", w->timeout_ms,
		 w->max_hw_heartbeat_ms);
	s->hw_timeout = buf_wt;
	snprintf(buf_ping, sizeof(buf_ping), "%u", w->ping_count);
	s->ping_count = buf_ping;
	if (w->last_ping_ms == BEGONIA_BOOT_TS_UNKNOWN) {
		snprintf(buf_lp, sizeof(buf_lp), "no ping yet");
	} else if (now_ms == BEGONIA_BOOT_TS_UNKNOWN) {
		snprintf(buf_lp, sizeof(buf_lp), "at %llu s", w->last_ping_ms / 1000);
	} else {
		snprintf(buf_lp, sizeof(buf_lp), "%llu s (age %llu s)",
			 w->last_ping_ms / 1000, (now_ms - w->last_ping_ms) / 1000);
	}
	s->last_ping = buf_lp;
	if (w->last_result)
		snprintf(buf_ping, sizeof(buf_ping), "error rc=%d", w->last_result);
	else if (w->ping_count)
		snprintf(buf_ping, sizeof(buf_ping), "ok");
	else
		snprintf(buf_ping, sizeof(buf_ping), "--");
	s->last_result = buf_ping;
	if (!w->timeout_ms) {
		s->worker = "not registered";
		s->wdt_state = BEGONIA_D2_UNKNOWN;
	} else if (!w->ping_count) {
		s->worker = "hrtimer armed, no ping yet";
	} else {
		s->worker = w->worker[0] ? w->worker : "hrtimer+worker pinging";
	}
	if (w->last_ping_ms != BEGONIA_BOOT_TS_UNKNOWN &&
	    now_ms != BEGONIA_BOOT_TS_UNKNOWN &&
	    now_ms - w->last_ping_ms > 4 * 16000ULL) {
		s->wdt_state = BEGONIA_D2_WAIT;
		s->last_result = "STALLED > 64 s";
		s->worker = "hrtimer/worker stuck";
	}

	/* POWER */
	s->batt_probe = begonia_battery_probe_stage();
#ifdef CONFIG_BEGONIA_BATTERY
	{
	struct power_supply *psy;
	union power_supply_propval v;
	int ret;
	static char buf_v[36], buf_cur[48], buf_cap[32], buf_temp[40], buf_pres[32];

	psy = power_supply_get_by_name("battery");
	if (!psy) {
		s->batt_state = BEGONIA_D2_WAIT;
		s->batt_present = "no battery power_supply yet";
		s->batt_voltage = "N/A";
		s->batt_current = "N/A";
		s->batt_capacity = "N/A";
		s->batt_temp = "N/A";
	} else {
		int have_any = 0, have_err = 0;

		ret = power_supply_get_property(psy, POWER_SUPPLY_PROP_PRESENT, &v);
		if (!ret) {
			snprintf(buf_pres, sizeof(buf_pres), "%s", v.intval ? "yes" : "no");
			have_any = 1;
		} else {
			snprintf(buf_pres, sizeof(buf_pres), "unknown (err %d)", ret);
			have_err = 1;
		}
		s->batt_present = buf_pres;
		ret = power_supply_get_property(psy, POWER_SUPPLY_PROP_VOLTAGE_NOW, &v);
		if (!ret) {
			snprintf(buf_v, sizeof(buf_v), "%d mV", v.intval / 1000);
			have_any = 1;
		} else {
			snprintf(buf_v, sizeof(buf_v), "read error (%d)", ret);
			have_err = 1;
		}
		s->batt_voltage = buf_v;
		ret = power_supply_get_property(psy, POWER_SUPPLY_PROP_CURRENT_NOW, &v);
		if (!ret) {
			snprintf(buf_cur, sizeof(buf_cur), "%d uA (%s)", v.intval,
				 v.intval > 0 ? "charging" : (v.intval < 0 ? "discharging" : "idle"));
		} else {
			snprintf(buf_cur, sizeof(buf_cur), "unavailable (%d)", ret);
			have_err = 1;
		}
		s->batt_current = buf_cur;
		ret = power_supply_get_property(psy, POWER_SUPPLY_PROP_CAPACITY, &v);
		if (!ret) {
			snprintf(buf_cap, sizeof(buf_cap), "%d %%", v.intval);
			have_any = 1;
		} else {
			snprintf(buf_cap, sizeof(buf_cap), "unavailable (%d)", ret);
			have_err = 1;
		}
		s->batt_capacity = buf_cap;
		ret = power_supply_get_property(psy, POWER_SUPPLY_PROP_TEMP, &v);
		if (!ret) {
			int av = v.intval % 10;

			if (av < 0)
				av = -av;
			snprintf(buf_temp, sizeof(buf_temp), "%d.%d C", v.intval / 10, av);
		} else {
			snprintf(buf_temp, sizeof(buf_temp), "N/A (no source, -ENODATA)");
		}
		s->batt_temp = buf_temp;
		power_supply_put(psy);
		s->batt_state = have_any ? BEGONIA_D2_PASS :
				(have_err ? BEGONIA_D2_FAIL : BEGONIA_D2_WAIT);
	}
	}
#else
	s->batt_state = BEGONIA_D2_NOT_ENABLED;
	s->batt_present = "NOT_ENABLED";
	s->batt_voltage = "N/A";
	s->batt_current = "N/A";
	s->batt_capacity = "N/A";
	s->batt_temp = "N/A";
#endif
	s->charger = "UNKNOWN (no charger driver)";
	s->usb_online = "NOT_ENABLED";
	s->usb_online_state = BEGONIA_D2_NOT_ENABLED;

	/* REGULATOR (P3-C.15) */
#ifdef CONFIG_BEGONIA_REGULATOR_DIAG
	{
		struct begonia_regulator_diag_status *rs = &dash2_refresh_scratch.rs;
		static char br_reg[48], br_en[48], br_ao[48], br_cons[48];
		static char br_pend[48], br_start[64], br_done[64];
		static char br_last[40], br_act[40], br_rc[24];
		static char br_vs1[24], br_vs2[24], br_vcore[24];

		begonia_reg_diag_get(rs);
		s->reg_state = rs->registered ? BEGONIA_D2_PASS : BEGONIA_D2_WAIT;
		snprintf(br_reg, sizeof(br_reg), "%u rails", rs->registered);
		snprintf(br_en, sizeof(br_en), "%u rails", rs->enabled);
		snprintf(br_ao, sizeof(br_ao), "%u rails", rs->always_on);
		snprintf(br_cons, sizeof(br_cons), "%u supplies", rs->consumers);
		if (rs->cleanup_pending)
			snprintf(br_pend, sizeof(br_pend), "scheduled (30 s after late_initcall_sync)");
		else
			snprintf(br_pend, sizeof(br_pend), "%s", rs->cleanup_started ? "no (entered)" : "no");
		if (rs->cleanup_started)
			snprintf(br_start, sizeof(br_start), "%llu ms", rs->cleanup_started_ms);
		else
			snprintf(br_start, sizeof(br_start), "no");
		if (rs->cleanup_completed)
			snprintf(br_done, sizeof(br_done), "%llu ms (elapsed %llu ms)",
				 rs->cleanup_completed_ms,
				 rs->cleanup_completed_ms - rs->cleanup_started_ms);
		else
			snprintf(br_done, sizeof(br_done), "no");
		snprintf(br_last, sizeof(br_last), "%s",
			 rs->last_regulator[0] ? rs->last_regulator : "--");
		snprintf(br_act, sizeof(br_act), "%s",
			 rs->last_action[0] ? rs->last_action : "--");
		snprintf(br_rc, sizeof(br_rc), "%d", rs->last_rc);
		s->reg_registered = br_reg;
		s->reg_enabled = br_en;
		s->reg_always_on = br_ao;
		s->reg_consumers = br_cons;
		s->reg_cleanup_pending = br_pend;
		s->reg_cleanup_started = br_start;
		s->reg_cleanup_completed = br_done;
		s->reg_last_name = br_last;
		s->reg_last_action = br_act;
		s->reg_last_rc = br_rc;
		snprintf(br_vs1, sizeof(br_vs1), "%s rc=%d", begonia_reg_diag_state_text(rs->vs1_state), rs->vs1_rc);
		snprintf(br_vs2, sizeof(br_vs2), "%s rc=%d", begonia_reg_diag_state_text(rs->vs2_state), rs->vs2_rc);
		snprintf(br_vcore, sizeof(br_vcore), "%s rc=%d", begonia_reg_diag_state_text(rs->vcore_state), rs->vcore_rc);
		s->reg_vs1 = br_vs1;
		s->reg_vs2 = br_vs2;
		s->reg_vcore = br_vcore;
		s->reg_vs1_state = begonia_reg_diag_d2_state(rs->vs1_state);
		s->reg_vs2_state = begonia_reg_diag_d2_state(rs->vs2_state);
		s->reg_vcore_state = begonia_reg_diag_d2_state(rs->vcore_state);
	}
#else
	s->reg_state = BEGONIA_D2_NOT_ENABLED;
	s->reg_registered = "NOT_ENABLED";
	s->reg_enabled = "NOT_ENABLED";
	s->reg_always_on = "NOT_ENABLED";
	s->reg_consumers = "NOT_ENABLED";
	s->reg_cleanup_pending = "NOT_ENABLED";
	s->reg_cleanup_started = "NOT_ENABLED";
	s->reg_cleanup_completed = "NOT_ENABLED";
	s->reg_last_name = "NOT_ENABLED";
	s->reg_last_action = "NOT_ENABLED";
	s->reg_last_rc = "NOT_ENABLED";
#endif

	/* TOUCH (P3-G.8) */
#ifdef CONFIG_BEGONIA_TOUCH_DIAG
	{
		struct begonia_touch_diag_info *ti = &dash2_refresh_scratch.ti;
		static char bt_drv[100], bt_pt[72], bt_trail[96], bt_ev[80];
		int k;

		begonia_touch_diag_get(ti);
		if (!ti->handler_registered) {
			s->touch_diag_state = ti->handler_rc ? BEGONIA_D2_FAIL : BEGONIA_D2_WAIT;
			snprintf(bt_drv, sizeof(bt_drv), "input handler not registered (rc=%d)",
				 ti->handler_rc);
		} else if (!ti->driver_bound) {
			s->touch_diag_state = BEGONIA_D2_WAIT;
			snprintf(bt_drv, sizeof(bt_drv), "%s not bound (rc=%d)",
				 ti->driver[0] ? ti->driver : "novatek", ti->driver_rc);
		} else if (!ti->connected) {
			s->touch_diag_state = BEGONIA_D2_WAIT;
			snprintf(bt_drv, sizeof(bt_drv), "%s bound, no input device yet", ti->driver);
		} else if (!ti->fw_loaded) {
			s->touch_diag_state = BEGONIA_D2_WAIT;
			snprintf(bt_drv, sizeof(bt_drv), "%s fw %s (rc=%d)",
				 ti->driver, ti->fw_tried ? "not loaded" : "not tried", ti->fw_rc);
		} else {
			s->touch_diag_state = BEGONIA_D2_PASS;
			snprintf(bt_drv, sizeof(bt_drv), "%s ready", ti->driver);
		}
		s->touch_driver = bt_drv;
		if (ti->have_coord)
			snprintf(bt_pt, sizeof(bt_pt), "x=%d y=%d %s", ti->last_x,
				 ti->last_y, ti->touching ? "DOWN" : "UP");
		else
			snprintf(bt_pt, sizeof(bt_pt), "no position yet");
		s->touch_point = bt_pt;
		bt_trail[0] = 0;
		for (k = 0; k < ti->trail_count; k++) {
			size_t used = strlen(bt_trail);
			snprintf(bt_trail + used, sizeof(bt_trail) - used,
				 "%s%d,%d", k ? " " : "", ti->trail_x[k], ti->trail_y[k]);
		}
		s->touch_trail = ti->trail_count ? bt_trail : "no trail yet";
		snprintf(bt_ev, sizeof(bt_ev), "points=%u events=%u down=%u up=%u",
			 ti->point_count, ti->event_count, ti->down_count, ti->up_count);
		s->touch_events = bt_ev;
	}
#else
	s->touch_diag_state = BEGONIA_D2_NOT_ENABLED;
	s->touch_driver = "NOT_ENABLED";
	s->touch_point = "NOT_ENABLED";
	s->touch_trail = "NOT_ENABLED";
	s->touch_events = "NOT_ENABLED";
#endif

	/* STORAGE */
#ifdef CONFIG_BEGONIA_DASH2_UFS
	s->ufs_state = sub_state(BEGONIA_BOOT_SUBSYS_UFS_LINK, BEGONIA_D2_WAIT);
	s->ufs_phy = state_str(sub_state(BEGONIA_BOOT_SUBSYS_UFS_PHY, BEGONIA_D2_WAIT));
	s->ufs_link = state_str(sub_state(BEGONIA_BOOT_SUBSYS_UFS_LINK, BEGONIA_D2_WAIT));
	s->ufs_lun = state_str(sub_state(BEGONIA_BOOT_SUBSYS_UFS_LUN, BEGONIA_D2_WAIT));
#else
	s->ufs_state = BEGONIA_D2_NOT_ENABLED;
#endif
	/* USB */
	{
		int any = 0, fail = 0, allpass = 1;

		for (i = 0; i < 15; i++) {
			enum begonia_d2_st st = c->snap[i].st;

			s->stage_state[i] = st;
			s->stage[i] = c->snap[i].value[0] ? c->snap[i].value : state_str(st);
			if (st != BEGONIA_D2_NOT_ENABLED) {
				any = 1;
				if (st == BEGONIA_D2_FAIL)
					fail = 1;
				if (st != BEGONIA_D2_PASS)
					allpass = 0;
			}
		}
		if (!any) {
			s->usb_state = BEGONIA_D2_NOT_ENABLED;
		} else if (fail) {
			s->usb_state = BEGONIA_D2_FAIL;
		} else {
			s->usb_state = allpass ? BEGONIA_D2_PASS : BEGONIA_D2_WAIT;
		}
		s->usb_phy = s->stage[0];
		s->usb_mtu3 = s->stage[1];
		s->usb_udc = s->stage[2];
		s->usb_gadget = s->stage[7];
		s->usb_configured = s->stage[6];
		s->usb_host = s->stage[9];
	}
	/* ANDROID: independent initramfs does not start Android. */
	for (i = 0; i < 8; i++) {
		s->android_state_item[i] = BEGONIA_D2_NOT_ENABLED;
		s->android[i] = "NOT_ENABLED";
	}
	/* EVENTS */
	{
		unsigned int n = begonia_boot_state_message_count();
		unsigned int need = 8;
		unsigned int start = n > need ? n - need : 0;
		unsigned int j;
		struct begonia_boot_message msg;

		for (j = 0; j < 8; j++) {
			s->event_state[j] = BEGONIA_D2_NOT_ENABLED;
			s->event[j] = "--";
		}
		for (i = 0; i < 8 && start + (unsigned int)i < n; i++) {
			if (!begonia_boot_state_get_message(start + i, &msg)) {
				s->event_state[i] = BEGONIA_D2_PASS;
				snprintf(evbuf[i], sizeof(evbuf[i]), "%llums %s",
					 msg.timestamp_ms == BEGONIA_BOOT_TS_UNKNOWN ? 0ULL :
					 msg.timestamp_ms, msg.text);
				s->event[i] = evbuf[i];
			}
		}
	}
	snprintf(buf_errno, sizeof(buf_errno), "last_errno: %d", meta->last_errno);
	s->last_errno = buf_errno;
	s->power_err_state = meta->last_errno ? BEGONIA_D2_FAIL : BEGONIA_D2_PASS;
	snprintf(buf_pwrerr, sizeof(buf_pwrerr), "%s",
		 meta->last_errno ? "last boot_state error" : "power err: none");
	s->power_err = buf_pwrerr;

	s->reboot_state = BEGONIA_D2_UNKNOWN;
	snprintf(buf_rb, sizeof(buf_rb), "reboot source: UNKNOWN (no event)");
	s->reboot_src = buf_rb;
	{
		unsigned int n = begonia_boot_state_message_count();
		struct begonia_boot_message msg;
		int k;

		for (k = (int)n - 1; k >= 0; k--) {
			if (begonia_boot_state_get_message((unsigned int)k, &msg))
				continue;
			if (strstr(msg.text, "reboot") || strstr(msg.text, "SYS_POWER_OFF") ||
			    strstr(msg.text, "SYS_RESTART") || strstr(msg.text, "SYS_HALT")) {
				snprintf(buf_rb, sizeof(buf_rb), "%s", msg.text);
				s->reboot_state = BEGONIA_D2_PASS;
				break;
			}
		}
	}
}

static void dash2_damage(struct dash2_ctx *c, unsigned int y0, unsigned int y1)
{
	struct fb_copyarea area;

	if (!c->info || !c->active)
		return;
	if (y1 > c->height)
		y1 = c->height;
	if (y0 >= y1)
		return;
	memset(&area, 0, sizeof(area));
	area.sx = 0; area.sy = y0; area.dx = 0; area.dy = y0;
	area.width = c->width; area.height = y1 - y0;
	wmb();
	drm_fb_helper_sys_copyarea(c->info, &area);
}

static void dash2_paint(struct dash2_ctx *c, bool full)
{
	unsigned int y1 = 12 + BEGONIA_DASH2_HEADER_H;

	if (!c->active || !c->shadow)
		return;
	if (full) {
		begonia_dash2_paint_screen(c->shadow, c->width, c->height, &c->st);
		dash2_damage(c, 0, c->height);
	} else {
		begonia_dash2_paint_region(c->shadow, c->width, c->height, &c->st, 12, y1);
		dash2_damage(c, 12, y1);
	}
}

static void dash2_work(struct work_struct *work)
{
	struct dash2_ctx *c = container_of(work, struct dash2_ctx, work.work);
	struct drm_device *dev = READ_ONCE(c->dev);
	struct drm_fb_helper *helper;
	struct fb_info *info;
	u32 h;

	if (!READ_ONCE(c->active) || !dev)
		return;
	helper = READ_ONCE(dev->fb_helper);
	if (!helper || READ_ONCE(helper->fbdev) != c->info)
		return;
	info = c->info;
	if (!info || info->state != FBINFO_STATE_RUNNING)
		return;
	c->heartbeat++;
	dash2_refresh(c);
	h = dash2_fingerprint(&c->st);
	if (!c->have_hash || h != c->last_hash) {
		c->last_hash = h;
		c->have_hash = true;
		dash2_paint(c, true);
	} else {
		dash2_paint(c, false);
	}
	if (!READ_ONCE(c->active) || READ_ONCE(c->dev) != dev)
		return;
	queue_delayed_work(system_wq, &c->work, msecs_to_jiffies(DASH2_TICK_MS));
}

bool begonia_dash2_init(struct drm_device *dev, void __iomem *screen_base,
			unsigned int scan_pitch, u32 scan_format,
			unsigned int width, unsigned int height)
{
	struct drm_fb_helper *helper;
	struct fb_info *info;
	size_t fb_size;

	(void)screen_base; (void)scan_pitch; (void)scan_format;
	if (!dev)
		return false;
	if (READ_ONCE(dctx.active)) {
		drm_info(dev, "begonia-dash2: already active\n");
		return true;
	}
	if (!system_wq || !in_task()) {
		drm_warn(dev, "begonia-dash2: workqueue not ready; disabled\n");
		return false;
	}
	helper = READ_ONCE(dev->fb_helper);
	if (!helper || !helper->fb || READ_ONCE(helper->dev) != dev) {
		drm_warn(dev, "begonia-dash2: generic fb helper unavailable\n");
		return false;
	}
	info = READ_ONCE(helper->fbdev);
	if (!info || !info->screen_buffer || info->state != FBINFO_STATE_RUNNING) {
		drm_warn(dev, "begonia-dash2: fbdev shadow unavailable\n");
		return false;
	}
	if (helper->fb->format->format != DRM_FORMAT_XRGB8888 &&
	    helper->fb->format->format != DRM_FORMAT_ARGB8888) {
		drm_warn(dev, "begonia-dash2: unsupported shadow format\n");
		return false;
	}
	if (info->var.xres != BEGONIA_DASH2_W || info->var.yres != BEGONIA_DASH2_H ||
	    info->var.bits_per_pixel != 32 || info->fix.line_length != BEGONIA_DASH2_W * 4) {
		drm_warn(dev, "begonia-dash2: expected %dx%d 32bpp, got %ux%u bpp=%u pitch=%u; disabled\n",
			 BEGONIA_DASH2_W, BEGONIA_DASH2_H, info->var.xres, info->var.yres,
			 info->var.bits_per_pixel, info->fix.line_length);
		return false;
	}
	fb_size = (size_t)info->fix.line_length * info->var.yres;
	if ((info->fix.smem_len && fb_size > info->fix.smem_len) ||
	    (info->screen_size && fb_size > info->screen_size)) {
		drm_warn(dev, "begonia-dash2: unsafe fbdev buffer size\n");
		return false;
	}
	memset(&dctx, 0, sizeof(dctx));
	spin_lock_init(&dctx.lock);
	dctx.dev = dev;
	dctx.info = info;
	dctx.shadow = (u32 *)info->screen_buffer;
	dctx.width = info->var.xres;
	dctx.height = info->var.yres;
	dctx.pitch = info->fix.line_length;
	dctx.format = helper->fb->format->format;
	dctx.heartbeat = 0;
	INIT_DELAYED_WORK(&dctx.work, dash2_work);
	dash2_refresh(&dctx);
	dctx.last_hash = dash2_fingerprint(&dctx.st);
	dctx.have_hash = true;
	WRITE_ONCE(dctx.active, true);
	begonia_dash2_paint_screen(dctx.shadow, dctx.width, dctx.height, &dctx.st);
	dash2_damage(&dctx, 0, dctx.height);
	drm_info(dev, "begonia-dash2: active %ux%u pitch=%u format=%p4cc (1 Hz header refresh, full repaint on change)\n",
		 dctx.width, dctx.height, dctx.pitch, &dctx.format);
	queue_delayed_work(system_wq, &dctx.work, msecs_to_jiffies(DASH2_TICK_MS));
	return true;
}

void begonia_dash2_fini(struct drm_device *dev)
{
	if (READ_ONCE(dctx.dev) != dev)
		return;
	WRITE_ONCE(dctx.active, false);
	cancel_delayed_work_sync(&dctx.work);
	WRITE_ONCE(dctx.dev, NULL);
	dctx.shadow = NULL;
	dctx.info = NULL;
}

static int __init begonia_dash2_proc_init(void)
{
	dash2_proc = proc_create("begonia_dash2_usb", 0666, NULL, &begonia_dash2_proc_ops);
	if (!dash2_proc)
		pr_warn("begonia-dash2: proc entry creation failed\n");
	return 0;
}
late_initcall(begonia_dash2_proc_init);

MODULE_DESCRIPTION("Begonia P3-E.8 Dashboard 2.0 (simpledrm)");
MODULE_LICENSE("GPL");
