/*
 * udc_arbiter - UDC ownership arbitration between Android's USB gadget and
 * the independent begonia USB diagnostic gadget.
 *
 * Pure libc, no threads, no dynamic allocation, static-friendly (C11).
 * The helper ONLY ever writes <configfs_root>/usb_gadget/<our_gadget>/UDC
 * (its own gadget).  Android's /config/android_usb node and every other
 * configfs gadget are read-only observations.
 */
#ifndef UDC_ARBITER_H
#define UDC_ARBITER_H

#ifdef __cplusplus
extern "C" {
#endif

#define UDC_ARB_MAX_UDCS   8
#define UDC_ARB_NAME_LEN   128
#define UDC_ARB_STATE_LEN  64
#define UDC_ARB_PATH_LEN   512

/* Decision for one UDC (same state machine as the kernel observer core). */
enum udc_arb_action {
	UDC_ARB_NOOP = 0,	/* ours already bound here; nothing to do */
	UDC_ARB_WAIT,		/* owned/claimed by someone else or not ready */
	UDC_ARB_TAKE,		/* free and no Android gadget is in sight */
	UDC_ARB_RELEASE,	/* ours is bound but Android appeared: yield */
	UDC_ARB_REJECT		/* inconsistent or foreign sysfs state */
};

struct udc_arb_config {
	const char *sysfs_root;		/* default "/sys" */
	const char *configfs_root;	/* default "/sys/kernel/config" */
	const char *android_root;	/* default "/config" -> <root>/android_usb */
	const char *our_gadget;		/* default "g1" (diagnostic gadget) */
};

struct udc_arb_udc {
	char name[UDC_ARB_NAME_LEN];
	char state[UDC_ARB_STATE_LEN];	/* trimmed state_show() text */
	int state_ok;			/* 0: state unreadable -> REJECT */
	int uevent_ok;			/* 0: uevent unreadable -> conservative */
	int driver_bound;		/* USB_UDC_DRIVER=... non-empty */
};

struct udc_arb_snapshot {
	struct udc_arb_udc udc[UDC_ARB_MAX_UDCS];
	unsigned int udc_count;
	int udc_dir_ok;			/* /sys/class/udc was listable */
	int more_udcs;			/* > UDC_ARB_MAX_UDCS entries existed */
	int our_gadget_exists;		/* <configfs>/usb_gadget/<ours> is a dir */
	int our_attr_ok;		/* our UDC attribute was readable */
	char our_udc_attr[UDC_ARB_NAME_LEN];	/* "" = unbound, "none" normalised */
	int android_marker;		/* <android_root>/android_usb exists */
	int foreign_gadget;		/* a gadget other than ours exists */
	char foreign_name[UDC_ARB_NAME_LEN];
	char foreign_udc[UDC_ARB_NAME_LEN];	/* its UDC attr, "" if unbound */
};

struct udc_arb_report {
	struct udc_arb_snapshot snap;
	unsigned int tick;
	enum udc_arb_action action;	/* decision taken on this tick */
	char selected[UDC_ARB_NAME_LEN];	/* UDC involved ("" if none) */
	int wrote;			/* 1 if our UDC attribute was written */
	int write_error;		/* 0 or errno of the failed write */
};

void udc_arb_default_config(struct udc_arb_config *cfg);

/* (a) Discover UDCs and their state; inspect our gadget + Android evidence. */
int udc_arb_scan(const struct udc_arb_config *cfg, struct udc_arb_snapshot *s);

/* (b) Pure decision for one discovered UDC name (no side effects). */
enum udc_arb_action udc_arb_decide(const struct udc_arb_snapshot *s,
				   const char *udc);

const char *udc_arb_action_name(enum udc_arb_action a);

/*
 * (d) Apply TAKE/RELEASE.  The ONLY writable path is our own gadget's UDC
 * attribute.  TAKE writes "<udc>\n"; RELEASE writes "\n" (unbind).
 * Returns 0 on success (or when nothing needed writing); negative errno on
 * refusal/failure; *wrote is set to 1 only after a complete write.
 */
int udc_arb_apply(const struct udc_arb_config *cfg, enum udc_arb_action a,
		  const char *udc, int *wrote);

/*
 * One poll iteration: scan, choose, apply.  Returns 0 if the scan ran
 * (inspect rep->action / rep->write_error); negative errno if /sys/class/udc
 * could not be opened at all and there was nothing else to act on.
 */
int udc_arb_tick(const struct udc_arb_config *cfg, struct udc_arb_report *rep);

#ifdef __cplusplus
}
#endif
#endif /* UDC_ARBITER_H */
