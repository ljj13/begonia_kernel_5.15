/*
 * Host tests for udc_arbiter.c against a fake sysfs/configfs tree.
 *
 * No root, no real /sys, no gadget hardware: every path is redirected below
 * a fresh mkdtemp() directory.  Pure libc + POSIX, C11, -Werror clean.
 */
#define _POSIX_C_SOURCE 200809L
#include "udc_arbiter.h"

#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static int g_checks;
static int g_fails;
static const char *g_cur = "init";

#define CHECK(cond) do { \
	g_checks++; \
	if (!(cond)) { \
		g_fails++; \
		fprintf(stderr, "FAIL %s:%d [%s]: %s\n", __FILE__, __LINE__, g_cur, #cond); \
	} \
} while (0)

#define RUN(fn) do { \
	int before_ = g_fails; \
	g_cur = #fn; \
	fn(); \
	printf("  %-40s %s\n", #fn, (g_fails == before_) ? "ok" : "FAILED"); \
} while (0)

/* ---------------- fake tree helpers ------------------------------------- */

struct fixture {
	char root[256];
	char sys[320];
	char cfg[320];
	char android[320];
	char cfg_gadget[420];
	char own_attr[460];
	char cfg_usb_gadget[384];
};

static void die(const char *msg)
{
	fprintf(stderr, "udc_arbiter_test: fatal: %s (errno=%d %s)\n", msg, errno, strerror(errno));
	exit(2);
}

/* out = a [/b] [/c]; a must be non-empty, b and c optional. */
static void mkpath(char *out, size_t cap, const char *a, const char *b, const char *c)
{
	size_t p = 0;
	const char *parts[3];
	int i;

	parts[0] = a;
	parts[1] = b;
	parts[2] = c;
	for (i = 0; i < 3; i++) {
		size_t l;

		if (!parts[i] || parts[i][0] == '\0')
			continue;
		l = strlen(parts[i]);
		if (p + (p ? 1 : 0) + l + 1 > cap) {
			fprintf(stderr, "udc_arbiter_test: path overflow into %zu bytes\n", cap);
			exit(2);
		}
		if (p)
			out[p++] = '/';
		memcpy(out + p, parts[i], l);
		p += l;
	}
	if (p == 0 || p + 1 > cap)
		die("empty path");
	out[p] = '\0';
}

static int mkdir1(const char *path)
{
	if (mkdir(path, 0755) == 0)
		return 0;
	return errno == EEXIST ? 0 : -1;
}

static int putfile(const char *path, const char *data)
{
	int fd = open(path, O_WRONLY | O_CREAT | O_TRUNC, 0644);
	size_t len = strlen(data), off = 0;

	if (fd < 0)
		return -1;
	while (off < len) {
		ssize_t w = write(fd, data + off, len - off);

		if (w < 0) {
			if (errno == EINTR)
				continue;
			close(fd);
			return -1;
		}
		off += (size_t)w;
	}
	return close(fd) == 0 ? 0 : -1;
}

static ssize_t getfile(const char *path, char *buf, size_t cap)
{
	int fd = open(path, O_RDONLY);
	ssize_t r;

	if (fd < 0)
		return -1;
	if (cap == 0) {
		close(fd);
		return -2;
	}
	do {
		r = read(fd, buf, cap - 1);
	} while (r < 0 && errno == EINTR);
	close(fd);
	if (r < 0)
		return -1;
	buf[r] = '\0';
	return r;
}

static int file_is(const char *path, const char *expect)
{
	char buf[1024];
	ssize_t r = getfile(path, buf, sizeof(buf));

	return r >= 0 && strcmp(buf, expect) == 0;
}

static int path_exists(const char *path)
{
	struct stat st;

	return lstat(path, &st) == 0;
}

static void remove_tree(const char *path)
{
	struct stat st;

	if (lstat(path, &st) != 0)
		return;
	if (S_ISDIR(st.st_mode)) {
		DIR *d = opendir(path);

		if (d) {
			struct dirent *de;

			while ((de = readdir(d)) != NULL) {
				char child[900];

				if (strcmp(de->d_name, ".") == 0 || strcmp(de->d_name, "..") == 0)
					continue;
				mkpath(child, sizeof(child), path, de->d_name, NULL);
				remove_tree(child);
			}
			closedir(d);
		}
		rmdir(path);
	} else {
		unlink(path);
	}
}

static void must_mkdir(const char *path)
{
	if (mkdir1(path) != 0)
		die(path);
}

static void must_putfile(const char *path, const char *data)
{
	if (putfile(path, data) != 0)
		die(path);
}

static void fx_init(struct fixture *fx)
{
	strcpy(fx->root, "/tmp/p7udcXXXXXX");
	if (!mkdtemp(fx->root))
		die("mkdtemp");
	mkpath(fx->sys, sizeof(fx->sys), fx->root, "sys", NULL);
	mkpath(fx->cfg, sizeof(fx->cfg), fx->root, "configfs", NULL);
	mkpath(fx->android, sizeof(fx->android), fx->root, "android", NULL);
	mkpath(fx->cfg_usb_gadget, sizeof(fx->cfg_usb_gadget), fx->cfg, "usb_gadget", NULL);
	mkpath(fx->cfg_gadget, sizeof(fx->cfg_gadget), fx->cfg_usb_gadget, "g1", NULL);
	mkpath(fx->own_attr, sizeof(fx->own_attr), fx->cfg_gadget, "UDC", NULL);
	must_mkdir(fx->root);
	must_mkdir(fx->sys);
	{
		char p[360];

		mkpath(p, sizeof(p), fx->sys, "class", NULL);
		must_mkdir(p);
		mkpath(p, sizeof(p), fx->sys, "class/udc", NULL);
		must_mkdir(p);
	}
	must_mkdir(fx->cfg);
	must_mkdir(fx->cfg_usb_gadget);
	must_mkdir(fx->cfg_gadget);
	must_putfile(fx->own_attr, "");
	must_mkdir(fx->android);
}

static void fx_done(struct fixture *fx)
{
	remove_tree(fx->root);
}

static struct udc_arb_config fx_cfg(const struct fixture *fx)
{
	struct udc_arb_config c;

	udc_arb_default_config(&c);
	c.sysfs_root = fx->sys;
	c.configfs_root = fx->cfg;
	c.android_root = fx->android;
	return c;
}

/* Create <sys>/class/udc/<name>/{state,uevent}; NULL content = omit file. */
static void fx_add_udc(struct fixture *fx, const char *name,
		       const char *state, const char *uevent)
{
	char dir[440], p[520];

	mkpath(dir, sizeof(dir), fx->sys, "class/udc", name);
	must_mkdir(dir);
	if (state) {
		mkpath(p, sizeof(p), dir, "state", NULL);
		must_putfile(p, state);
	}
	if (uevent) {
		mkpath(p, sizeof(p), dir, "uevent", NULL);
		must_putfile(p, uevent);
	}
}

static void fx_set_udc_file(struct fixture *fx, const char *name,
			    const char *leaf, const char *content)
{
	char dir[440], p[520];

	mkpath(dir, sizeof(dir), fx->sys, "class/udc", name);
	mkpath(p, sizeof(p), dir, leaf, NULL);
	if (content)
		must_putfile(p, content);
	else
		unlink(p);
}

static int count_entries(const char *path)
{
	DIR *d = opendir(path);
	int n = 0;
	struct dirent *de;

	if (!d)
		return -1;
	while ((de = readdir(d)) != NULL)
		if (strcmp(de->d_name, ".") != 0 && strcmp(de->d_name, "..") != 0)
			n++;
	closedir(d);
	return n;
}

/* ---------------- tests -------------------------------------------------- */

static void test_api_surface_and_names(void)
{
	struct udc_arb_config c;
	struct fixture fx;
	struct udc_arb_snapshot s;

	udc_arb_default_config(&c);
	CHECK(strcmp(c.sysfs_root, "/sys") == 0);
	CHECK(strcmp(c.configfs_root, "/sys/kernel/config") == 0);
	CHECK(strcmp(c.android_root, "/config") == 0);
	CHECK(strcmp(c.our_gadget, "g1") == 0);
	CHECK(UDC_ARB_NOOP == 0);
	CHECK(UDC_ARB_WAIT == 1);
	CHECK(UDC_ARB_TAKE == 2);
	CHECK(UDC_ARB_RELEASE == 3);
	CHECK(UDC_ARB_REJECT == 4);
	CHECK(strcmp(udc_arb_action_name(UDC_ARB_NOOP), "NOOP") == 0);
	CHECK(strcmp(udc_arb_action_name(UDC_ARB_WAIT), "WAIT") == 0);
	CHECK(strcmp(udc_arb_action_name(UDC_ARB_TAKE), "TAKE") == 0);
	CHECK(strcmp(udc_arb_action_name(UDC_ARB_RELEASE), "RELEASE") == 0);
	CHECK(strcmp(udc_arb_action_name(UDC_ARB_REJECT), "REJECT") == 0);
	CHECK(strcmp(udc_arb_action_name((enum udc_arb_action)99), "INVALID") == 0);
	CHECK(udc_arb_decide(NULL, "x") == UDC_ARB_REJECT);
	CHECK(udc_arb_decide(&s, NULL) == UDC_ARB_REJECT);
	CHECK(udc_arb_scan(NULL, NULL) == -EINVAL);
	CHECK(udc_arb_tick(NULL, NULL) == -EINVAL);
	fx_init(&fx);
	CHECK(strcmp(fx.own_attr + strlen(fx.own_attr) - 3, "UDC") == 0);
	fx_done(&fx);
}

static void test_discovery_sorting_and_overflow(void)
{
	struct fixture fx;
	struct udc_arb_config c;
	struct udc_arb_snapshot s;
	const char *names[] = {
		"u9", "u1", "u3", "u2", "u10", "u4", "u8", "u5", "u7", "u6",
	};
	char p[520];
	size_t i;

	fx_init(&fx);
	c = fx_cfg(&fx);
	/* Non-directories in class/udc must be ignored. */
	mkpath(p, sizeof(p), fx.sys, "class/udc/00-README", NULL);
	must_putfile(p, "not a udc\n");
	/* Default diagnostic gadget exists with empty UDC attr. */
	CHECK(udc_arb_scan(&c, &s) == 0);
	CHECK(s.udc_dir_ok == 1);
	CHECK(s.udc_count == 0);
	CHECK(s.more_udcs == 0);
	CHECK(s.our_gadget_exists == 1);
	CHECK(s.our_attr_ok == 1);
	CHECK(strcmp(s.our_udc_attr, "") == 0);
	CHECK(s.android_marker == 0);
	CHECK(s.foreign_gadget == 0);
	CHECK(udc_arb_tick(&c, (struct udc_arb_report *)0) == -EINVAL);

	/* First three in insertion order, sorted lexicographically. */
	fx_add_udc(&fx, "u9", "not attached\n", "USB_UDC_NAME=u9\n");
	fx_add_udc(&fx, "u1", "not attached\n", "USB_UDC_DRIVER=x\n");
	fx_add_udc(&fx, "u3", "not attached\n", "USB_UDC_NAME=u3\n");
	CHECK(udc_arb_scan(&c, &s) == 0);
	CHECK(s.udc_count == 3);
	CHECK(s.more_udcs == 0);
	CHECK(strcmp(s.udc[0].name, "u1") == 0);
	CHECK(strcmp(s.udc[1].name, "u3") == 0);
	CHECK(strcmp(s.udc[2].name, "u9") == 0);
	CHECK(s.udc[0].driver_bound == 1);
	CHECK(s.udc[1].driver_bound == 0);
	CHECK(s.udc[2].driver_bound == 0);
	for (i = 0; i < s.udc_count; i++) {
		CHECK(s.udc[i].state_ok == 1);
		CHECK(s.udc[i].uevent_ok == 1);
		CHECK(strcmp(s.udc[i].state, "not attached") == 0);
	}
	CHECK(udc_arb_decide(&s, "u1") == UDC_ARB_WAIT);
	CHECK(strcmp(udc_arb_action_name(udc_arb_decide(&s, "u3")), "TAKE") == 0);
	CHECK(udc_arb_decide(&s, "nope") == UDC_ARB_REJECT);
	CHECK(udc_arb_decide(&s, "") == UDC_ARB_REJECT);

	/* Add seven new ones (u2,u10,u4,u8,u5,u7,u6): ten total, eight kept
	 * (lexicographically first: u1,u10,u2,u3,u4,u5,u6,u7), overflow set. */
	for (i = 0; i < 7; i++) {
		fx_add_udc(&fx, names[i + 3], "not attached\n", "USB_UDC_NAME=x\n");
	}
	CHECK(udc_arb_scan(&c, &s) == 0);
	CHECK(s.udc_count == UDC_ARB_MAX_UDCS);
	CHECK(s.more_udcs == 1);
	CHECK(strcmp(s.udc[0].name, "u1") == 0);
	CHECK(strcmp(s.udc[1].name, "u10") == 0);
	CHECK(strcmp(s.udc[7].name, "u7") == 0);
	fx_done(&fx);
}

static void test_take_then_noop_then_kernel_bind(void)
{
	struct fixture fx;
	struct udc_arb_config c;
	struct udc_arb_snapshot s;
	struct udc_arb_report r;
	const char *uev = "USB_UDC_NAME=1e1b0000.usb\n";

	fx_init(&fx);
	c = fx_cfg(&fx);
	fx_add_udc(&fx, "1e1b0000.usb", "not attached\n", uev);
	CHECK(udc_arb_scan(&c, &s) == 0);
	CHECK(udc_arb_decide(&s, "1e1b0000.usb") == UDC_ARB_TAKE);
	CHECK(file_is(fx.own_attr, ""));

	CHECK(udc_arb_tick(&c, &r) == 0);
	CHECK(r.action == UDC_ARB_TAKE);
	CHECK(strcmp(r.selected, "1e1b0000.usb") == 0);
	CHECK(r.wrote == 1);
	CHECK(r.write_error == 0);
	CHECK(file_is(fx.own_attr, "1e1b0000.usb\n"));
	/* Read-only observation of sysfs: state/uevent untouched. */
	{
		char p[520];

		mkpath(p, sizeof(p), fx.sys, "class/udc/1e1b0000.usb/state", NULL);
		CHECK(file_is(p, "not attached\n"));
		mkpath(p, sizeof(p), fx.sys, "class/udc/1e1b0000.usb/uevent", NULL);
		CHECK(file_is(p, uev));
	}

	/* Second poll: attribute now shows our binding; nothing more to write. */
	CHECK(udc_arb_scan(&c, &s) == 0);
	CHECK(s.our_attr_ok == 1);
	CHECK(strcmp(s.our_udc_attr, "1e1b0000.usb") == 0);
	CHECK(s.udc[0].driver_bound == 0);
	CHECK(udc_arb_decide(&s, "1e1b0000.usb") == UDC_ARB_NOOP);
	CHECK(udc_arb_tick(&c, &r) == 0);
	CHECK(r.action == UDC_ARB_NOOP);
	CHECK(r.wrote == 0);
	CHECK(r.write_error == 0);
	CHECK(file_is(fx.own_attr, "1e1b0000.usb\n"));

	/* Kernel now reports a bound gadget driver on this UDC. */
	fx_set_udc_file(&fx, "1e1b0000.usb", "uevent",
			"USB_UDC_NAME=1e1b0000.usb\nUSB_UDC_DRIVER=configfs-gadget.0\n");
	fx_set_udc_file(&fx, "1e1b0000.usb", "state", "configured\n");
	CHECK(udc_arb_scan(&c, &s) == 0);
	CHECK(s.udc[0].driver_bound == 1);
	CHECK(udc_arb_decide(&s, "1e1b0000.usb") == UDC_ARB_NOOP);
	CHECK(udc_arb_tick(&c, &r) == 0);
	CHECK(r.action == UDC_ARB_NOOP);
	CHECK(r.wrote == 0);
	CHECK(file_is(fx.own_attr, "1e1b0000.usb\n"));

	/* Our attr is empty but a driver is bound: wait, never steal. */
	must_putfile(fx.own_attr, "");
	CHECK(udc_arb_scan(&c, &s) == 0);
	CHECK(s.udc[0].driver_bound == 1);
	CHECK(udc_arb_decide(&s, "1e1b0000.usb") == UDC_ARB_WAIT);
	CHECK(udc_arb_tick(&c, &r) == 0);
	CHECK(r.action == UDC_ARB_WAIT);
	CHECK(r.wrote == 0);
	CHECK(file_is(fx.own_attr, ""));
	fx_done(&fx);
}

static void test_busy_udc_skipped_for_next_free(void)
{
	struct fixture fx;
	struct udc_arb_config c;
	struct udc_arb_report r;

	fx_init(&fx);
	c = fx_cfg(&fx);
	/* Sorted: a-busy first (WAIT), b-free second (TAKE). */
	fx_add_udc(&fx, "b-free", "not attached\n", "USB_UDC_NAME=b-free\n");
	fx_add_udc(&fx, "a-busy", "not attached\n",
		   "USB_UDC_NAME=a-busy\nUSB_UDC_DRIVER=android_usb\n");
	CHECK(udc_arb_tick(&c, &r) == 0);
	CHECK(r.action == UDC_ARB_TAKE);
	CHECK(strcmp(r.selected, "b-free") == 0);
	CHECK(r.wrote == 1);
	CHECK(r.write_error == 0);
	CHECK(file_is(fx.own_attr, "b-free\n"));
	fx_done(&fx);

	/* First UDC inconsistent (REJECT), second free -> still TAKE second. */
	fx_init(&fx);
	c = fx_cfg(&fx);
	fx_add_udc(&fx, "a-weird", "configured\n", "USB_UDC_NAME=a-weird\n");
	fx_add_udc(&fx, "b-free", "not attached\n", "USB_UDC_NAME=b-free\n");
	CHECK(udc_arb_tick(&c, &r) == 0);
	CHECK(r.action == UDC_ARB_TAKE);
	CHECK(strcmp(r.selected, "b-free") == 0);
	CHECK(r.wrote == 1);
	CHECK(file_is(fx.own_attr, "b-free\n"));
	fx_done(&fx);

	/* All candidates inconsistent: no write at all. */
	fx_init(&fx);
	c = fx_cfg(&fx);
	fx_add_udc(&fx, "a-weird", "configured\n", "USB_UDC_NAME=a-weird\n");
	fx_add_udc(&fx, "b-busy", "not attached\n", "USB_UDC_NAME=b-busy\nUSB_UDC_DRIVER=x\n");
	CHECK(udc_arb_tick(&c, &r) == 0);
	CHECK(r.action == UDC_ARB_WAIT);
	CHECK(strcmp(r.selected, "") == 0);
	CHECK(r.wrote == 0);
	CHECK(file_is(fx.own_attr, ""));
	fx_done(&fx);

	/* Only inconsistent candidates: REJECT. */
	fx_init(&fx);
	c = fx_cfg(&fx);
	fx_add_udc(&fx, "a-weird", "configured\n", "USB_UDC_NAME=a-weird\n");
	fx_add_udc(&fx, "b-weird", "suspended\n", "USB_UDC_NAME=b-weird\n");
	CHECK(udc_arb_tick(&c, &r) == 0);
	CHECK(r.action == UDC_ARB_REJECT);
	CHECK(r.wrote == 0);
	CHECK(r.write_error == 0);
	CHECK(file_is(fx.own_attr, ""));
	fx_done(&fx);
}

static void test_state_must_be_exactly_not_attached(void)
{
	static const char *const bad_states[] = {
		"attached\n", "powered\n", "reconfigured\n", "unconfigured\n",
		"configured\n", "suspended\n", "NOT ATTACHED\n", "not_attached\n",
		"not attached extra\n", " not attached\n", "", "none\n",
	};
	struct fixture fx;
	struct udc_arb_config c;
	struct udc_arb_report r;
	struct udc_arb_snapshot s;
	size_t i;

	fx_init(&fx);
	c = fx_cfg(&fx);
	fx_add_udc(&fx, "udc0", "not attached\n", "USB_UDC_NAME=udc0\n");
	for (i = 0; i < sizeof(bad_states) / sizeof(bad_states[0]); i++) {
		fx_set_udc_file(&fx, "udc0", "state", bad_states[i]);
		CHECK(udc_arb_scan(&c, &s) == 0);
		if (bad_states[i][0] == '\0')
			CHECK(s.udc[0].state_ok == 0);
		else
			CHECK(s.udc[0].state_ok == 1);
		CHECK(udc_arb_decide(&s, "udc0") == UDC_ARB_REJECT);
		CHECK(udc_arb_tick(&c, &r) == 0);
		CHECK(r.action == UDC_ARB_REJECT);
		CHECK(r.wrote == 0);
		CHECK(file_is(fx.own_attr, ""));
	}
	/* Missing state attribute: unknown is not "not attached". */
	fx_set_udc_file(&fx, "udc0", "state", NULL);
	CHECK(udc_arb_scan(&c, &s) == 0);
	CHECK(s.udc[0].state_ok == 0);
	CHECK(s.udc[0].driver_bound == 0);
	CHECK(udc_arb_decide(&s, "udc0") == UDC_ARB_REJECT);

	/* Exact value with/without trailing CR/LF is accepted. */
	fx_set_udc_file(&fx, "udc0", "state", "not attached");
	CHECK(udc_arb_scan(&c, &s) == 0);
	CHECK(udc_arb_decide(&s, "udc0") == UDC_ARB_TAKE);
	fx_set_udc_file(&fx, "udc0", "state", "not attached\r\n");
	CHECK(udc_arb_scan(&c, &s) == 0);
	CHECK(strcmp(s.udc[0].state, "not attached") == 0);
	CHECK(udc_arb_tick(&c, &r) == 0);
	CHECK(r.action == UDC_ARB_TAKE);
	CHECK(r.wrote == 1);
	CHECK(file_is(fx.own_attr, "udc0\n"));
	fx_done(&fx);
}

static void test_uevent_driver_variants(void)
{
	struct {
		const char *uevent;	/* NULL = remove file */
		int uevent_ok;
		int bound;
		enum udc_arb_action action;	/* ours unbound */
	} cases[] = {
		{ "USB_UDC_NAME=udc0\n", 1, 0, UDC_ARB_TAKE },
		{ "USB_UDC_DRIVER=configfs-gadget.0\n", 1, 1, UDC_ARB_WAIT },
		{ "USB_UDC_NAME=udc0\nUSB_UDC_DRIVER=acm\n", 1, 1, UDC_ARB_WAIT },
		{ "USB_UDC_NAME=udc0\r\nUSB_UDC_DRIVER=foo\r\n", 1, 1, UDC_ARB_WAIT },
		{ "USB_UDC_DRIVER=\n", 1, 0, UDC_ARB_TAKE },
		{ "USB_UDC_DRIVER=   \n", 1, 0, UDC_ARB_TAKE },
		{ "USB_UDC_DRIVER=\t\n", 1, 0, UDC_ARB_TAKE },
		{ "XUSB_UDC_DRIVER=foo\n", 1, 0, UDC_ARB_TAKE },
		{ " USB_UDC_DRIVER=foo\n", 1, 0, UDC_ARB_TAKE },
		{ "USB_UDC_DRIVER_x=foo\n", 1, 0, UDC_ARB_TAKE },
		{ "usb_udc_driver=foo\n", 1, 0, UDC_ARB_TAKE },
		{ "", 1, 0, UDC_ARB_TAKE },
		{ NULL, 0, 1, UDC_ARB_WAIT },
	};
	struct fixture fx;
	struct udc_arb_config c;
	struct udc_arb_snapshot s;
	struct udc_arb_report r;
	size_t i;

	fx_init(&fx);
	c = fx_cfg(&fx);
	fx_add_udc(&fx, "udc0", "not attached\n", "USB_UDC_NAME=udc0\n");
	for (i = 0; i < sizeof(cases) / sizeof(cases[0]); i++) {
		enum udc_arb_action a;

		fx_set_udc_file(&fx, "udc0", "uevent", cases[i].uevent);
		CHECK(udc_arb_scan(&c, &s) == 0);
		if (s.udc[0].uevent_ok != cases[i].uevent_ok)
			fprintf(stderr, "  uevent case %zu: uevent_ok=%d want %d\n",
				i, s.udc[0].uevent_ok, cases[i].uevent_ok);
		CHECK(s.udc[0].uevent_ok == cases[i].uevent_ok);
		CHECK(s.udc[0].driver_bound == cases[i].bound);
		a = udc_arb_decide(&s, "udc0");
		CHECK(a == cases[i].action);
		CHECK(udc_arb_tick(&c, &r) == 0);
		CHECK(r.action == cases[i].action);
		CHECK(r.wrote == (cases[i].action == UDC_ARB_TAKE ? 1 : 0));
		CHECK(r.write_error == 0);
		if (cases[i].action == UDC_ARB_TAKE)
			CHECK(file_is(fx.own_attr, "udc0\n"));
		else
			CHECK(file_is(fx.own_attr, ""));
		must_putfile(fx.own_attr, "");

		/* If it was already ours, a bound/unknown uevent means NOOP. */
		if (cases[i].bound) {
			must_putfile(fx.own_attr, "udc0\n");
			CHECK(udc_arb_scan(&c, &s) == 0);
			CHECK(udc_arb_decide(&s, "udc0") == UDC_ARB_NOOP);
			CHECK(udc_arb_tick(&c, &r) == 0);
			CHECK(r.action == UDC_ARB_NOOP);
			CHECK(r.wrote == 0);
			CHECK(file_is(fx.own_attr, "udc0\n"));
			must_putfile(fx.own_attr, "");
		}
	}
	fx_done(&fx);
}

static void test_own_attr_values(void)
{
	struct fixture fx;
	struct udc_arb_config c;
	struct udc_arb_snapshot s;
	struct udc_arb_report r;

	fx_init(&fx);
	c = fx_cfg(&fx);
	fx_add_udc(&fx, "udc0", "not attached\n", "USB_UDC_NAME=udc0\n");

	/* libcomposite "none" is normalised to unbound. */
	must_putfile(fx.own_attr, "none\n");
	CHECK(udc_arb_scan(&c, &s) == 0);
	CHECK(s.our_gadget_exists == 1);
	CHECK(s.our_attr_ok == 1);
	CHECK(strcmp(s.our_udc_attr, "") == 0);
	CHECK(udc_arb_decide(&s, "udc0") == UDC_ARB_TAKE);

	/* Already ours with no driver bound yet and state not attached: NOOP. */
	must_putfile(fx.own_attr, "udc0\n");
	CHECK(udc_arb_scan(&c, &s) == 0);
	CHECK(strcmp(s.our_udc_attr, "udc0") == 0);
	CHECK(udc_arb_decide(&s, "udc0") == UDC_ARB_NOOP);
	CHECK(udc_arb_tick(&c, &r) == 0);
	CHECK(r.action == UDC_ARB_NOOP);
	CHECK(r.wrote == 0);
	CHECK(file_is(fx.own_attr, "udc0\n"));

	/* Bound to a different UDC name: never rebind or double-bind. */
	must_putfile(fx.own_attr, "ghost\n");
	CHECK(udc_arb_scan(&c, &s) == 0);
	CHECK(strcmp(s.our_udc_attr, "ghost") == 0);
	CHECK(udc_arb_decide(&s, "udc0") == UDC_ARB_REJECT);
	CHECK(udc_arb_tick(&c, &r) == 0);
	CHECK(r.action == UDC_ARB_REJECT);
	CHECK(r.wrote == 0);
	CHECK(file_is(fx.own_attr, "ghost\n"));

	/* Trimming is only trailing CR/LF/space/tab; " none" is not "none". */
	must_putfile(fx.own_attr, " none\n");
	CHECK(udc_arb_scan(&c, &s) == 0);
	CHECK(strcmp(s.our_udc_attr, " none") == 0);
	CHECK(udc_arb_decide(&s, "udc0") == UDC_ARB_REJECT);

	/* Missing gadget directory: attr not readable, gadget absent. */
	remove_tree(fx.cfg_gadget);
	CHECK(udc_arb_scan(&c, &s) == 0);
	CHECK(s.our_gadget_exists == 0);
	CHECK(s.our_attr_ok == 0);
	CHECK(strcmp(s.our_udc_attr, "") == 0);
	CHECK(udc_arb_decide(&s, "udc0") == UDC_ARB_TAKE);
	fx_done(&fx);
}

static void test_android_marker_release_and_reacquire(void)
{
	struct fixture fx;
	struct udc_arb_config c;
	struct udc_arb_snapshot s;
	struct udc_arb_report r;
	char marker[420];

	fx_init(&fx);
	c = fx_cfg(&fx);
	mkpath(marker, sizeof(marker), fx.android, "android_usb", NULL);
	fx_add_udc(&fx, "udcA", "not attached\n", "USB_UDC_NAME=udcA\n");
	fx_add_udc(&fx, "udcB", "not attached\n", "USB_UDC_NAME=udcB\n");

	/* Android gadget present (directory marker), ours not bound: wait. */
	must_mkdir(marker);
	CHECK(udc_arb_scan(&c, &s) == 0);
	CHECK(s.android_marker == 1);
	CHECK(s.foreign_gadget == 0);
	CHECK(udc_arb_decide(&s, "udcA") == UDC_ARB_WAIT);
	CHECK(udc_arb_decide(&s, "udcB") == UDC_ARB_WAIT);
	CHECK(udc_arb_tick(&c, &r) == 0);
	CHECK(r.action == UDC_ARB_WAIT);
	CHECK(r.wrote == 0);
	CHECK(r.write_error == 0);
	CHECK(file_is(fx.own_attr, ""));

	/* Ours was bound earlier; Android marker appears -> release ours. */
	must_putfile(fx.own_attr, "udcA\n");
	CHECK(udc_arb_scan(&c, &s) == 0);
	CHECK(udc_arb_decide(&s, "udcA") == UDC_ARB_RELEASE);
	CHECK(udc_arb_decide(&s, "udcB") == UDC_ARB_WAIT);
	CHECK(udc_arb_tick(&c, &r) == 0);
	CHECK(r.action == UDC_ARB_RELEASE);
	CHECK(strcmp(r.selected, "udcA") == 0);
	CHECK(r.wrote == 1);
	CHECK(r.write_error == 0);
	CHECK(file_is(fx.own_attr, "\n"));
	/* The sysfs state is untouched (read-only observation). */
	{
		char p[520];

		mkpath(p, sizeof(p), fx.sys, "class/udc/udcA/state", NULL);
		CHECK(file_is(p, "not attached\n"));
	}

	/* Released -> stays yielded while Android marker is present. */
	CHECK(udc_arb_tick(&c, &r) == 0);
	CHECK(r.action == UDC_ARB_WAIT);
	CHECK(r.wrote == 0);
	CHECK(file_is(fx.own_attr, "\n"));

	/* Marker other than a directory (regular file) also counts. */
	CHECK(rmdir(marker) == 0);
	CHECK(udc_arb_scan(&c, &s) == 0);
	CHECK(s.android_marker == 0);
	CHECK(udc_arb_tick(&c, &r) == 0);
	CHECK(r.action == UDC_ARB_TAKE);
	CHECK(strcmp(r.selected, "udcA") == 0);
	CHECK(r.wrote == 1);
	CHECK(file_is(fx.own_attr, "udcA\n"));

	must_putfile(marker, "present\n");
	CHECK(udc_arb_scan(&c, &s) == 0);
	CHECK(s.android_marker == 1);
	CHECK(udc_arb_tick(&c, &r) == 0);
	CHECK(r.action == UDC_ARB_RELEASE);
	CHECK(r.wrote == 1);
	CHECK(file_is(fx.own_attr, "\n"));
	fx_done(&fx);
}

static void test_foreign_configfs_gadgets(void)
{
	struct fixture fx;
	struct udc_arb_config c;
	struct udc_arb_snapshot s;
	struct udc_arb_report r;
	char fg[440], fattr[520];

	fx_init(&fx);
	c = fx_cfg(&fx);
	fx_add_udc(&fx, "udcA", "not attached\n", "USB_UDC_NAME=udcA\n");
	fx_add_udc(&fx, "udcB", "not attached\n", "USB_UDC_NAME=udcB\n");
	mkpath(fg, sizeof(fg), fx.cfg_usb_gadget, "android_usb", NULL);
	mkpath(fattr, sizeof(fattr), fg, "UDC", NULL);
	must_mkdir(fg);

	/* Foreign gadget exists but has not written a UDC yet. */
	CHECK(udc_arb_scan(&c, &s) == 0);
	CHECK(s.foreign_gadget == 1);
	CHECK(strcmp(s.foreign_name, "android_usb") == 0);
	CHECK(strcmp(s.foreign_udc, "") == 0);
	CHECK(udc_arb_decide(&s, "udcA") == UDC_ARB_WAIT);
	CHECK(udc_arb_decide(&s, "udcB") == UDC_ARB_WAIT);
	CHECK(udc_arb_tick(&c, &r) == 0);
	CHECK(r.action == UDC_ARB_WAIT);
	CHECK(r.wrote == 0);
	CHECK(file_is(fx.own_attr, ""));

	/* Foreign gadget claims udcA: never take udcA nor the other one. */
	must_putfile(fattr, "udcA\n");
	CHECK(udc_arb_scan(&c, &s) == 0);
	CHECK(strcmp(s.foreign_name, "android_usb") == 0);
	CHECK(strcmp(s.foreign_udc, "udcA") == 0);
	CHECK(s.android_marker == 0);
	CHECK(udc_arb_decide(&s, "udcA") == UDC_ARB_WAIT);
	CHECK(udc_arb_decide(&s, "udcB") == UDC_ARB_WAIT);
	CHECK(udc_arb_tick(&c, &r) == 0);
	CHECK(r.action == UDC_ARB_WAIT);
	CHECK(r.wrote == 0);
	CHECK(file_is(fx.own_attr, ""));
	CHECK(file_is(fattr, "udcA\n"));

	/* Ours holds udcB: any foreign gadget presence -> release ours. */
	must_putfile(fx.own_attr, "udcB\n");
	CHECK(udc_arb_scan(&c, &s) == 0);
	CHECK(udc_arb_decide(&s, "udcA") == UDC_ARB_WAIT);
	CHECK(udc_arb_decide(&s, "udcB") == UDC_ARB_RELEASE);
	CHECK(udc_arb_tick(&c, &r) == 0);
	CHECK(r.action == UDC_ARB_RELEASE);
	CHECK(strcmp(r.selected, "udcB") == 0);
	CHECK(r.wrote == 1);
	CHECK(file_is(fx.own_attr, "\n"));
	CHECK(file_is(fattr, "udcA\n"));

	/* Foreign gadget present but still unbound: still yields our UDC. */
	must_putfile(fattr, "");
	must_putfile(fx.own_attr, "udcA\n");
	CHECK(udc_arb_scan(&c, &s) == 0);
	CHECK(strcmp(s.foreign_udc, "") == 0);
	CHECK(udc_arb_tick(&c, &r) == 0);
	CHECK(r.action == UDC_ARB_RELEASE);
	CHECK(r.wrote == 1);
	CHECK(file_is(fx.own_attr, "\n"));
	CHECK(file_is(fattr, ""));
	fx_done(&fx);
}

static void test_android_root_gadget_same_name_is_foreign(void)
{
	struct fixture fx;
	struct udc_arb_config c;
	struct udc_arb_snapshot s;
	struct udc_arb_report r;
	char ag[520], au[560], usb[420];

	fx_init(&fx);
	c = fx_cfg(&fx);
	fx_add_udc(&fx, "udcA", "not attached\n", "USB_UDC_NAME=udcA\n");
	mkpath(usb, sizeof(usb), fx.android, "usb_gadget", NULL);
	mkpath(ag, sizeof(ag), usb, "g1", NULL);	/* same name as ours */
	mkpath(au, sizeof(au), ag, "UDC", NULL);
	must_mkdir(usb);
	must_mkdir(ag);
	must_putfile(au, "udcA\n");

	CHECK(udc_arb_scan(&c, &s) == 0);
	/* Our own configfs node is unrelated and still empty. */
	CHECK(s.our_gadget_exists == 1);
	CHECK(strcmp(s.our_udc_attr, "") == 0);
	CHECK(s.android_marker == 0);
	CHECK(s.foreign_gadget == 1);
	CHECK(strcmp(s.foreign_name, "g1") == 0);
	CHECK(strcmp(s.foreign_udc, "udcA") == 0);
	CHECK(udc_arb_decide(&s, "udcA") == UDC_ARB_WAIT);
	CHECK(udc_arb_tick(&c, &r) == 0);
	CHECK(r.action == UDC_ARB_WAIT);
	CHECK(r.wrote == 0);
	CHECK(file_is(fx.own_attr, ""));
	CHECK(file_is(au, "udcA\n"));

	/* Even an unbound Android g1 is Android's, not ours. */
	must_putfile(au, "");
	CHECK(udc_arb_scan(&c, &s) == 0);
	CHECK(s.foreign_gadget == 1);
	CHECK(strcmp(s.foreign_name, "g1") == 0);
	CHECK(strcmp(s.foreign_udc, "") == 0);
	CHECK(udc_arb_tick(&c, &r) == 0);
	CHECK(r.action == UDC_ARB_WAIT);
	CHECK(r.wrote == 0);
	CHECK(file_is(fx.own_attr, ""));
	fx_done(&fx);
}

static void test_same_usb_gadget_dir_deduplicated(void)
{
	struct fixture fx;
	struct udc_arb_config c;
	struct udc_arb_snapshot s;
	struct udc_arb_report r;
	char g2[440], g2u[520];

	fx_init(&fx);
	c = fx_cfg(&fx);
	/* Android configfs root aliases ours: <android>/usb_gadget IS ours. */
	c.android_root = fx.cfg;
	fx_add_udc(&fx, "udcA", "not attached\n", "USB_UDC_NAME=udcA\n");
	CHECK(udc_arb_scan(&c, &s) == 0);
	CHECK(s.android_marker == 0);
	CHECK(s.foreign_gadget == 0);
	CHECK(strcmp(s.foreign_name, "") == 0);
	CHECK(udc_arb_tick(&c, &r) == 0);
	CHECK(r.action == UDC_ARB_TAKE);
	CHECK(r.wrote == 1);
	CHECK(file_is(fx.own_attr, "udcA\n"));

	/* A second gadget in that shared view is foreign (arbitrary name). */
	must_putfile(fx.own_attr, "");
	mkpath(g2, sizeof(g2), fx.cfg_usb_gadget, "g2_diag", NULL);
	mkpath(g2u, sizeof(g2u), g2, "UDC", NULL);
	must_mkdir(g2);
	must_putfile(g2u, "udcA\n");
	CHECK(udc_arb_scan(&c, &s) == 0);
	CHECK(s.android_marker == 0);
	CHECK(s.foreign_gadget == 1);
	CHECK(strcmp(s.foreign_name, "g2_diag") == 0);
	CHECK(strcmp(s.foreign_udc, "udcA") == 0);
	CHECK(udc_arb_decide(&s, "udcA") == UDC_ARB_WAIT);
	CHECK(udc_arb_tick(&c, &r) == 0);
	CHECK(r.action == UDC_ARB_WAIT);
	CHECK(r.wrote == 0);
	CHECK(file_is(fx.own_attr, ""));
	fx_done(&fx);
}

static void test_foreign_nodes_never_written(void)
{
	struct fixture fx;
	struct udc_arb_config c;
	struct udc_arb_report r;
	char fg[440], fattr[520], ausb[420], ag[460], au[520], marker[420];
	struct stat before, after;

	fx_init(&fx);
	c = fx_cfg(&fx);
	fx_add_udc(&fx, "udcA", "not attached\n", "USB_UDC_NAME=udcA\n");
	mkpath(fg, sizeof(fg), fx.cfg_usb_gadget, "foreign_acm", NULL);
	mkpath(fattr, sizeof(fattr), fg, "UDC", NULL);
	must_mkdir(fg);
	must_putfile(fattr, "udcB\n");
	mkpath(marker, sizeof(marker), fx.android, "android_usb", NULL);
	must_mkdir(marker);
	mkpath(ausb, sizeof(ausb), fx.android, "usb_gadget", NULL);
	mkpath(ag, sizeof(ag), ausb, "android_g", NULL);
	mkpath(au, sizeof(au), ag, "UDC", NULL);
	must_mkdir(ausb);
	must_mkdir(ag);
	must_putfile(au, "udcC\n");
	/* Make foreign nodes read-only for good measure. */
	CHECK(chmod(fattr, 0444) == 0);
	CHECK(chmod(au, 0444) == 0);
	CHECK(chmod(fg, 0555) == 0);
	CHECK(chmod(marker, 0555) == 0);
	CHECK(chmod(ag, 0555) == 0);
	CHECK(stat(fattr, &before) == 0);
	must_putfile(fx.own_attr, "udcA\n");	/* ours was bound earlier */

	CHECK(udc_arb_tick(&c, &r) == 0);
	CHECK(r.action == UDC_ARB_RELEASE);
	CHECK(strcmp(r.selected, "udcA") == 0);
	CHECK(r.wrote == 1);
	CHECK(r.write_error == 0);
	CHECK(file_is(fx.own_attr, "\n"));	/* only our node changed */
	CHECK(file_is(fattr, "udcB\n"));
	CHECK(file_is(au, "udcC\n"));
	CHECK(stat(fattr, &after) == 0);
	CHECK(before.st_ino == after.st_ino);
	CHECK(before.st_mtime == after.st_mtime);

	/* Subsequent ticks are pure reads. */
	CHECK(udc_arb_tick(&c, &r) == 0);
	CHECK(r.action == UDC_ARB_WAIT);
	CHECK(r.wrote == 0);
	CHECK(file_is(fattr, "udcB\n"));
	CHECK(file_is(au, "udcC\n"));
	CHECK(path_exists(marker));		/* marker is a directory */
	{
		/* restore permissions for cleanup */
		CHECK(chmod(fg, 0755) == 0);
		CHECK(chmod(marker, 0755) == 0);
		CHECK(chmod(ag, 0755) == 0);
		CHECK(chmod(fattr, 0644) == 0);
		CHECK(chmod(au, 0644) == 0);
	}
	fx_done(&fx);
}

static void test_missing_nodes_and_direct_apply(void)
{
	struct fixture fx;
	struct udc_arb_config c;
	struct udc_arb_snapshot s;
	struct udc_arb_report r;
	int wrote = -1;
	int rc;

	fx_init(&fx);
	c = fx_cfg(&fx);
	fx_add_udc(&fx, "udcA", "not attached\n", "USB_UDC_NAME=udcA\n");
	/* Own gadget dir exists but its UDC attribute is missing. */
	CHECK(unlink(fx.own_attr) == 0);
	CHECK(udc_arb_scan(&c, &s) == 0);
	CHECK(s.our_gadget_exists == 1);
	CHECK(s.our_attr_ok == 0);
	CHECK(strcmp(s.our_udc_attr, "") == 0);
	CHECK(udc_arb_decide(&s, "udcA") == UDC_ARB_TAKE);
	rc = udc_arb_apply(&c, UDC_ARB_TAKE, "udcA", &wrote);
	CHECK(rc == -ENOENT);
	CHECK(wrote == 0);
	CHECK(!path_exists(fx.own_attr));	/* never created */
	CHECK(udc_arb_tick(&c, &r) == 0);
	CHECK(r.action == UDC_ARB_TAKE);
	CHECK(r.wrote == 0);
	CHECK(r.write_error == ENOENT);
	CHECK(!path_exists(fx.own_attr));
	CHECK(count_entries(fx.cfg_gadget) == 0);

	/* Non-writing actions never touch anything. */
	wrote = -1;
	CHECK(udc_arb_apply(&c, UDC_ARB_NOOP, "udcA", &wrote) == 0);
	CHECK(wrote == 0);
	wrote = -1;
	CHECK(udc_arb_apply(&c, UDC_ARB_WAIT, "udcA", &wrote) == 0);
	CHECK(wrote == 0);
	wrote = -1;
	CHECK(udc_arb_apply(&c, UDC_ARB_REJECT, "udcA", &wrote) == 0);
	CHECK(wrote == 0);
	CHECK(!path_exists(fx.own_attr));

	/* Invalid UDC names for TAKE are refused before any open(). */
	must_putfile(fx.own_attr, "");
	wrote = -1;
	CHECK(udc_arb_apply(&c, UDC_ARB_TAKE, "", &wrote) == -EINVAL);
	CHECK(wrote == 0);
	CHECK(udc_arb_apply(&c, UDC_ARB_TAKE, "udcA\n", &wrote) == -EINVAL);
	CHECK(udc_arb_apply(&c, UDC_ARB_TAKE, "a b", &wrote) == -EINVAL);
	CHECK(udc_arb_apply(&c, UDC_ARB_TAKE, "../x", &wrote) == -EINVAL);
	CHECK(udc_arb_apply(&c, UDC_ARB_TAKE, NULL, &wrote) == -EINVAL);
	CHECK(wrote == 0);
	CHECK(file_is(fx.own_attr, ""));

	/* RELEASE always writes just a newline to OUR node. */
	wrote = -1;
	rc = udc_arb_apply(&c, UDC_ARB_RELEASE, "anything", &wrote);
	CHECK(rc == 0);
	CHECK(wrote == 1);
	CHECK(file_is(fx.own_attr, "\n"));
	CHECK(path_exists(fx.sys));

	/* Missing configfs root: discovery works, TAKE fails cleanly. */
	c.configfs_root = "/nonexistent/p7udc-configfs";
	CHECK(udc_arb_scan(&c, &s) == 0);
	CHECK(s.our_gadget_exists == 0);
	CHECK(s.udc_count == 1);
	CHECK(udc_arb_decide(&s, "udcA") == UDC_ARB_TAKE);
	CHECK(udc_arb_tick(&c, &r) == 0);
	CHECK(r.action == UDC_ARB_TAKE);
	CHECK(r.wrote == 0);
	CHECK(r.write_error == ENOENT);
	CHECK(!path_exists(c.configfs_root));
	fx_done(&fx);
}

static void test_no_udc_directory(void)
{
	struct fixture fx;
	struct udc_arb_config c;
	struct udc_arb_snapshot s;
	struct udc_arb_report r;
	char udcdir[360], p[520], marker[420];

	fx_init(&fx);
	c = fx_cfg(&fx);
	mkpath(udcdir, sizeof(udcdir), fx.sys, "class/udc", NULL);
	CHECK(rmdir(udcdir) == 0);	/* no /sys/class/udc at all */

	CHECK(udc_arb_scan(&c, &s) == 0);
	CHECK(s.udc_dir_ok == 0);
	CHECK(s.udc_count == 0);
	CHECK(udc_arb_tick(&c, &r) == -ENOENT);
	CHECK(r.action == UDC_ARB_REJECT);
	CHECK(r.wrote == 0);
	CHECK(file_is(fx.own_attr, ""));

	/* An empty but existing class/udc is different from a missing one. */
	must_mkdir(udcdir);
	CHECK(udc_arb_scan(&c, &s) == 0);
	CHECK(s.udc_dir_ok == 1);
	CHECK(udc_arb_tick(&c, &r) == 0);
	CHECK(r.action == UDC_ARB_REJECT);
	CHECK(r.wrote == 0);

	/* Even with class/udc gone, an already-bound ours is still released. */
	CHECK(rmdir(udcdir) == 0);
	mkpath(marker, sizeof(marker), fx.android, "android_usb", NULL);
	must_mkdir(marker);
	must_putfile(fx.own_attr, "udcA\n");
	CHECK(udc_arb_scan(&c, &s) == 0);
	CHECK(s.udc_dir_ok == 0);
	CHECK(s.android_marker == 1);
	CHECK(strcmp(s.our_udc_attr, "udcA") == 0);
	CHECK(udc_arb_tick(&c, &r) == 0);
	CHECK(r.action == UDC_ARB_RELEASE);
	CHECK(strcmp(r.selected, "udcA") == 0);
	CHECK(r.wrote == 1);
	CHECK(r.write_error == 0);
	CHECK(file_is(fx.own_attr, "\n"));

	/* Missing class/udc without a bound gadget: no release attempt. */
	must_putfile(fx.own_attr, "");
	CHECK(udc_arb_tick(&c, &r) == -ENOENT);
	CHECK(r.action == UDC_ARB_REJECT);
	CHECK(r.wrote == 0);
	CHECK(file_is(fx.own_attr, ""));
	mkpath(p, sizeof(p), fx.sys, "class", NULL);
	CHECK(count_entries(p) == 0);
	fx_done(&fx);
}

static void test_invalid_gadget_names_refused(void)
{
	static const char *const bad[] = {
		"android_usb", "myandroid", "Android_USB", "../x", "a/b",
		".hidden", "..", "a b", "g@1", "g;1", "g\n",
	};
	struct fixture fx;
	struct udc_arb_config c;
	struct udc_arb_snapshot s;
	struct udc_arb_report r;
	char p[520];
	char longname[132];
	size_t i;
	enum udc_arb_action a;
	int wrote;

	fx_init(&fx);
	fx_add_udc(&fx, "udcA", "not attached\n", "USB_UDC_NAME=udcA\n");
	for (i = 0; i < sizeof(bad) / sizeof(bad[0]); i++) {
		c = fx_cfg(&fx);
		c.our_gadget = bad[i];
		CHECK(udc_arb_scan(&c, &s) == -EINVAL);
		CHECK(udc_arb_tick(&c, &r) == -EINVAL);
		wrote = -1;
		CHECK(udc_arb_apply(&c, UDC_ARB_TAKE, "udcA", &wrote) == -EINVAL);
		CHECK(wrote == 0);
		CHECK(udc_arb_apply(&c, UDC_ARB_RELEASE, NULL, &wrote) == -EINVAL);
		CHECK(file_is(fx.own_attr, ""));
	}
	memset(longname, 'a', 128);
	longname[128] = '\0';
	c = fx_cfg(&fx);
	c.our_gadget = longname;	/* 128 chars: too long for 127+NUL */
	CHECK(udc_arb_scan(&c, &s) == -EINVAL);
	longname[127] = '\0';		/* 127 chars is the accepted maximum */
	CHECK(strlen(longname) == 127);
	CHECK(udc_arb_scan(&c, &s) == 0);
	CHECK(s.our_gadget_exists == 0);

	/* NULL/empty gadget falls back to the default diagnostic gadget "g1". */
	c = fx_cfg(&fx);
	c.our_gadget = NULL;
	CHECK(udc_arb_scan(&c, &s) == 0);
	CHECK(s.our_gadget_exists == 1);
	a = udc_arb_decide(&s, "udcA");
	CHECK(a == UDC_ARB_TAKE);
	c.our_gadget = "";
	CHECK(udc_arb_scan(&c, &s) == 0);
	CHECK(s.our_gadget_exists == 1);

	/* Alternate valid gadget name is accepted and is the write target. */
	mkpath(p, sizeof(p), fx.cfg_usb_gadget, "diag_g-2.0", NULL);
	must_mkdir(p);
	{
		char u[560];
		char g1before[520];

		mkpath(u, sizeof(u), p, "UDC", NULL);
		must_putfile(u, "keep\n");
		mkpath(g1before, sizeof(g1before), fx.cfg_gadget, "UDC", NULL);
		CHECK(file_is(g1before, ""));
		c = fx_cfg(&fx);
		c.our_gadget = "diag_g-2.0";
		CHECK(udc_arb_scan(&c, &s) == 0);
		CHECK(s.our_gadget_exists == 1);
		CHECK(s.our_attr_ok == 1);
		CHECK(strcmp(s.our_udc_attr, "keep") == 0);
		remove_tree(fx.cfg_gadget);
		CHECK(!path_exists(fx.own_attr));
		CHECK(udc_arb_scan(&c, &s) == 0);
		CHECK(s.our_gadget_exists == 1);
		CHECK(s.foreign_gadget == 0);
		CHECK(strcmp(s.our_udc_attr, "keep") == 0);
		CHECK(udc_arb_decide(&s, "udcA") == UDC_ARB_REJECT);
		must_putfile(u, "");
		CHECK(udc_arb_tick(&c, &r) == 0);
		CHECK(r.action == UDC_ARB_TAKE);
		CHECK(strcmp(r.selected, "udcA") == 0);
		CHECK(r.wrote == 1);
		CHECK(r.write_error == 0);
		CHECK(file_is(u, "udcA\n"));
		CHECK(!path_exists(fx.own_attr));	/* g1 was never a target */
	}
	fx_done(&fx);
}

int main(void)
{
	printf("udc_arbiter_test: fake sysfs/configfs trees under /tmp\n");
	RUN(test_api_surface_and_names);
	RUN(test_discovery_sorting_and_overflow);
	RUN(test_take_then_noop_then_kernel_bind);
	RUN(test_busy_udc_skipped_for_next_free);
	RUN(test_state_must_be_exactly_not_attached);
	RUN(test_uevent_driver_variants);
	RUN(test_own_attr_values);
	RUN(test_android_marker_release_and_reacquire);
	RUN(test_foreign_configfs_gadgets);
	RUN(test_android_root_gadget_same_name_is_foreign);
	RUN(test_same_usb_gadget_dir_deduplicated);
	RUN(test_foreign_nodes_never_written);
	RUN(test_missing_nodes_and_direct_apply);
	RUN(test_no_udc_directory);
	RUN(test_invalid_gadget_names_refused);
	printf("udc_arbiter_test: checks=%d failures=%d\n", g_checks, g_fails);
	return g_fails == 0 ? 0 : 1;
}
