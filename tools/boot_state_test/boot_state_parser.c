#include <errno.h>
#include <limits.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "boot_state_parser.h"

#define BS_HEADER "# begonia-boot-state v1"

static void bs_error(char *errbuf, size_t errlen, unsigned int line,
		     const char *msg)
{
	if (errbuf && errlen)
		snprintf(errbuf, errlen, "line %u: %s", line, msg);
}

static int parse_u64(const char *s, uint64_t *out)
{
	char *end;
	unsigned long long v;

	if (!s || !*s || *s == '-' || *s == '+')
		return -1;
	errno = 0;
	v = strtoull(s, &end, 10);
	if (errno || end == s || *end)
		return -1;
	*out = (uint64_t)v;
	return 0;
}

static int parse_u32(const char *s, uint32_t *out)
{
	uint64_t v;

	if (parse_u64(s, &v) || v > UINT32_MAX)
		return -1;
	*out = (uint32_t)v;
	return 0;
}

static int parse_int(const char *s, int *out)
{
	char *end;
	long v;

	if (!s || !*s || *s == '+')
		return -1;
	errno = 0;
	v = strtol(s, &end, 10);
	if (errno || end == s || *end || v < INT_MIN || v > INT_MAX)
		return -1;
	*out = (int)v;
	return 0;
}

static int copy_text(char *dst, size_t dstsz, const char *src)
{
	size_t len = strlen(src);

	if (len >= dstsz)
		return -1;
	memcpy(dst, src, len + 1);
	return 0;
}

/* Read one space-delimited token and stop on the delimiter (not consumed). */
static int read_token(const char **pp, char *out, size_t outsz)
{
	const char *p = *pp;
	const char *start;
	size_t len;

	while (*p == ' ')
		p++;
	start = p;
	while (*p && *p != ' ')
		p++;
	len = (size_t)(p - start);
	if (!len || len >= outsz)
		return -1;
	memcpy(out, start, len);
	out[len] = '\0';
	*pp = p;
	return 0;
}

static int parse_meta_line(char *p, struct bs_meta *m, char *errbuf,
			   size_t errlen, unsigned int lineno)
{
	unsigned int seen = 0;

	/* p points just past "meta ". */
	for (;;) {
		char *tok;
		char *eq;

		while (*p == ' ')
			p++;
		if (!*p)
			break;
		tok = p;
		while (*p && *p != ' ')
			p++;
		if (*p)
			*p++ = '\0';
		eq = strchr(tok, '=');
		if (!eq || eq == tok || !eq[1]) {
			bs_error(errbuf, errlen, lineno, "malformed meta token");
			return -1;
		}
		*eq++ = '\0';
		if (!strcmp(tok, "event_seq")) {
			if (parse_u32(eq, &m->event_seq))
				goto bad_value;
			seen |= 1U << 0;
		} else if (!strcmp(tok, "msg_seq")) {
			if (parse_u32(eq, &m->msg_seq))
				goto bad_value;
			seen |= 1U << 1;
		} else if (!strcmp(tok, "stage_id")) {
			if (parse_u32(eq, &m->stage_id))
				goto bad_value;
			seen |= 1U << 2;
		} else if (!strcmp(tok, "stage")) {
			if (copy_text(m->stage, sizeof(m->stage), eq))
				return -1;
			seen |= 1U << 3;
		} else if (!strcmp(tok, "stage_ts_ms")) {
			if (parse_u64(eq, &m->stage_ts_ms))
				goto bad_value;
			seen |= 1U << 4;
		} else if (!strcmp(tok, "last_errno")) {
			if (parse_int(eq, &m->last_errno))
				goto bad_value;
			seen |= 1U << 5;
		} else if (!strcmp(tok, "wdt_pings")) {
			if (parse_u32(eq, &m->wdt_pings))
				goto bad_value;
			seen |= 1U << 6;
		} else {
			/* Unknown key added by a newer kernel: tolerate it. */
		}
		continue;
bad_value:
		bs_error(errbuf, errlen, lineno, "bad meta value");
		return -1;
	}
	if (seen != 0x7fU) {
		bs_error(errbuf, errlen, lineno, "missing meta key");
		return -1;
	}
	return 0;
}

static int parse_subsystem_line(const char *p, struct bs_record *r,
				char *errbuf, size_t errlen,
				unsigned int lineno)
{
	char num[32];
	uint64_t ts;
	uint32_t stage;

	if (read_token(&p, r->subsystem, sizeof(r->subsystem)) ||
	    read_token(&p, r->state, sizeof(r->state)))
		goto bad;
	if (read_token(&p, num, sizeof(num)) || parse_int(num, &r->err))
		goto bad;
	if (read_token(&p, num, sizeof(num)) || parse_u64(num, &ts))
		goto bad;
	if (read_token(&p, num, sizeof(num)) || parse_u32(num, &stage))
		goto bad;
	r->timestamp_ms = ts;
	r->stage_id = stage;
	if (*p != ' ')
		goto bad;
	p++;
	if (copy_text(r->detail, sizeof(r->detail), p))
		goto bad;
	return 0;
bad:
	bs_error(errbuf, errlen, lineno, "malformed subsystem record");
	return -1;
}

static int parse_message_line(const char *p, struct bs_message *m,
			      char *errbuf, size_t errlen,
			      unsigned int lineno)
{
	char num[32];

	if (read_token(&p, num, sizeof(num)) || parse_u32(num, &m->seq))
		goto bad;
	if (read_token(&p, num, sizeof(num)) ||
	    parse_u64(num, &m->timestamp_ms))
		goto bad;
	if (*p != ' ')
		goto bad;
	p++;
	if (copy_text(m->text, sizeof(m->text), p))
		goto bad;
	return 0;
bad:
	bs_error(errbuf, errlen, lineno, "malformed message record");
	return -1;
}

int bs_parse(const char *text, struct bs_snapshot *out, char *errbuf,
	     size_t errlen)
{
	const char *p = text;
	char line[1024];
	unsigned int lineno = 0;
	int saw_header = 0;
	int saw_meta = 0;
	int saw_message = 0;

	if (errbuf && errlen)
		errbuf[0] = '\0';
	if (!text || !out) {
		bs_error(errbuf, errlen, 0, "null argument");
		return -1;
	}
	memset(out, 0, sizeof(*out));
	strcpy(out->meta.stage, "none");
	while (*p) {
		const char *nl = strchr(p, '\n');
		size_t len = nl ? (size_t)(nl - p) : strlen(p);

		lineno++;
		if (len >= sizeof(line)) {
			bs_error(errbuf, errlen, lineno, "line too long");
			return -1;
		}
		memcpy(line, p, len);
		line[len] = '\0';
		p = nl ? nl + 1 : p + len;
		if (len && line[len - 1] == '\r')
			line[--len] = '\0';
		if (!saw_header) {
			if (strcmp(line, BS_HEADER)) {
				bs_error(errbuf, errlen, lineno, "bad header");
				return -1;
			}
			saw_header = 1;
		} else if (!saw_meta) {
			if (strncmp(line, "meta ", 5)) {
				bs_error(errbuf, errlen, lineno,
					 "expected meta line");
				return -1;
			}
			if (parse_meta_line(line + 5, &out->meta, errbuf,
					    errlen, lineno))
				return -1;
			saw_meta = 1;
		} else if (!strncmp(line, "subsystem ", 10)) {
			if (saw_message) {
				bs_error(errbuf, errlen, lineno,
					 "subsystem after message");
				return -1;
			}
			if (out->nr_subsys >= BS_PARSER_MAX_SUBSYS) {
				bs_error(errbuf, errlen, lineno,
					 "too many subsystem records");
				return -1;
			}
			if (parse_subsystem_line(line + 10,
						 &out->subsys[out->nr_subsys],
						 errbuf, errlen, lineno))
				return -1;
			out->nr_subsys++;
		} else if (!strncmp(line, "message ", 8)) {
			saw_message = 1;
			if (out->nr_msgs >= BS_PARSER_MAX_MSGS) {
				bs_error(errbuf, errlen, lineno,
					 "too many messages");
				return -1;
			}
			if (parse_message_line(line + 8,
					       &out->msgs[out->nr_msgs],
					       errbuf, errlen, lineno))
				return -1;
			out->nr_msgs++;
		} else {
			bs_error(errbuf, errlen, lineno, "unknown line");
			return -1;
		}
	}
	if (!saw_header || !saw_meta) {
		bs_error(errbuf, errlen, lineno, "incomplete state text");
		return -1;
	}
	out->meta.message_count = out->nr_msgs;
	return 0;
}

struct emit_ctx {
	char *buf;
	size_t size;
	size_t pos;
	int failed;
};

static void emit_add(struct emit_ctx *c, const char *fmt, ...)
{
	va_list args;
	int n;

	if (c->failed)
		return;
	if (c->pos >= c->size) {
		c->failed = 1;
		return;
	}
	va_start(args, fmt);
	n = vsnprintf(c->buf + c->pos, c->size - c->pos, fmt, args);
	va_end(args);
	if (n < 0 || (size_t)n >= c->size - c->pos) {
		c->failed = 1;
		return;
	}
	c->pos += (size_t)n;
}

int bs_emit(const struct bs_snapshot *snap, char *buf, size_t size)
{
	struct emit_ctx c;
	uint32_t i;

	if (!snap || !buf || !size)
		return -1;
	c.buf = buf;
	c.size = size;
	c.pos = 0;
	c.failed = 0;
	buf[0] = '\0';
	emit_add(&c, "%s\n", BS_HEADER);
	emit_add(&c,
		 "meta event_seq=%u msg_seq=%u stage_id=%u stage=%s stage_ts_ms=%llu last_errno=%d wdt_pings=%u\n",
		 snap->meta.event_seq, snap->meta.msg_seq,
		 snap->meta.stage_id, snap->meta.stage,
		 (unsigned long long)snap->meta.stage_ts_ms,
		 snap->meta.last_errno, snap->meta.wdt_pings);
	for (i = 0; i < snap->nr_subsys; i++) {
		const struct bs_record *r = &snap->subsys[i];

		emit_add(&c, "subsystem %s %s %d %llu %u %s\n",
			 r->subsystem, r->state, r->err,
			 (unsigned long long)r->timestamp_ms,
			 r->stage_id, r->detail);
	}
	for (i = 0; i < snap->nr_msgs; i++) {
		const struct bs_message *m = &snap->msgs[i];

		emit_add(&c, "message %u %llu %s\n", m->seq,
			 (unsigned long long)m->timestamp_ms, m->text);
	}
	if (c.failed)
		return -1;
	return (int)c.pos;
}
