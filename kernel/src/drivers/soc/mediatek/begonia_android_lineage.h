/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef BEGONIA_ANDROID_LINEAGE_H
#define BEGONIA_ANDROID_LINEAGE_H

/* Caller serializes access. Only PID 1's app_process images are candidates.
 * A rename is evidence of a requested name, never exec or service readiness.
 * Pending children are private, bounded and discarded after a server match.
 */
#define AL_ROOTS 4
#define AL_CHILDREN 16

struct al_id {
	int pid;
	u64 born;
};

struct al_root {
	struct al_id id;
	bool zygote;
	bool matched;
};

struct al_child {
	struct al_id id;
	struct al_id parent;
};

struct al_stat {
	u64 first_ns;
	u64 last_ns;
	u32 count;
	int last_pid;
};

struct al_summary {
	struct al_stat app, zygote, server;
	struct al_stat server_exit;
	int last_exit_code;
	u64 rename_to_exit_ns;
	u32 dropped;
};

struct al_table {
	struct al_root roots[AL_ROOTS];
	struct al_child children[AL_CHILDREN];
	struct al_id servers[AL_ROOTS];
	u64 renamed[AL_ROOTS];
	struct al_summary summary;
};

static inline bool al_same(struct al_id a, struct al_id b)
{
	return a.pid > 0 && a.pid == b.pid && a.born == b.born;
}

static inline bool al_image(const char *path)
{
	return path && (!strcmp(path, "/system/bin/app_process") ||
			!strcmp(path, "/system/bin/app_process32") ||
			!strcmp(path, "/system/bin/app_process64"));
}

static inline void al_hit(struct al_stat *s, int pid, u64 now)
{
	if (!s->count)
		s->first_ns = now;
	s->last_ns = now;
	s->last_pid = pid;
	s->count++;
}

static inline void al_clear_children(struct al_table *t, struct al_id parent)
{
	int i;

	for (i = 0; i < AL_CHILDREN; i++)
		if (al_same(t->children[i].parent, parent))
			t->children[i] = (struct al_child){};
}

/* Successful re-exec invalidates previous evidence even for an unrelated
 * image. Match PID alone here: a nonleader exec may change task identity.
 */
static inline void al_forget(struct al_table *t, int pid)
{
	int i;

	for (i = 0; i < AL_ROOTS; i++) {
		if (t->servers[i].pid == pid)
			t->servers[i] = (struct al_id){};
		if (t->roots[i].id.pid != pid)
			continue;
		al_clear_children(t, t->roots[i].id);
		t->roots[i] = (struct al_root){};
	}
	for (i = 0; i < AL_CHILDREN; i++)
		if (t->children[i].id.pid == pid)
			t->children[i] = (struct al_child){};
}

static inline bool al_exec(struct al_table *t, struct al_id id, int ppid,
			   const char *path, u64 now)
{
	int i;

	al_forget(t, id.pid);
	if (ppid != 1 || !al_image(path))
		return false;
	al_hit(&t->summary.app, id.pid, now);
	for (i = 0; i < AL_ROOTS; i++) {
		if (!t->roots[i].id.pid) {
			t->roots[i].id = id;
			return true;
		}
	}
	t->summary.dropped++;
	return true;
}

static inline struct al_root *al_lookup(struct al_table *t, struct al_id id)
{
	int i;

	for (i = 0; i < AL_ROOTS; i++)
		if (al_same(t->roots[i].id, id))
			return &t->roots[i];
	return NULL;
}

static inline void al_fork(struct al_table *t, struct al_id parent,
			   struct al_id child)
{
	struct al_root *r = al_lookup(t, parent);
	int i;

	if (!r || !r->zygote || r->matched)
		return;
	for (i = 0; i < AL_CHILDREN; i++) {
		if (!t->children[i].id.pid) {
			t->children[i].parent = parent;
			t->children[i].id = child;
			return;
		}
	}
	t->summary.dropped++;
}

static inline bool al_rename(struct al_table *t, struct al_id id, int ppid,
			     const char *name, u64 now)
{
	struct al_root *r;
	int i;

	if (!strcmp(name, "zygote") || !strcmp(name, "zygote64")) {
		r = al_lookup(t, id);
		if (!r || r->zygote || ppid != 1)
			return false;
		r->zygote = true;
		al_hit(&t->summary.zygote, id.pid, now);
		return true;
	}
	if (strcmp(name, "system_server"))
		return false;
	for (i = 0; i < AL_CHILDREN; i++) {
		if (!al_same(t->children[i].id, id))
			continue;
		r = al_lookup(t, t->children[i].parent);
		if (!r || r->id.pid != ppid || r->matched || !r->zygote)
			return false;
		r->matched = true;
		al_hit(&t->summary.server, id.pid, now);
		al_clear_children(t, r->id);
		/* The matching leader can outlive its original zygote. */
		for (i = 0; i < AL_ROOTS; i++) {
			if (t->servers[i].pid)
				continue;
			t->servers[i] = id;
			t->renamed[i] = now;
			return true;
		}
		t->summary.dropped++;
		return true;
	}
	return false;
}

/* Caller passes leaders only. This is not a last-thread notification. */
static inline bool al_server_exit(struct al_table *t, struct al_id id,
				  int code, u64 now)
{
	int i;

	for (i = 0; i < AL_ROOTS; i++) {
		if (!al_same(id, t->servers[i]))
			continue;
		al_hit(&t->summary.server_exit, id.pid, now);
		t->summary.last_exit_code = code;
		t->summary.rename_to_exit_ns = now - t->renamed[i];
		t->servers[i] = (struct al_id){};
		return true;
	}
	return false;
}
#endif
