/* SPDX-License-Identifier: GPL-2.0-only */
/* Caller serializes. Domains own SRAM/GPU rails via MFG_ASYNC and MFG.
 * pm_runtime_put_sync_suspend consumes the reference even on error. Never
 * put it twice, or tear down the remaining parents after a failed put.
 */
struct bkg_seq {
	unsigned int refs;
	bool gated, fault, draining;
	int (*get)(unsigned int);
	int (*put)(unsigned int);
	int (*rails)(void);
	int (*gate)(bool);
};

static int bkg_stop(struct bkg_seq *s)
{
	int rc;

	if (s->fault)
		return -EIO;
	if (s->gated) {
		rc = s->gate(false);
		if (rc)
			return rc;
		s->gated = false;
	}
	while (s->refs) {
		rc = s->put(--s->refs);
		if (rc < 0) {
			s->fault = true;
			return rc;
		}
	}
	return 0;
}

/* Serialize with GED. Drop the lock around vendor callbacks, which can
 * themselves query power state. No new transition may enter this window. */
static int bkg_begin_idle(struct bkg_seq *s)
{
	if (s->fault)
		return -EIO;
	if (s->draining)
		return -EBUSY;
	if (!s->gated || s->refs != 4)
		return -EHOSTDOWN;
	s->draining = true;
	return 0;
}

static int bkg_finish_idle(struct bkg_seq *s, int idle_rc)
{
	int rc;

	if (!s->draining)
		return -EINVAL;
	/* QCHANNEL has already been requested. A timeout is neither a
	 * completed shutdown nor permission to resume GPU transactions. */
	rc = idle_rc ?: bkg_stop(s);
	if (rc)
		s->fault = true;
	s->draining = false;
	return rc;
}

static int bkg_start(struct bkg_seq *s)
{
	int rc, cleanup;

	if (s->fault)
		return -EIO;
	if (s->gated || s->refs)
		return -EBUSY;
	while (s->refs < 4) {
		rc = s->get(s->refs);
		if (rc < 0)
			goto fail;
		s->refs++;
	}
	rc = s->rails();
	if (rc)
		goto fail;
	rc = s->gate(true);
	if (!rc) {
		s->gated = true;
		return 0;
	}
fail:
	cleanup = bkg_stop(s);
	return cleanup ?: rc;
}
