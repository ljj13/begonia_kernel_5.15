/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef _LINUX_BEGONIA_GNSS_H
#define _LINUX_BEGONIA_GNSS_H

/* Platform data for a begonia-stp-gnss child. The parent must unregister
 * the child synchronously before tearing down WMT or its callback code.
 * All calls run in process context. claim() must exclusively reserve and
 * flush channel 2, acquire GPS power and verify readiness, unwinding on
 * any negative errno. recv() must be bounded and nonblocking, returning
 * bytes, zero, or -EAGAIN when idle. Lost ownership/reset is fatal; do
 * not silently switch generations. release() drops the reservation and
 * the same power vote. No raw vendor boolean return values here.
 */
struct begonia_gnss_link {
	void *ctx;
	int (*claim)(void *ctx, unsigned int channel);
	int (*recv)(void *ctx, unsigned int channel, unsigned char *buf, unsigned int size);
	int (*release)(void *ctx, unsigned int channel);
};
#endif
