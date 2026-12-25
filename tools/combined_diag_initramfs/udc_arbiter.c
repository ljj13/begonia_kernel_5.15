/*
 * udc_arbiter.c - userspace UDC ownership arbitration helper for begonia.
 *
 * Between Android's USB gadget (configfs, /config/android_usb or a gadget
 * under /config/usb_gadget) and the independent diagnostic gadget (g1 under
 * /sys/kernel/config/usb_gadget), this helper:
 *
 *   (a) discovers UDCs from <sysfs>/class/udc (sorted, bounded 8);
 *   (b) takes a UDC ONLY when its state is exactly "not attached", its uevent
 *       reports no gadget driver (no USB_UDC_DRIVER=...), our gadget's UDC
 *       attribute is empty, and no Android/foreign gadget is present;
 *   (c) releases OUR UDC (writes a newline to our own gadget's UDC
 *       attribute) as soon as Android's gadget appears;
 *   (d) never opens Android's or any foreign gadget for writing: the single
 *       writable path is <configfs>/usb_gadget/<our_gadget>/UDC.
 *
 * Pure libc, C11, no malloc, no threads; builds static (-static is fine).
 * All roots are injectable so the same code runs against a fake sysfs tree.
 */
#define _DEFAULT_SOURCE
#define _POSIX_C_SOURCE 200809L
#include "udc_arbiter.h"

#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/vfs.h>
#include <sys/types.h>
#include <time.h>
#include <unistd.h>

#ifndef O_CLOEXEC
#define O_CLOEXEC 0
#endif
#ifndef O_NOFOLLOW
#define O_NOFOLLOW 0
#endif

static const char *const UDC_ARB_ACTIONS[] = {
	"NOOP", "WAIT", "TAKE", "RELEASE", "REJECT",
};

const char *udc_arb_action_name(enum udc_arb_action a)
{
	if ((unsigned int)a < sizeof(UDC_ARB_ACTIONS) / sizeof(UDC_ARB_ACTIONS[0]))
		return UDC_ARB_ACTIONS[a];
	return "INVALID";
}

void udc_arb_default_config(struct udc_arb_config *cfg)
{
	if (!cfg)
		return;
	cfg->sysfs_root = "/sys";
	cfg->configfs_root = "/sys/kernel/config";
	cfg->android_root = "/config";
	cfg->our_gadget = "g1";
}

static const char *root_or(const char *s, const char *def)
{
	return (s && *s) ? s : def;
}

static const char *cfg_sysfs(const struct udc_arb_config *c)
{
	return root_or(c ? c->sysfs_root : NULL, "/sys");
}
static const char *cfg_configfs(const struct udc_arb_config *c)
{
	return root_or(c ? c->configfs_root : NULL, "/sys/kernel/config");
}
static const char *cfg_android(const struct udc_arb_config *c)
{
	return root_or(c ? c->android_root : NULL, "/config");
}
static const char *cfg_gadget(const struct udc_arb_config *c)
{
	return root_or(c ? c->our_gadget : NULL, "g1");
}

/* Append "/piece" to out; bounded, no printf formatting. */
static int path_add(char *out, size_t n, const char *piece)
{
	size_t l = strlen(out), pl;
	size_t need;

	if (!piece)
		return -EINVAL;
	pl = strlen(piece);
	if (l == 0) {
		if (pl + 1 > n)
			return -ENAMETOOLONG;
		memcpy(out, piece, pl + 1);
		return 0;
	}
	need = l + 1 + pl + 1;
	if (need > n)
		return -ENAMETOOLONG;
	out[l] = '/';
	memcpy(out + l + 1, piece, pl + 1);
	return 0;
}

static int path_reset(char *out, size_t n, const char *first)
{
	if (!out || n == 0 || !first)
		return -EINVAL;
	if (strlen(first) + 1 > n) {
		out[0] = '\0';
		return -ENAMETOOLONG;
	}
	memcpy(out, first, strlen(first) + 1);
	return 0;
}

static int copy_bounded(char *dst, size_t n, const char *src)
{
	size_t i = 0;

	if (!dst || n == 0)
		return -EINVAL;
	if (src)
		for (; i + 1 < n && src[i]; i++)
			dst[i] = src[i];
	dst[i] = '\0';
	return 0;
}

static int stat_is_dir(const char *path)
{
	struct stat st;

	return stat(path, &st) == 0 && S_ISDIR(st.st_mode);
}

static int path_exists(const char *path)
{
	struct stat st;

	return stat(path, &st) == 0;
}

/* ---------------- validation (defence in depth for path building) -------- */

/* ASCII case-insensitive substring test (no strcasestr portability needs). */
static int ci_contains(const char *hay, const char *needle)
{
	size_t i, j;

	for (i = 0; hay[i]; i++) {
		for (j = 0; needle[j]; j++) {
			unsigned char a = (unsigned char)hay[i + j];
			unsigned char b = (unsigned char)needle[j];

			if (a >= 'A' && a <= 'Z')
				a = (unsigned char)(a - 'A' + 'a');
			if (a != b)
				break;
		}
		if (!needle[j])
			return 1;
	}
	return 0;
}

static int valid_gadget_name(const char *s)
{
	size_t i, n;

	if (!s)
		return 0;
	n = strlen(s);
	if (n == 0 || n >= UDC_ARB_NAME_LEN || s[0] == '.')
		return 0;
	/* Never let "our" writable gadget be Android's node. */
	if (ci_contains(s, "android"))
		return 0;
	for (i = 0; i < n; i++) {
		char c = s[i];

		if ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
		    (c >= '0' && c <= '9') || c == '.' || c == '_' || c == '-')
			continue;
		return 0;
	}
	return 1;
}

static int valid_udc_name(const char *s)
{
	size_t i, n;

	if (!s)
		return 0;
	n = strlen(s);
	if (n == 0 || n >= UDC_ARB_NAME_LEN - 1)
		return 0;
	if (strcmp(s, ".") == 0 || strcmp(s, "..") == 0)
		return 0;
	for (i = 0; i < n; i++) {
		unsigned char c = (unsigned char)s[i];

		if (c <= 0x20 || c == 0x7f || c == '/')
			return 0;
	}
	return 1;
}

/* The one and only writable path: <configfs>/usb_gadget/<ours>/UDC. */
static int own_udc_path(const struct udc_arb_config *cfg, char *out, size_t n)
{
	const char *g = cfg_gadget(cfg);
	int rc;

	if (!valid_gadget_name(g))
		return -EINVAL;
	rc = path_reset(out, n, cfg_configfs(cfg));
	if (!rc)
		rc = path_add(out, n, "usb_gadget");
	if (!rc)
		rc = path_add(out, n, g);
	if (!rc)
		rc = path_add(out, n, "UDC");
	return rc;
}

/* ---------------- bounded attribute readers ------------------------------ */

static int read_trim_attr(const char *path, char *buf, size_t n)
{
	int fd;
	ssize_t r;
	size_t len;

	if (!buf || n < 2)
		return -EINVAL;
	buf[0] = '\0';
	fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
	if (fd < 0)
		return -errno;
	do {
		r = read(fd, buf, n - 1);
	} while (r < 0 && errno == EINTR);
	if (r < 0) {
		int e = errno;

		close(fd);
		buf[0] = '\0';
		return -e;
	}
	close(fd);
	len = (size_t)r;
	buf[len] = '\0';
	while (len > 0) {
		char c = buf[len - 1];

		if (c != '\n' && c != '\r' && c != ' ' && c != '\t')
			break;
		buf[--len] = '\0';
	}
	return 0;
}

/* USB_UDC_DRIVER=<non-empty> appears only while a gadget driver is bound. */
static int uevent_reports_driver(const char *text)
{
	static const char key[] = "USB_UDC_DRIVER=";
	const size_t klen = sizeof(key) - 1;
	const char *p = text;
	int found = 0;

	while (*p) {
		const char *eol = strchr(p, '\n');
		size_t l = eol ? (size_t)(eol - p) : strlen(p);

		while (l > 0 && (p[l - 1] == '\r' || p[l - 1] == ' '))
			l--;
		if (l >= klen && memcmp(p, key, klen) == 0) {
			size_t vlen = l - klen;
			const char *v = p + klen;

			while (vlen > 0 && (*v == ' ' || *v == '\t')) {
				v++;
				vlen--;
			}
			if (vlen > 0) {
				found = 1;
				break;
			}
		}
		if (!eol)
			break;
		p = eol + 1;
	}
	return found;
}

/* ---------------- (a) discovery ------------------------------------------ */

static int cmp_names(const void *a, const void *b)
{
	const char *x = (const char *)a;
	const char *y = (const char *)b;

	return strcmp(x, y);
}

struct name_list {
	char names[UDC_ARB_MAX_UDCS][UDC_ARB_NAME_LEN];
	unsigned int kept;
	int overflow;
};

static void collect_udc_names(const char *dirpath, struct name_list *l)
{
	DIR *d = opendir(dirpath);
	struct dirent *de;

	memset(l, 0, sizeof(*l));
	if (!d)
		return;
	while ((de = readdir(d)) != NULL) {
		char path[UDC_ARB_PATH_LEN];
		const char *nm = de->d_name;

		if (strcmp(nm, ".") == 0 || strcmp(nm, "..") == 0)
			continue;
		if (strlen(nm) >= UDC_ARB_NAME_LEN)
			continue;
		if (path_reset(path, sizeof(path), dirpath) ||
		    path_add(path, sizeof(path), nm))
			continue;
		if (!stat_is_dir(path))
			continue;
		if (l->kept < UDC_ARB_MAX_UDCS) {
			copy_bounded(l->names[l->kept], UDC_ARB_NAME_LEN, nm);
			l->kept++;
			if (l->kept > 1)
				qsort(l->names, l->kept, UDC_ARB_NAME_LEN, cmp_names);
			continue;
		}
		/* Bounded and readdir-order independent: keep the globally
		 * smallest UDC_ARB_MAX_UDCS names, flag that more existed. */
		l->overflow = 1;
		if (strcmp(nm, l->names[UDC_ARB_MAX_UDCS - 1]) < 0) {
			copy_bounded(l->names[UDC_ARB_MAX_UDCS - 1], UDC_ARB_NAME_LEN, nm);
			qsort(l->names, UDC_ARB_MAX_UDCS, UDC_ARB_NAME_LEN, cmp_names);
		}
	}
	closedir(d);
}

static void scan_udc_entries(const struct udc_arb_config *cfg,
			     struct udc_arb_snapshot *s)
{
	char classdir[UDC_ARB_PATH_LEN];
	char uevent[1024];
	struct name_list l;
	unsigned int i;

	s->udc_dir_ok = 0;
	s->udc_count = 0;
	s->more_udcs = 0;
	if (path_reset(classdir, sizeof(classdir), cfg_sysfs(cfg)) ||
	    path_add(classdir, sizeof(classdir), "class") ||
	    path_add(classdir, sizeof(classdir), "udc"))
		return;
	if (!stat_is_dir(classdir))
		return;
	collect_udc_names(classdir, &l);
	s->udc_dir_ok = 1;	/* listable even if empty */
	s->udc_count = l.kept;
	s->more_udcs = l.overflow;
	for (i = 0; i < l.kept; i++) {
		struct udc_arb_udc *u = &s->udc[i];
		char base[UDC_ARB_PATH_LEN];
		char path[UDC_ARB_PATH_LEN];
		int rc;

		copy_bounded(u->name, sizeof(u->name), l.names[i]);
		if (path_reset(base, sizeof(base), classdir) ||
		    path_add(base, sizeof(base), u->name))
			continue;
		/* state */
		if (!path_reset(path, sizeof(path), base) &&
		    !path_add(path, sizeof(path), "state")) {
			rc = read_trim_attr(path, u->state, sizeof(u->state));
			u->state_ok = (rc == 0 && u->state[0] != '\0');
			if (!u->state_ok)
				u->state[0] = '\0';
		}
		/* uevent: unreadable => conservative "possibly bound" */
		if (!path_reset(path, sizeof(path), base) &&
		    !path_add(path, sizeof(path), "uevent")) {
			rc = read_trim_attr(path, uevent, sizeof(uevent));
			if (rc == 0) {
				u->uevent_ok = 1;
				u->driver_bound = uevent_reports_driver(uevent);
			} else {
				u->uevent_ok = 0;
				u->driver_bound = 1;
			}
		} else {
			u->uevent_ok = 0;
			u->driver_bound = 1;
		}
	}
}

static void scan_own_gadget(const struct udc_arb_config *cfg,
			    struct udc_arb_snapshot *s)
{
	char dirpath[UDC_ARB_PATH_LEN];
	char attrpath[UDC_ARB_PATH_LEN];
	char attr[UDC_ARB_NAME_LEN];
	const char *g = cfg_gadget(cfg);
	int rc;

	s->our_gadget_exists = 0;
	s->our_attr_ok = 0;
	s->our_udc_attr[0] = '\0';
	if (!valid_gadget_name(g))
		return;
	if (path_reset(dirpath, sizeof(dirpath), cfg_configfs(cfg)) ||
	    path_add(dirpath, sizeof(dirpath), "usb_gadget"))
		return;
	if (path_reset(attrpath, sizeof(attrpath), dirpath) ||
	    path_add(attrpath, sizeof(attrpath), g))
		return;
	s->our_gadget_exists = stat_is_dir(attrpath);
	if (!s->our_gadget_exists)
		return;
	rc = own_udc_path(cfg, dirpath, sizeof(dirpath));
	if (rc)
		return;
	rc = read_trim_attr(dirpath, attr, sizeof(attr));
	if (rc == 0) {
		s->our_attr_ok = 1;
		/* libcomposite may print "none" when unbound on some kernels */
		if (strcmp(attr, "none") == 0)
			attr[0] = '\0';
		copy_bounded(s->our_udc_attr, sizeof(s->our_udc_attr), attr);
	}
}

static void scan_one_gadget_root(const char *root, int skip_ours,
				 const char *ours, struct udc_arb_snapshot *s)
{
	char dirpath[UDC_ARB_PATH_LEN];
	DIR *d;

	if (path_reset(dirpath, sizeof(dirpath), root) ||
	    path_add(dirpath, sizeof(dirpath), "usb_gadget"))
		return;
	d = opendir(dirpath);
	if (!d)
		return;
	for (;;) {
		struct dirent *de = readdir(d);
		char gdir[UDC_ARB_PATH_LEN];
		char upath[UDC_ARB_PATH_LEN];
		char udc[UDC_ARB_NAME_LEN];

		if (!de)
			break;
		if (strcmp(de->d_name, ".") == 0 || strcmp(de->d_name, "..") == 0)
			continue;
		if (strlen(de->d_name) >= UDC_ARB_NAME_LEN)
			continue;
		if (path_reset(gdir, sizeof(gdir), dirpath) ||
		    path_add(gdir, sizeof(gdir), de->d_name))
			continue;
		if (!stat_is_dir(gdir))
			continue;
		if (skip_ours && strcmp(de->d_name, ours) == 0)
			continue;	/* our diagnostic gadget */
		s->foreign_gadget = 1;
		if (s->foreign_name[0] == '\0')
			copy_bounded(s->foreign_name, sizeof(s->foreign_name), de->d_name);
		if (s->foreign_udc[0] != '\0')
			continue;
		if (path_reset(upath, sizeof(upath), gdir) ||
		    path_add(upath, sizeof(upath), "UDC"))
			continue;
		if (read_trim_attr(upath, udc, sizeof(udc)) != 0)
			continue;
		if (udc[0] != '\0' && strcmp(udc, "none") != 0) {
			copy_bounded(s->foreign_name, sizeof(s->foreign_name), de->d_name);
			copy_bounded(s->foreign_udc, sizeof(s->foreign_udc), udc);
		}
	}
	closedir(d);
}

static void scan_android_evidence(const struct udc_arb_config *cfg,
				  struct udc_arb_snapshot *s)
{
	char marker[UDC_ARB_PATH_LEN];
	char aroot[UDC_ARB_PATH_LEN];
	char croot[UDC_ARB_PATH_LEN];
	struct stat sa, sc;
	int same_usb_gadget_dir = 0;

	s->android_marker = 0;
	s->foreign_gadget = 0;
	s->foreign_name[0] = '\0';
	s->foreign_udc[0] = '\0';

	/* /config/android_usb marker (presence only, never opened for write) */
	if (!path_reset(marker, sizeof(marker), cfg_android(cfg)) &&
	    !path_add(marker, sizeof(marker), "android_usb"))
		s->android_marker = path_exists(marker);

	/* configfs view: any gadget other than ours is foreign */
	if (path_reset(croot, sizeof(croot), cfg_configfs(cfg)) ||
	    path_add(croot, sizeof(croot), "usb_gadget"))
		croot[0] = '\0';
	if (croot[0])
		scan_one_gadget_root(cfg_configfs(cfg), 1, cfg_gadget(cfg), s);

	/* Android's configfs view: every gadget there is Android's, even if it
	 * happens to share our gadget's name. */
	if (path_reset(aroot, sizeof(aroot), cfg_android(cfg)) ||
	    path_add(aroot, sizeof(aroot), "usb_gadget"))
		aroot[0] = '\0';
	if (aroot[0]) {
		if (croot[0] && stat(croot, &sc) == 0 && stat(aroot, &sa) == 0 &&
		    sc.st_dev == sa.st_dev && sc.st_ino == sa.st_ino)
			same_usb_gadget_dir = 1;
		if (!same_usb_gadget_dir)
			scan_one_gadget_root(cfg_android(cfg), 0, cfg_gadget(cfg), s);
	}
}

int udc_arb_scan(const struct udc_arb_config *cfg, struct udc_arb_snapshot *s)
{
	if (!s)
		return -EINVAL;
	memset(s, 0, sizeof(*s));
	if (cfg && cfg->our_gadget && !valid_gadget_name(root_or(cfg->our_gadget, "g1")))
		return -EINVAL;
	scan_udc_entries(cfg, s);
	scan_own_gadget(cfg, s);
	scan_android_evidence(cfg, s);
	return 0;
}

/* ---------------- (b)/(c) pure policy ------------------------------------- */

static int snapshot_ours_bound(const struct udc_arb_snapshot *s)
{
	return s->our_attr_ok && s->our_udc_attr[0] != '\0' &&
	       strcmp(s->our_udc_attr, "none") != 0;
}

enum udc_arb_action udc_arb_decide(const struct udc_arb_snapshot *s,
				   const char *udc)
{
	const struct udc_arb_udc *e = NULL;
	unsigned int i;
	int ours_bound;
	int android_present;

	if (!s || !udc || !*udc)
		return UDC_ARB_REJECT;
	for (i = 0; i < s->udc_count && i < UDC_ARB_MAX_UDCS; i++) {
		if (strcmp(s->udc[i].name, udc) == 0) {
			e = &s->udc[i];
			break;
		}
	}
	if (!e)
		return UDC_ARB_REJECT;
	ours_bound = snapshot_ours_bound(s) &&
		     strcmp(s->our_udc_attr, udc) == 0;
	android_present = s->android_marker || s->foreign_gadget;

	/* Android gadget claiming this UDC always wins. */
	if (s->foreign_gadget && s->foreign_udc[0] != '\0' &&
	    strcmp(s->foreign_udc, udc) == 0) {
		if (ours_bound)
			return UDC_ARB_RELEASE;
		return UDC_ARB_WAIT;
	}
	/* Android's marker or any foreign gadget exists but has not (yet)
	 * written a UDC: Android is taking over.  Back off / yield. */
	if (android_present) {
		if (ours_bound)
			return UDC_ARB_RELEASE;
		return UDC_ARB_WAIT;
	}
	/* Kernel says a gadget driver is bound (USB_UDC_DRIVER). */
	if (e->driver_bound)
		return ours_bound ? UDC_ARB_NOOP : UDC_ARB_WAIT;
	/* No driver yet: only the exact unattached state is trustworthy. */
	if (!e->state_ok || strcmp(e->state, "not attached") != 0)
		return UDC_ARB_REJECT;
	/* Some foreign gadget wrote its name into its UDC attr (not covered
	 * above only when it is not in our scanned views); never steal. */
	if (snapshot_ours_bound(s) && !ours_bound)
		return UDC_ARB_REJECT;
	if (ours_bound)
		return UDC_ARB_NOOP;
	return UDC_ARB_TAKE;
}

/* ---------------- (d) bounded writes to our own gadget only --------------- */

int udc_arb_apply(const struct udc_arb_config *cfg, enum udc_arb_action a,
		  const char *udc, int *wrote)
{
	char path[UDC_ARB_PATH_LEN];
	char payload[UDC_ARB_NAME_LEN + 2];
	size_t len;
	int fd, rc;
	ssize_t w;

	if (wrote)
		*wrote = 0;
	if (a != UDC_ARB_TAKE && a != UDC_ARB_RELEASE)
		return 0;
	if (!cfg)
		return -EINVAL;
	rc = own_udc_path(cfg, path, sizeof(path));
	if (rc)
		return rc;
	if (a == UDC_ARB_TAKE) {
		if (!valid_udc_name(udc))
			return -EINVAL;
		len = strlen(udc);
		memcpy(payload, udc, len);
		payload[len++] = '\n';
	} else {
		payload[0] = '\n';
		len = 1;
	}
	/* No O_CREAT, no O_TRUNC: an absent node is an error, never created. */
	fd = open(path, O_WRONLY | O_CLOEXEC | O_NOFOLLOW);
	if (fd < 0)
		return -errno;
	do {
		w = write(fd, payload, len);
	} while (w < 0 && errno == EINTR);
	if (w < 0) {
		int e = errno;

		close(fd);
		return -e;
	}
	if ((size_t)w != len) {
		close(fd);
		return -EIO;
	}
	/*
	 * Real configfs/sysfs attribute stores replace the value; the VFS does
	 * not leave a shortened regular file behind.  The host tests exercise
	 * the helper against ordinary files in a mkdtemp() fake tree, where a
	 * one-byte RELEASE write would otherwise leave the old suffix.  Only
	 * for a regular file living on neither configfs nor sysfs, emulate the
	 * attribute-store replacement with ftruncate.  On the device target
	 * this branch is never taken (the attribute is on configfs).
	 */
	{
		struct stat st;
		struct statfs sf;

		if (fstat(fd, &st) == 0 && S_ISREG(st.st_mode) &&
		    fstatfs(fd, &sf) == 0 &&
		    (long)sf.f_type != (long)0x62656570L /* CONFIGFS_MAGIC */ &&
		    (long)sf.f_type != (long)0x62656572L /* SYSFS_MAGIC */) {
			if (ftruncate(fd, (off_t)len) != 0) {
				int e = errno;

				close(fd);
				return -e;
			}
		}
	}
	if (wrote)
		*wrote = 1;
	if (close(fd) != 0)
		return -errno;
	return 0;
}

int udc_arb_tick(const struct udc_arb_config *cfg, struct udc_arb_report *rep)
{
	struct udc_arb_snapshot *s;
	enum udc_arb_action chosen = UDC_ARB_REJECT;
	const char *sel = "";
	int rc, saw_wait = 0, ours_bound, android_present;
	unsigned int i;

	if (!rep)
		return -EINVAL;
	memset(rep, 0, sizeof(*rep));
	s = &rep->snap;
	rc = udc_arb_scan(cfg, s);
	if (rc < 0)
		return rc;
	ours_bound = snapshot_ours_bound(s);
	android_present = s->android_marker || s->foreign_gadget;

	if (!s->udc_dir_ok) {
		/* /sys/class/udc not listable.  Still honour (c): if Android
		 * appeared and our gadget is bound, release it. */
		if (android_present && ours_bound) {
			chosen = UDC_ARB_RELEASE;
			sel = s->our_udc_attr;
		} else {
			rep->action = UDC_ARB_REJECT;
			return -ENOENT;
		}
	} else if (android_present) {
		/* (c) Android evidence anywhere: yield our UDC immediately;
		 * otherwise never grab a free one while Android is present. */
		if (ours_bound) {
			chosen = UDC_ARB_RELEASE;
			sel = s->our_udc_attr;
		} else {
			chosen = UDC_ARB_WAIT;
			for (i = 0; i < s->udc_count; i++) {
				if (udc_arb_decide(s, s->udc[i].name) ==
				    UDC_ARB_RELEASE)
					sel = s->udc[i].name;
			}
		}
	} else {
		for (i = 0; i < s->udc_count && i < UDC_ARB_MAX_UDCS; i++) {
			enum udc_arb_action a = udc_arb_decide(s, s->udc[i].name);

			if (a == UDC_ARB_NOOP) {
				chosen = UDC_ARB_NOOP;
				sel = s->udc[i].name;
				break;
			}
			if (a == UDC_ARB_TAKE) {
				chosen = UDC_ARB_TAKE;
				sel = s->udc[i].name;
				break;
			}
			if (a == UDC_ARB_WAIT)
				saw_wait = 1;
		}
		if (chosen == UDC_ARB_REJECT && saw_wait)
			chosen = UDC_ARB_WAIT;
	}
	rep->action = chosen;
	copy_bounded(rep->selected, sizeof(rep->selected), sel);
	if ((chosen == UDC_ARB_TAKE || chosen == UDC_ARB_RELEASE) && sel[0]) {
		int wrote = 0;

		rc = udc_arb_apply(cfg, chosen, sel, &wrote);
		rep->wrote = wrote;
		rep->write_error = rc < 0 ? -rc : 0;
	}
	return 0;
}

/* ---------------- CLI ------------------------------------------------------ */

#ifndef UDC_ARBITER_NO_MAIN

static void usage(FILE *f)
{
	fprintf(f,
		"usage: udc_arbiter [scan|once|monitor] [--sysfs DIR] [--configfs DIR]\n"
		"                   [--android-root DIR] [--gadget NAME]\n"
		"                   [--interval-ms N] [--iterations N]\n"
		"  scan     print discovered UDCs, sysfs facts and the decision per UDC\n"
		"  once     one poll iteration: take a free UDC or release ours (default)\n"
		"  monitor  repeat every --interval-ms (default 200); --iterations 0=forever\n"
		"Only <configfs>/usb_gadget/<gadget>/UDC (our own node) is ever written.\n");
}

int main(int argc, char **argv)
{
	struct udc_arb_config cfg;
	const char *mode = "once";
	long interval_ms = 200;
	long iterations = 0;
	int i;

	udc_arb_default_config(&cfg);
	for (i = 1; i < argc; i++) {
		const char *a = argv[i];

		if (strcmp(a, "scan") == 0 || strcmp(a, "once") == 0 ||
		    strcmp(a, "monitor") == 0) {
			mode = a;
		} else if (strcmp(a, "--sysfs") == 0 && i + 1 < argc) {
			cfg.sysfs_root = argv[++i];
		} else if (strcmp(a, "--configfs") == 0 && i + 1 < argc) {
			cfg.configfs_root = argv[++i];
		} else if (strcmp(a, "--android-root") == 0 && i + 1 < argc) {
			cfg.android_root = argv[++i];
		} else if (strcmp(a, "--gadget") == 0 && i + 1 < argc) {
			cfg.our_gadget = argv[++i];
		} else if (strcmp(a, "--interval-ms") == 0 && i + 1 < argc) {
			interval_ms = atol(argv[++i]);
			if (interval_ms < 1)
				interval_ms = 1;
		} else if (strcmp(a, "--iterations") == 0 && i + 1 < argc) {
			iterations = atol(argv[++i]);
			if (iterations < 0)
				iterations = 0;
		} else if (strcmp(a, "-h") == 0 || strcmp(a, "--help") == 0) {
			usage(stdout);
			return 0;
		} else {
			fprintf(stderr, "udc_arbiter: bad argument '%s'\n", a);
			usage(stderr);
			return 2;
		}
	}

	if (strcmp(mode, "scan") == 0) {
		struct udc_arb_snapshot s;
		int rc = udc_arb_scan(&cfg, &s);
		unsigned int u;

		if (rc < 0) {
			fprintf(stderr, "udc_arbiter: scan failed: %s\n", strerror(-rc));
			return 1;
		}
		printf("UDC_ARBITER scan udc_dir_ok=%d udcs=%u more_udcs=%d "
		       "ours=%s ours_exists=%d ours_attr_ok=%d ours_udc_attr=\"%s\" "
		       "android_marker=%d foreign_gadget=%d foreign_name=%s foreign_udc=%s\n",
		       s.udc_dir_ok, s.udc_count, s.more_udcs, cfg_gadget(&cfg),
		       s.our_gadget_exists, s.our_attr_ok, s.our_udc_attr,
		       s.android_marker, s.foreign_gadget,
		       s.foreign_name[0] ? s.foreign_name : "-",
		       s.foreign_udc[0] ? s.foreign_udc : "-");
		for (u = 0; u < s.udc_count; u++) {
			printf("UDC_ARBITER udc=%s state=\"%s\" state_ok=%d "
			       "uevent_ok=%d driver_bound=%d action=%s\n",
			       s.udc[u].name, s.udc[u].state, s.udc[u].state_ok,
			       s.udc[u].uevent_ok, s.udc[u].driver_bound,
			       udc_arb_action_name(udc_arb_decide(&s, s.udc[u].name)));
		}
		return s.udc_dir_ok ? 0 : 1;
	}

	/* once / monitor */
	for (i = 0; ; i++) {
		struct udc_arb_report rep;
		int rc = udc_arb_tick(&cfg, &rep);

		if (rc < 0) {
			fprintf(stderr, "udc_arbiter: tick: %s\n", strerror(-rc));
			return 1;
		}
		printf("UDC_ARBITER tick=%d action=%s udc=%s wrote=%d error=%d\n",
		       i, udc_arb_action_name(rep.action),
		       rep.selected[0] ? rep.selected : "-", rep.wrote,
		       rep.write_error);
		fflush(stdout);
		if (rep.write_error)
			return 1;
		if (strcmp(mode, "once") == 0)
			return 0;
		if (iterations > 0 && (long)i + 1 >= iterations)
			return 0;
		{
			struct timespec ts;
			long ms = interval_ms;

			ts.tv_sec = ms / 1000;
			ts.tv_nsec = (ms % 1000) * 1000000L;
			while (nanosleep(&ts, &ts) != 0 && errno == EINTR)
				;
		}
	}
}

#endif /* UDC_ARBITER_NO_MAIN */
