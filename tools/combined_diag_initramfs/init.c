/*
 * begonia P3-D.6 USB diagnostic init (PID 1 inside an initramfs).
 *
 * Protocol v2: read-only diagnostics over CDC ACM (BEGONIA-DIAG/2).
 * Host input is restricted to a fixed command whitelist; nothing is executed,
 * no files are read on behalf of the host, no user data or keys are touched.
 *
 * Offline-built static ARM64 program.  It never mounts UFS, system, vendor,
 * metadata, or userdata, and never writes internal storage.  Its only block
 * device activity is whatever the kernel itself does while booting.
 *
 * Compile with -DUSBDIAG_SIM to exercise the same control flow as an
 * unprivileged qemu-aarch64-static process against a fake root directory
 * (USBDIAG_SIM_ROOT).  The production object does not contain that mode.
 */
#define _GNU_SOURCE
#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <signal.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <termios.h>
#include <time.h>
#include <unistd.h>
#include <sys/klog.h>
#include <sys/utsname.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <sys/types.h>
#include <sys/wait.h>
#ifdef DIAG_FAST_LAB
#include <sys/socket.h>
#include <sys/syscall.h>
#include <linux/reboot.h>
#endif

#ifndef PATH_MAX
#define PATH_MAX 4096
#endif

#define DIAG_VERSION "p3d6-usbdiag-2.0"
#define DIAG_PROTO 2

#define DIAG_VERSION_V3 "p3d7-usbdiag-3.0"

/* Wire protocol selected by usbdiag.proto=/diag.proto= (default v2 compatible). */
static int g_wire_proto = DIAG_PROTO;
static unsigned long long g_v3_seq;
static uint32_t g_v3_session;
#define DIAG_SERIAL "BEGONIA-P3D6-0001"
#define DIAG_VID "0x18d1"
#ifndef DIAG_USB_MODE
#define DIAG_USB_MODE 0
#endif
#if defined(DIAG_FAST_TIMEOUT_DIRECT) && (!defined(DIAG_FAST_TIMEOUT_RETRY) || \
    !defined(BEGONIA_ACM_CHALLENGE_FIRST) || DIAG_USB_MODE != 2 || defined(USBDIAG_SIM))
#error Direct timeout requires the retry-capable composite challenge-first FAST lab
#endif
#ifdef DIAG_FAST_TIMEOUT_RETRY
#if !defined(DIAG_FAST_LAB) || DIAG_USB_MODE == 0
#error DIAG_FAST_TIMEOUT_RETRY requires the FAST lab authenticated ADB channel
#endif
#endif
#if DIAG_USB_MODE == 0
#define DIAG_PID "0xd6d6"
#define USB_FUNCTIONS "acm.usb0"
#elif DIAG_USB_MODE == 1
#define DIAG_PID "0xd6d7"
#define USB_FUNCTIONS "ffs.adb"
#elif DIAG_USB_MODE == 2
#define DIAG_PID "0xd6d8"
#define USB_FUNCTIONS "ffs.adb+acm.usb0"
#else
#error invalid USB mode
#endif
/*
 * Combined diagnostic profile.  The wire identity above stays unchanged so
 * existing P3-D.6 collectors keep accepting the session; these two additive
 * markers identify the combined debug build (P3-D.8.2).
 */
#define DIAG_COMBINED "p3d9-combined"
#define DIAG_COMBINED_MARKER "BEGONIA-COMBINED-0001"
#define DEFAULT_TIMEOUT_S 1800u
#define DEFAULT_INTERVAL_S 5u
#define DEFAULT_FULLLOG_S 60u
#define DEFAULT_HOST_TIMEOUT_S 900u
#define BIND_RETRY_MS 30000u
#define MAX_EVENTS 64
#define LOG_RING_MAX 256u
#define LOG_TEXT_MAX 900u
#define CMD_LINE_MAX 160u
#define HOST_POLL_MS 250u
#define HEARTBEAT_MS 1000u
#define KLOG_FILTER_MAX_LINES 96
#define MAX_UDCS 8
#define UDC_NAME_MAX 128
#define KLOG_CAP (512u * 1024u)
#define REPORT_CAP (KLOG_CAP + 96u * 1024u)
#define EM_CAP (64u * 1024u)
#define NPATHBUF 32

/* Logical (unprefixed) fixed paths.  g_root is "" in the production build. */
static const char *g_root = "";
static const char G1[] = "/sys/kernel/config/usb_gadget/g1";
static const char CFG_MNT[] = "/sys/kernel/config";

static char g_pathbuf[NPATHBUF][PATH_MAX];
static unsigned g_pathslot;

static const char *PF(const char *fmt, ...)
{
    char rel[PATH_MAX];
    va_list ap;
    char *b = g_pathbuf[g_pathslot++ % NPATHBUF];

    va_start(ap, fmt);
    vsnprintf(rel, sizeof(rel), fmt, ap);
    va_end(ap);
    snprintf(b, PATH_MAX, "%s%s", g_root, rel);
    return b;
}

static const char *P(const char *abs)
{
    return PF("%s", abs);
}

static void copy_str(char *dst, size_t cap, const char *src)
{
    size_t n;

    if (cap == 0)
        return;
    n = strnlen(src, cap - 1);
    memcpy(dst, src, n);
    dst[n] = '\0';
}

static bool path_join(char *dst, size_t cap, const char *a, const char *b)
{
    size_t al = strlen(a), bl = strlen(b);

    if (al + bl + 2 > cap)
        return false;
    if (al) {
        memcpy(dst, a, al);
        dst[al] = '/';
        memcpy(dst + al + 1, b, bl + 1);
    } else {
        dst[0] = '/';
        memcpy(dst + 1, b, bl + 1);
    }
    return true;
}

/* ------------------------------------------------------------------ */
/* Persistent-in-RAM / serial output                                   */
/* ------------------------------------------------------------------ */

static int g_kmsg_fd = -1;
static int g_serial_fd = -1;
static int g_acm_fd = -1;
static int g_log_fd = -1;
static uint64_t g_start_ms;
#ifdef USBDIAG_SIM
static bool g_sim_exit;
#endif

static char g_klog_buf[KLOG_CAP];
static char g_report[REPORT_CAP];
static char g_em_buf[EM_CAP];
static volatile sig_atomic_t g_em_len;
static volatile sig_atomic_t g_term_sig;
static volatile sig_atomic_t g_usr1;

/* Bounded in-RAM protocol log ring (also replayed after reconnect). */
struct log_ring_entry {
    uint64_t seq;
    uint64_t uptime_ms;
    char text[LOG_TEXT_MAX];
};
static struct log_ring_entry g_ring[LOG_RING_MAX];
static unsigned g_ring_head;
static unsigned g_ring_count;
static uint64_t g_log_seq;
static uint64_t g_log_dropped;

/* Host session state (CDC ACM).  Read-only protocol v2. */
static unsigned g_host_timeout_s = DEFAULT_HOST_TIMEOUT_S;
static bool g_host_seen;
/* Optional B3 cold-open discipline. This is framing, NOT authentication. */
static bool g_wait_hello;
static bool g_host_timed_out;
static bool g_acm_blocked;
static uint64_t g_last_host_rx_ms;
static unsigned g_host_cmds;
static unsigned g_bad_cmds;
static unsigned g_acm_sessions;
static bool g_dash_hello_sent;
static bool g_dash_report_sent;
static unsigned g_acm_reopens;
static char g_cmd_buf[CMD_LINE_MAX];
static size_t g_cmd_len;
static bool g_cmd_overflow;
static char g_boot_stage[32] = "early";
static unsigned g_status_seq;
static uint64_t g_heartbeat_seq;
/* CDC ACM application-level byte counters (init -> host / host -> init). */
static unsigned long long g_tx_bytes;
static unsigned long long g_rx_bytes;
#ifdef USBDIAG_SIM
static int g_sim_host_fd = -1;
#endif

static ssize_t acm_write_all(const char *buf, size_t len, unsigned budget_ms);
static ssize_t acm_write_raw(const char *buf, size_t len, unsigned budget_ms);
static void acm_note_failure(int err);
static void acm_send_hello(const char *reason);
static void acm_replay_ring(const char *reason);
static void send_status_frame(const char *reason);
static void send_screen_frame(const char *reason);
static void emit_full_diagnostics(const char *reason, bool with_klog);
static void snapshot_ufs(char *state, size_t scap, char *drv, size_t dcap);
static void snapshot_watchdog(char *state, size_t scap, char *ident, size_t icap,
                              char *timeout, size_t tcap, char *timeleft,
                              size_t lcap, char *keepalive, size_t kcap);
static void snapshot_drm(char *state, size_t scap, char *drv, size_t dcap,
                         char *conn, size_t ccap);
static int snapshot_regulator_rails(char *vs1, size_t v1cap, char *vs2,
                                    size_t v2cap, char *vcore, size_t vccap);
static int snapshot_touch(char *state, size_t scap, char *drv, size_t dcap);
/* Watchdog revision observed through the driver's read-only module params. */
static char g_wdt_rev[32] = "unknown";
static char g_wdt_diag[16] = "absent";

static uint64_t mono_ms(void)
{
    struct timespec ts;

    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0)
        return 0;
    return (uint64_t)ts.tv_sec * 1000u + (uint64_t)ts.tv_nsec / 1000000u;
}

static uint64_t elapsed_ms(void)
{
    uint64_t now = mono_ms();

    return now >= g_start_ms ? now - g_start_ms : 0;
}

static const char *errno_name(int e)
{
    switch (e) {
    case 0: return "OK";
    case EPERM: return "EPERM";
    case ENOENT: return "ENOENT";
    case ESRCH: return "ESRCH";
    case EINTR: return "EINTR";
    case EIO: return "EIO";
    case ENXIO: return "ENXIO";
    case EACCES: return "EACCES";
    case EFAULT: return "EFAULT";
    case EBUSY: return "EBUSY";
    case EEXIST: return "EEXIST";
    case EXDEV: return "EXDEV";
    case ENODEV: return "ENODEV";
    case ENOTDIR: return "ENOTDIR";
    case EISDIR: return "EISDIR";
    case EINVAL: return "EINVAL";
    case ENFILE: return "ENFILE";
    case EMFILE: return "EMFILE";
    case ENOSPC: return "ENOSPC";
    case EROFS: return "EROFS";
    case EPIPE: return "EPIPE";
    case ENAMETOOLONG: return "ENAMETOOLONG";
    case ENOSYS: return "ENOSYS";
    case ENOTTY: return "ENOTTY";
    case EOPNOTSUPP: return "EOPNOTSUPP";
    case EAGAIN: return "EAGAIN";
    case ENOMEM: return "ENOMEM";
    case EOVERFLOW: return "EOVERFLOW";
    case ETIMEDOUT: return "ETIMEDOUT";
    default: return "ERRNO";
    }
}

static ssize_t write_fd_all(int fd, const void *data, size_t len)
{
    const char *p = data;
    size_t off = 0;

    while (off < len) {
        ssize_t n = write(fd, p + off, len - off);

        if (n > 0) {
            off += (size_t)n;
        } else if (n < 0 && errno == EINTR) {
            continue;
        } else {
            return off ? (ssize_t)off : -1;
        }
    }
    return (ssize_t)off;
}

/*
 * TTY fds are non-blocking so a missing UART cannot hang PID 1.  For large
 * reports, wait a bounded time for POLLOUT so a real 8250 UART or an attached
 * ACM host can actually drain the data instead of dropping it at EAGAIN.
 */
static void channel_write_tty(int *fdp, const char *buf, size_t len,
                              unsigned budget_ms)
{
    int fd = *fdp;
    size_t off = 0;
    uint64_t deadline;

    if (fd < 0 || len == 0)
        return;
    deadline = mono_ms() + budget_ms;
    while (off < len) {
        ssize_t n = write(fd, buf + off, len - off);

        if (n > 0) {
            off += (size_t)n;
            continue;
        }
        if (n < 0 && errno == EINTR)
            continue;
        if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) {
            uint64_t now = mono_ms();
            struct pollfd pfd;
            int rem, pr;

            if (now >= deadline)
                break;
            rem = (int)(deadline - now);
            if (rem > 1000)
                rem = 1000;
            pfd.fd = fd;
            pfd.events = POLLOUT;
            pfd.revents = 0;
            pr = poll(&pfd, 1, rem);
            if (pr > 0) {
                if (pfd.revents & (POLLERR | POLLHUP | POLLNVAL))
                    break;
                continue;
            }
            if (pr == 0)
                continue;
            if (errno == EINTR)
                continue;
            break;
        }
        break;
    }
}

static void raw_mirror_write(const char *buf, size_t len)
{
    if (g_serial_fd >= 0)
        channel_write_tty(&g_serial_fd, buf, len, 20000);
    if (g_log_fd >= 0)
        (void)write_fd_all(g_log_fd, buf, len);
}

/* A successful tty write only queues bytes. Bound B3 bursts across calls
 * (including LOG replay and DECODED) without banking idle time. */
#define B3_BURST_BYTES 2048u
#define B3_BURST_MS 15u
#define B3_STARTUP_BYTES (512u * 1024u)
#define B3_STARTUP_BURST 1024u
static uint64_t g_b3_window_ms;
static size_t g_b3_used;
static bool g_b3_resync;

/* Single-threaded PID1: snapshot the failing operation before close/logging.
 * errno in ACM_SERIAL_CLOSED is the result code; sys_errno is zero for
 * locally generated results. Progress is in wire bytes for this operation. */
static struct acm_io_status {
    const char *op, *cause;
    size_t done, want;
    unsigned shorts, revents;
    int sys_errno;
} g_io;

static int acm_error(const char *cause, int code, int sys_errno)
{
    g_io.cause = cause;
    g_io.sys_errno = sys_errno;
    return -code;
}

/* Protocol-only ACM writer. A short write is progress on this exact frame,
 * never permission to restart it. Use one deadline even on repeated EINTR. */
static ssize_t acm_write_raw(const char *buf, size_t len, unsigned budget_ms)
{
    int fd = g_acm_fd;
    size_t off = 0;
    uint64_t deadline;

    g_io = (struct acm_io_status){ .op = "write", .want = len };
    if (fd < 0)
        return acm_error("no_fd", ENODEV, 0);
    if (len == 0)
        return 0;
#ifdef USBDIAG_SIM
    {
        const char *offline = getenv("USBDIAG_SIM_ACM_OFFLINE");

        if (offline && *offline && access(offline, F_OK) == 0)
            return acm_error("sim_offline", EIO, 0);
    }
#endif
    deadline = mono_ms() + budget_ms;
    while (off < len) {
        size_t want = len - off;
        uint64_t stamp = mono_ms();
        ssize_t n;

        if (stamp >= deadline)
            return acm_error("deadline", ETIMEDOUT, 0);
        if (g_wire_proto == 3) {
            /* R2 lost data within the first 382 KiB. Pace the first
             * 512 KiB of actual writes, including the initial backlog. */
            size_t limit = g_tx_bytes < B3_STARTUP_BYTES ?
                           B3_STARTUP_BURST : B3_BURST_BYTES;
            if (stamp - g_b3_window_ms >= B3_BURST_MS) {
                g_b3_window_ms = stamp;
                g_b3_used = 0;
            }
            if (g_b3_used >= limit) {
                uint64_t wake = g_b3_window_ms + B3_BURST_MS;
                if (wake > deadline)
                    wake = deadline;
                if (poll(NULL, 0, (int)(wake - stamp)) < 0 && errno != EINTR)
                    return acm_error("pace_poll", errno, errno);
                continue;
            }
            if (want > limit - g_b3_used)
                want = limit - g_b3_used;
        }
        n = write(fd, buf + off, want);

        if (n > 0) {
            if ((size_t)n < want)
                g_io.shorts++;
            off += (size_t)n;
            g_io.done = off;
            if (g_wire_proto == 3)
                g_b3_used += (size_t)n;
            g_tx_bytes += (unsigned long long)n;
            continue;
        }
        if (n < 0 && errno == EINTR)
            continue;
        if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) {
            uint64_t now = mono_ms();
            struct pollfd pfd;
            int rem, pr;

            if (now >= deadline)
                return acm_error("deadline", ETIMEDOUT, 0);
            rem = (int)(deadline - now);
            if (rem > 500)
                rem = 500;
            pfd.fd = fd;
            pfd.events = POLLOUT;
            pfd.revents = 0;
            pr = poll(&pfd, 1, rem);
            if (pr > 0) {
                if (pfd.revents & (POLLERR | POLLHUP | POLLNVAL)) {
                    g_io.revents = (unsigned short)pfd.revents;
                    return acm_error("poll_event", EPIPE, 0);
                }
                continue;
            }
            if (pr == 0)
                continue;
            if (errno == EINTR)
                continue;
            return acm_error("poll", errno, errno);
        }
        return n < 0 ? acm_error("syscall", errno, errno) :
                       acm_error("zero_write", EIO, 0);
    }
    return (ssize_t)off;
}


static uint32_t b3_crc32(const unsigned char *p, size_t n)
{
    uint32_t crc = 0xffffffffu;
    size_t i;
    int k;

    for (i = 0; i < n; i++) {
        crc ^= p[i];
        for (k = 0; k < 8; k++)
            crc = (crc >> 1) ^ (0xedb88320u & (uint32_t)-(int32_t)(crc & 1u));
    }
    return crc ^ 0xffffffffu;
}

static size_t b3_b64_encode(const unsigned char *in, size_t n, char *out)
{
    static const char tab[] =
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    size_t i, o = 0;

    for (i = 0; i < n; i += 3) {
        unsigned v = (unsigned)in[i] << 16;
        size_t rem = n - i;

        if (rem > 1)
            v |= (unsigned)in[i + 1] << 8;
        if (rem > 2)
            v |= (unsigned)in[i + 2];
        out[o++] = tab[(v >> 18) & 63u];
        out[o++] = tab[(v >> 12) & 63u];
        out[o++] = rem > 1 ? tab[(v >> 6) & 63u] : '=';
        out[o++] = rem > 2 ? tab[v & 63u] : '=';
    }
    return o;
}

/*
 * Protocol v3 (BEGONIA-DIAG/3) writer.  Every legacy protocol line is carried
 * inside one B3 envelope with a boot-session id, monotonic sequence, monotonic
 * timestamp, payload length, zlib CRC32 and base64 payload.  v2 is untouched.
 */
static ssize_t acm_write_all(const char *buf, size_t len, unsigned budget_ms)
{
    size_t off = 0;
    ssize_t total = 0;

    if (g_wire_proto != 3)
        return acm_write_raw(buf, len, budget_ms);
    g_io = (struct acm_io_status){ .op = "encode", .cause = "no_fd" };
    if (g_acm_fd < 0)
        return -ENODEV;
    if (len == 0)
        return 0;
    if (!g_v3_session) {
        uint64_t t = mono_ms() ^ ((uint64_t)getpid() << 16) ^
                     (uint64_t)(uintptr_t)&g_v3_session;
        g_v3_session = (uint32_t)(t ^ (t >> 32));
        if (!g_v3_session)
            g_v3_session = 0x42334433u;
    }
    while (off < len) {
        const char *nl = memchr(buf + off, '\n', len - off);
        size_t l = nl ? (size_t)(nl - (buf + off)) + 1u : len - off;
        const char *sp = memchr(buf + off, ' ', l);
        size_t tl = sp ? (size_t)(sp - (buf + off)) : l;
        char typ[32], b64[8192 + 1], frame[9000];
        size_t b64n, i;
        uint32_t crc;
        unsigned long long seq;
        int fn;
        ssize_t wr;

        g_io = (struct acm_io_status){ .op = "encode", .cause = "invalid_frame" };
        if (!sp && l && buf[off + l - 1] == '\n')
            tl = l - 1u;
        if (tl == 0 || tl >= sizeof(typ))
            return -EINVAL;
        for (i = 0; i < tl; i++) {
            char c = buf[off + i];
            if (!(isupper((unsigned char)c) || isdigit((unsigned char)c) ||
                  c == '_' || c == '-'))
                return -EINVAL;
            typ[i] = c;
        }
        typ[tl] = '\0';
        if (tl == 12 && memcmp(buf + off, "BEGONIA-DIAG ", 13) == 0) {
            memcpy(typ, "HELLO", 6);
            tl = 5;
        }
        if (l > (sizeof(b64) / 4u) * 3u)
            return -E2BIG;
        b64n = b3_b64_encode((const unsigned char *)(buf + off), l, b64);
        b64[b64n] = '\0';
        crc = b3_crc32((const unsigned char *)(buf + off), l);
        seq = ++g_v3_seq;
        fn = snprintf(frame, sizeof(frame),
                      "B3|3|%08x|%llu|%llu|%s|%lu|%08x|%s\n",
                      g_v3_session, seq, (unsigned long long)mono_ms(), typ,
                      (unsigned long)l, crc, b64);
        if (fn <= 0 || (size_t)fn >= sizeof(frame))
            return -E2BIG;
        /* Never append a new HELLO or END to a known incomplete B3 line.
         * A delimiter is not an acknowledgement: retain the sequence gap. */
        if (g_b3_resync) {
            wr = acm_write_raw("\n", 1, 100);
            if (wr < 0) {
                g_io.op = "delimiter";
                return wr;
            }
            g_b3_resync = false;
        }
        wr = acm_write_raw(frame, (size_t)fn, budget_ms);
        if (wr < 0) {
            g_b3_resync = g_io.done != 0;
            return wr;
        }
        total += (ssize_t)l;
        off += l;
    }
    return total;
}

static void ring_append(uint64_t seq, uint64_t uptime_ms, const char *text)
{
    struct log_ring_entry *e = &g_ring[g_ring_head];

    e->seq = seq;
    e->uptime_ms = uptime_ms;
    copy_str(e->text, sizeof(e->text), text);
    g_ring_head = (g_ring_head + 1u) % LOG_RING_MAX;
    if (g_ring_count < LOG_RING_MAX)
        g_ring_count++;
    else
        g_log_dropped++;
}

/*
 * Protocol v2 device -> host frames.  HELLO is always the first frame of a
 * session, followed by the retained LOG ring (ring=1) and then live LOG
 * frames (ring=0).  The ring holds the newest LOG_RING_MAX lines.
 */
static void acm_send_hello(const char *reason)
{
    char frame[768];
    uint64_t oldest = g_log_seq >= g_ring_count ? g_log_seq - g_ring_count + 1u : 1u;
    int n;

    if (g_acm_fd < 0)
        return;
    n = snprintf(frame, sizeof(frame),
                 "BEGONIA-DIAG HELLO proto=%d version=%s serial=%s vid=%s pid=%s "
                 "profile=%s combined=%s "
                 "transport=cdc-acm readonly=1 reason=%s session=%u "
                 "log_seq=%llu log_oldest=%llu log_dropped=%llu log_ring_max=%u\n",
                 g_wire_proto, g_wire_proto == 3 ? DIAG_VERSION_V3 : DIAG_VERSION, DIAG_SERIAL, DIAG_VID, DIAG_PID,
                 DIAG_COMBINED, DIAG_COMBINED_MARKER,
                 reason, g_acm_sessions, (unsigned long long)g_log_seq,
                 (unsigned long long)oldest,
                 (unsigned long long)g_log_dropped, (unsigned)LOG_RING_MAX);
    if (n > 0) {
        ssize_t wr = acm_write_all(frame, (size_t)n, 1500);

        if (wr < 0)
            acm_note_failure((int)-wr);
        else
            g_dash_hello_sent = true;
    }
}

static void acm_replay_ring(const char *reason)
{
    unsigned i, start;
    char frame[LOG_TEXT_MAX + 160u];

    if (g_acm_fd < 0)
        return;
    start = (g_ring_head + LOG_RING_MAX - g_ring_count) % LOG_RING_MAX;
    for (i = 0; i < g_ring_count; i++) {
        const struct log_ring_entry *e =
            &g_ring[(start + i) % LOG_RING_MAX];
        int n = snprintf(frame, sizeof(frame),
                         "LOG seq=%llu uptime_ms=%llu ring=1 text=%s\n",
                         (unsigned long long)e->seq,
                         (unsigned long long)e->uptime_ms, e->text);
        ssize_t wr;

        if (n <= 0)
            continue;
        wr = acm_write_all(frame, (size_t)n, 2000);
        if (wr < 0) {
            acm_note_failure((int)-wr);
            return;
        }
    }
    if (reason) {
        char note[96];
        int n = snprintf(note, sizeof(note),
                         "LOG_REPLAY_DONE reason=%s count=%u dropped=%llu\n",
                         reason, g_ring_count,
                         (unsigned long long)g_log_dropped);

        if (n > 0) {
            ssize_t wr = acm_write_all(note, (size_t)n, 1000);

            if (wr < 0)
                acm_note_failure((int)-wr);
        }
    }
}

static void log_line(const char *fmt, ...)
{
    /*
     * Linux 5.15 devkmsg_write() rejects writes longer than LOG_LINE_MAX
     * (1024 - PREFIX_MAX, i.e. 976 or 992 bytes).  Keep the complete
     * "<6>prefix + text + newline" comfortably below both values.
     */
    char body[900];
    char line[960];
    va_list ap;
    int n;

    va_start(ap, fmt);
    vsnprintf(body, sizeof(body), fmt, ap);
    va_end(ap);
    n = snprintf(line, sizeof(line), "USBDIAG: +%llums %s\n",
                 (unsigned long long)elapsed_ms(), body);
    if (n < 0)
        return;
    if ((size_t)n >= sizeof(line))
        n = (int)sizeof(line) - 1;

    if (g_kmsg_fd >= 0) {
        char kbuf[1000];
        int kn = snprintf(kbuf, sizeof(kbuf), "<6>%s", line);

        if (kn > 0) {
            if ((size_t)kn >= sizeof(kbuf))
                kn = (int)sizeof(kbuf) - 1;
            if (write(g_kmsg_fd, kbuf, (size_t)kn) != kn) {
                /* Fall back to the console fd handed to PID 1 by the kernel. */
                (void)write_fd_all(1, line, (size_t)n);
            }
        }
    } else {
        (void)write_fd_all(1, line, (size_t)n);
    }
    if (g_serial_fd >= 0)
        (void)write_fd_all(g_serial_fd, line, (size_t)n);
    if (g_log_fd >= 0)
        (void)write_fd_all(g_log_fd, line, (size_t)n);

    {
        uint64_t seq = ++g_log_seq;
        uint64_t up = elapsed_ms();

        ring_append(seq, up, body);
        if (g_acm_fd >= 0 && !g_wait_hello) {
            char frame[LOG_TEXT_MAX + 160u];
            int fn = snprintf(frame, sizeof(frame),
                              "LOG seq=%llu uptime_ms=%llu ring=0 text=%s\n",
                              (unsigned long long)seq,
                              (unsigned long long)up, body);

            if (fn > 0) {
                ssize_t wr = acm_write_all(frame, (size_t)fn, 800);

                if (wr < 0)
                    acm_note_failure((int)-wr);
            }
        }
    }
}

static void acm_note_failure(int err)
{
    int fd = g_acm_fd;

    if (fd < 0)
        return;
    g_acm_fd = -1;
    g_wait_hello = false;
    close(fd);
    g_acm_reopens++;
    g_cmd_len = 0;
    g_cmd_overflow = false;
    log_line("ACM_SERIAL_CLOSED errno=%d(%s) action=reopen session=%u "
             "op=%s cause=%s sys_errno=%d done=%zu want=%zu shorts=%u revents=0x%x",
             err, errno_name(err), g_acm_sessions, g_io.op, g_io.cause,
             g_io.sys_errno, g_io.done, g_io.want, g_io.shorts, g_io.revents);
}

/* ------------------------------------------------------------------ */
/* Error / warning records                                             */
/* ------------------------------------------------------------------ */

struct diag_event {
    unsigned seq;
    char level;
    char code[40];
    char stage[32];
    int err;
    char detail[300];
};

static struct diag_event g_events[MAX_EVENTS];
static unsigned g_event_count;
static unsigned g_event_total;
static unsigned g_event_dropped;

static void record_event(char level, const char *code, const char *stage,
                         int err, const char *fmt, ...)
{
    char detail[300];
    va_list ap;
    unsigned seq;

    va_start(ap, fmt);
    vsnprintf(detail, sizeof(detail), fmt, ap);
    va_end(ap);
    g_event_total++;
    seq = g_event_total;
    if (g_event_count < MAX_EVENTS) {
        struct diag_event *ev = &g_events[g_event_count++];

        memset(ev, 0, sizeof(*ev));
        ev->seq = seq;
        ev->level = level;
        snprintf(ev->code, sizeof(ev->code), "%s", code);
        snprintf(ev->stage, sizeof(ev->stage), "%s", stage);
        ev->err = err;
        snprintf(ev->detail, sizeof(ev->detail), "%s", detail);
    } else {
        g_event_dropped++;
    }
    log_line("%s_EVENT seq=%u code=%s stage=%s errno=%d(%s) detail=%s",
             level == 'E' ? "ERROR" : "WARN", seq, code, stage, err,
             errno_name(err), detail);
}

static void count_events(unsigned *errors, unsigned *warnings)
{
    unsigned i, e = 0, w = 0;

    for (i = 0; i < g_event_count; i++) {
        if (g_events[i].level == 'E')
            e++;
        else
            w++;
    }
    if (errors)
        *errors = e;
    if (warnings)
        *warnings = w;
}

/* Async-signal-safe subset used only by the fatal-signal handler. */
static void signal_write(int fd, const char *buf, size_t len)
{
    if (fd < 0)
        return;
    while (len > 0) {
        ssize_t n = write(fd, buf, len);

        if (n > 0) {
            buf += n;
            len -= (size_t)n;
        } else if (n < 0 && errno == EINTR) {
            continue;
        } else {
            break;
        }
    }
}

static void fatal_handler(int sig)
{
    static const char kline[] =
        "<0>USBDIAG: FATAL userspace signal; emergency snapshot follows on "
        "ttyS0/ttyGS0/log\n";
    char tag[] = "\nUSBDIAG_FATAL signal=00 emergency_status_begin\n";

    if (sig >= 0 && sig < 100) {
        tag[22] = (char)('0' + (sig / 10) % 10);
        tag[23] = (char)('0' + sig % 10);
    }
    signal_write(g_kmsg_fd, kline, sizeof(kline) - 1);
    if (g_em_len > 0) {
        size_t len = (size_t)g_em_len;

        signal_write(g_serial_fd, tag, sizeof(tag) - 1);
        signal_write(g_serial_fd, g_em_buf, len);
        signal_write(g_acm_fd, tag, sizeof(tag) - 1);
        signal_write(g_acm_fd, g_em_buf, len);
        signal_write(g_log_fd, tag, sizeof(tag) - 1);
        signal_write(g_log_fd, g_em_buf, len);
    }
    _exit(128 + sig);
}

static void term_handler(int sig)
{
    if (sig == SIGUSR1)
        g_usr1 = sig;
    else
        g_term_sig = sig;
}

static void install_signal_handlers(void)
{
    static const int fatal[] = {
        SIGSEGV, SIGBUS, SIGILL, SIGFPE, SIGABRT, SIGSYS, SIGTRAP
    };
    struct sigaction sa;
    size_t i;

    memset(&sa, 0, sizeof(sa));
    sigemptyset(&sa.sa_mask);
    sa.sa_handler = term_handler;
    (void)sigaction(SIGTERM, &sa, NULL);
    (void)sigaction(SIGINT, &sa, NULL);
    (void)sigaction(SIGHUP, &sa, NULL);
    (void)sigaction(SIGQUIT, &sa, NULL);
    (void)sigaction(SIGUSR1, &sa, NULL);

    sa.sa_handler = fatal_handler;
    sa.sa_flags = SA_RESETHAND | SA_NODEFER;
    for (i = 0; i < sizeof(fatal) / sizeof(fatal[0]); i++)
        (void)sigaction(fatal[i], &sa, NULL);
    sa.sa_handler = SIG_IGN;
    sa.sa_flags = 0;
    (void)sigaction(SIGPIPE, &sa, NULL);
}

/* ------------------------------------------------------------------ */
/* Small filesystem helpers                                            */
/* ------------------------------------------------------------------ */

static int read_text(const char *path, char *out, size_t cap)
{
    int fd, e;
    size_t off = 0;

    if (cap == 0)
        return -EINVAL;
    fd = open(path, O_RDONLY | O_CLOEXEC | O_NONBLOCK);
    if (fd < 0)
        return -errno;
    while (off + 1 < cap) {
        ssize_t n = read(fd, out + off, cap - 1 - off);

        if (n > 0) {
            off += (size_t)n;
        } else if (n == 0) {
            break;
        } else if (errno == EINTR) {
            continue;
        } else if (errno == EAGAIN) {
            break;
        } else {
            e = errno;
            close(fd);
            return -e;
        }
    }
    close(fd);
    out[off] = '\0';
    while (off > 0 && (out[off - 1] == '\n' || out[off - 1] == '\r'))
        out[--off] = '\0';
    return (int)off;
}

static int read_link_text(const char *path, char *out, size_t cap)
{
    ssize_t n;

    if (cap == 0)
        return -EINVAL;
    n = readlink(path, out, cap - 1);
    if (n < 0)
        return -errno;
    out[n] = '\0';
    return (int)n;
}

static int mkdir_p(const char *path)
{
    char tmp[PATH_MAX];
    char *p;
    struct stat st;

    if (strlen(path) >= sizeof(tmp))
        return -ENAMETOOLONG;
    strcpy(tmp, path);
    for (p = tmp + 1; *p; p++) {
        if (*p == '/') {
            *p = '\0';
            if (mkdir(tmp, 0755) < 0 && errno != EEXIST)
                return -errno;
            *p = '/';
        }
    }
    if (mkdir(tmp, 0755) < 0 && errno != EEXIST)
        return -errno;
    if (stat(tmp, &st) < 0)
        return -errno;
    if (!S_ISDIR(st.st_mode))
        return -ENOTDIR;
    return 0;
}

static int write_attr_code(const char *path, const char *value,
                           const char *stage, const char *code)
{
    int flags = O_WRONLY | O_CLOEXEC;
    int fd, e = 0;
    size_t len = strlen(value);
    ssize_t n;

#ifdef USBDIAG_SIM
    /* A fake root on ext4 has no kernel configfs attributes: create them. */
    flags |= O_CREAT | O_TRUNC;
#endif
    fd = open(path, flags, 0644);
    if (fd < 0) {
        e = errno;
        record_event('E', code, stage, e, "open path=%s failed", path);
        return -e;
    }
    n = write(fd, value, len);
    if (n < 0) {
        e = errno;
    } else if ((size_t)n != len) {
        e = EIO;
    }
    close(fd);
    if (e != 0) {
        record_event('E', code, stage, e,
                     "write path=%s value=%s failed", path, value);
        return -e;
    }
    log_line("CFG_WRITE ok path=%s value=%s", path, value);
    return 0;
}

static bool make_dir(const char *path, const char *stage, const char *code)
{
    struct stat st;

    if (mkdir(path, 0755) == 0) {
        log_line("MKDIR ok path=%s", path);
        return true;
    }
    if (errno == EEXIST && stat(path, &st) == 0 && S_ISDIR(st.st_mode)) {
        log_line("MKDIR exists path=%s", path);
        return true;
    }
    {
        int e = errno == EEXIST ? ENOTDIR : errno;

        record_event('E', code, stage, e, "mkdir path=%s failed", path);
    }
    return false;
}

/* ------------------------------------------------------------------ */
/* Device nodes (these kernels have CONFIG_DEVTMPFS unset)             */
/* ------------------------------------------------------------------ */

static unsigned g_nodes_created;
static unsigned g_nodes_failed;
static bool g_nodes_fail_recorded;

struct static_node {
    const char *name;
    mode_t mode;
    unsigned major;
    unsigned minor;
};

static const struct static_node g_static_nodes[] = {
    { "console", 0600, 5, 1 },
    { "null", 0666, 1, 3 },
    { "zero", 0666, 1, 5 },
    { "full", 0666, 1, 7 },
    { "random", 0666, 1, 8 },
    { "urandom", 0666, 1, 9 },
    { "kmsg", 0600, 1, 11 },
    { "ttyS0", 0600, 4, 64 },
    { "ttyS1", 0600, 4, 65 },
};

static void ensure_dev_nodes(void)
{
    size_t i;
    unsigned created = 0, failed = 0;
    int first_err = 0;

    for (i = 0; i < sizeof(g_static_nodes) / sizeof(g_static_nodes[0]); i++) {
        const struct static_node *n = &g_static_nodes[i];
        const char *path = PF("/dev/%s", n->name);
        struct stat st;

        if (lstat(path, &st) == 0)
            continue;
        if (mknod(path, S_IFCHR | n->mode,
                  makedev(n->major, n->minor)) == 0) {
            created++;
            continue;
        }
        if (errno == EEXIST)
            continue;
        if (first_err == 0)
            first_err = errno;
        failed++;
    }
    g_nodes_created += created;
    g_nodes_failed += failed;
    if (failed && !g_nodes_fail_recorded) {
        g_nodes_fail_recorded = true;
        record_event('W', "DEV_NODE_CREATE_FAILED", "DEV_NODES", first_err,
                     "failed_count=%u see cpio static nodes", failed);
    }
}

static void open_logging(void)
{
    int kerr = 0, serr = 0, lerr = 0;
    int fd;

    fd = open(P("/dev/kmsg"), O_WRONLY | O_CLOEXEC);
    if (fd >= 0)
        g_kmsg_fd = fd;
    else
        kerr = errno;

    fd = open(P("/dev/ttyS0"), O_WRONLY | O_NONBLOCK | O_NOCTTY | O_CLOEXEC);
    if (fd >= 0)
        g_serial_fd = fd;
    else
        serr = errno;

    if (mkdir_p(P("/run/usbdiag")) == 0) {
        fd = open(P("/run/usbdiag/usbdiag.log"),
                  O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0600);
        if (fd >= 0)
            g_log_fd = fd;
        else
            lerr = errno;
    } else {
        lerr = errno;
    }
    log_line("LOGGING_INIT version=%s pid=%d kmsg=%s ttyS0=%s ramlog=%s",
             DIAG_VERSION, (int)getpid(), g_kmsg_fd >= 0 ? "ok" : "unavailable",
             g_serial_fd >= 0 ? "ok" : "unavailable",
             g_log_fd >= 0 ? "ok" : "unavailable");
    if (kerr)
        record_event('W', "KMSG_UNAVAILABLE", "LOGGING", kerr,
                     "/dev/kmsg open failed; falling back to inherited console");
    if (serr)
        record_event('W', "SERIAL_UNAVAILABLE", "LOGGING", serr,
                     "/dev/ttyS0 open failed; kernel console and ACM remain");
    if (lerr)
        record_event('W', "RAMLOG_UNAVAILABLE", "LOGGING", lerr,
                     "/run/usbdiag/usbdiag.log open failed");
}

/* ------------------------------------------------------------------ */
/* Configuration from the kernel command line                          */
/* ------------------------------------------------------------------ */

enum power_action { ACT_POWEROFF, ACT_REBOOT, ACT_STAY, ACT_FAST };

static unsigned g_timeout_s = DEFAULT_TIMEOUT_S;
static unsigned g_interval_s = DEFAULT_INTERVAL_S;
static unsigned g_fulllog_s = DEFAULT_FULLLOG_S;
static enum power_action g_action = ACT_POWEROFF;
static char g_requested_udc[UDC_NAME_MAX];
static bool g_timed_out;

static const char *action_name(enum power_action a)
{
    switch (a) {
    case ACT_REBOOT: return "reboot";
#ifdef DIAG_FAST_LAB
    case ACT_FAST: return "bootloader";
#endif
    case ACT_STAY: return "stay";
    default: return "poweroff";
    }
}

static bool parse_u32(const char *s, unsigned max, unsigned *out)
{
    char *end;
    unsigned long v;

    if (!s || !*s || *s == '+' || *s == '-')
        return false;
    errno = 0;
    v = strtoul(s, &end, 10);
    if (errno || end == s || *end != '\0' || v > max)
        return false;
    *out = (unsigned)v;
    return true;
}

static void load_cmdline(void)
{
    char buf[2048];
    char *save = NULL, *tok;
    int n = read_text(P("/proc/cmdline"), buf, sizeof(buf));

    if (n < 0) {
        record_event('W', "CMDLINE_UNREADABLE", "CMDLINE", -n,
                     "/proc/cmdline could not be read; using defaults");
        return;
    }
    log_line("CMDLINE %s", buf);
    for (tok = strtok_r(buf, " \t\r\n", &save); tok;
         tok = strtok_r(NULL, " \t\r\n", &save)) {
        char *opt, *eq, *val = NULL;
        unsigned v;

        if (strncmp(tok, "usbdiag.", 8) == 0)
            opt = tok + 8;
        else if (strncmp(tok, "diag.", 5) == 0)
            opt = tok + 5;
        else
            continue;
        eq = strchr(opt, '=');
        if (eq) {
            *eq = '\0';
            val = eq + 1;
        }
        if (strcmp(opt, "timeout") == 0) {
            if (val && parse_u32(val, 86400, &v))
                g_timeout_s = v;
            else
                record_event('W', "CMDLINE_BAD_VALUE", "CMDLINE", EINVAL,
                             "option=%s value=%s; default_timeout_s=%u",
                             opt, val ? val : "<missing>", DEFAULT_TIMEOUT_S);
        } else if (strcmp(opt, "interval") == 0) {
            if (val && parse_u32(val, 3600, &v) && v >= 1)
                g_interval_s = v;
            else
                record_event('W', "CMDLINE_BAD_VALUE", "CMDLINE", EINVAL,
                             "option=%s value=%s; default_interval_s=%u",
                             opt, val ? val : "<missing>", DEFAULT_INTERVAL_S);
        } else if (strcmp(opt, "fulllog") == 0) {
            if (val && parse_u32(val, 3600, &v))
                g_fulllog_s = v;
            else
                record_event('W', "CMDLINE_BAD_VALUE", "CMDLINE", EINVAL,
                             "option=%s value=%s; default_fulllog_s=%u",
                             opt, val ? val : "<missing>", DEFAULT_FULLLOG_S);
        } else if (strcmp(opt, "host_timeout") == 0) {
            if (val && parse_u32(val, 86400, &v))
                g_host_timeout_s = v;
            else
                record_event('W', "CMDLINE_BAD_VALUE", "CMDLINE", EINVAL,
                             "option=%s value=%s; default_host_timeout_s=%u",
                             opt, val ? val : "<missing>",
                             DEFAULT_HOST_TIMEOUT_S);
        } else if (strcmp(opt, "action") == 0) {
#ifdef DIAG_FAST_LAB
            if (val && !strcmp(val, "bootloader"))
                g_action = ACT_FAST;
            else
#endif
            if (val && strcmp(val, "poweroff") == 0)
                g_action = ACT_POWEROFF;
            else if (val && strcmp(val, "reboot") == 0)
                g_action = ACT_REBOOT;
            else if (val && strcmp(val, "stay") == 0)
                g_action = ACT_STAY;
            else
                record_event('W', "CMDLINE_BAD_VALUE", "CMDLINE", EINVAL,
                             "option=%s value=%s; allowed=poweroff|reboot|stay",
                             opt, val ? val : "<missing>");
        } else if (strcmp(opt, "proto") == 0) {
            if (val && (strcmp(val, "2") == 0 || strcmp(val, "3") == 0))
                g_wire_proto = val[0] - '0';
            else
                record_event('W', "CMDLINE_BAD_VALUE", "CMDLINE", EINVAL,
                             "option=%s value=%s; allowed=2|3 default_proto=%d",
                             opt, val ? val : "<missing>", DIAG_PROTO);
        } else if (strcmp(opt, "exit") == 0) {
            if (val && strcmp(val, "bootloader") == 0)
                record_event('W', "DIAG_EXIT_BOOTLOADER_DISABLED", "CMDLINE",
                             EOPNOTSUPP,
                             "diag.exit=bootloader recognised but disabled: no verified normal reboot-to-bootloader path");
            else if (!(val && strcmp(val, "poweroff") == 0))
                record_event('W', "CMDLINE_BAD_VALUE", "CMDLINE", EINVAL,
                             "option=%s value=%s; allowed=bootloader|poweroff",
                             opt, val ? val : "<missing>");
            else
                g_action = ACT_POWEROFF;
        } else if (strcmp(opt, "udc") == 0) {
            if (val && *val && strlen(val) < sizeof(g_requested_udc))
                snprintf(g_requested_udc, sizeof(g_requested_udc), "%s", val);
            else
                record_event('W', "CMDLINE_BAD_VALUE", "CMDLINE", EINVAL,
                             "option=%s has missing or oversized value", opt);
        } else {
            record_event('W', "CMDLINE_UNKNOWN_OPTION", "CMDLINE", EINVAL,
                         "unknown option=usbdiag.%s ignored", opt);
        }
    }
    log_line("CONFIG timeout_s=%u (0=disabled) interval_s=%u fulllog_s=%u "
             "(0=disabled) host_timeout_s=%u (0=disabled) action=%s "
             "requested_udc=%s proto=%d",
             g_timeout_s, g_interval_s, g_fulllog_s, g_host_timeout_s,
             action_name(g_action),
             g_requested_udc[0] ? g_requested_udc : "<auto>", g_wire_proto);
}

/* ------------------------------------------------------------------ */
/* Mounts                                                              */
/* ------------------------------------------------------------------ */

static bool g_mounted_proc;
static bool g_mounted_sysfs;
static bool g_mounted_devtmpfs;
static bool g_configfs_ready;

static int try_mount(const char *source, const char *target,
                     const char *fstype, unsigned long flags, const char *data)
{
#ifdef USBDIAG_SIM
    struct stat st;

    (void)source;
    (void)flags;
    (void)data;
    if (stat(target, &st) < 0)
        return -1;
    if (!S_ISDIR(st.st_mode)) {
        errno = ENOTDIR;
        return -1;
    }
    /* libcomposite registers this configfs subsystem when it is built in. */
    if (strcmp(fstype, "configfs") == 0) {
        char sub[PATH_MAX];

        if (!path_join(sub, sizeof(sub), target, "usb_gadget")) {
            errno = ENAMETOOLONG;
            return -1;
        }
        if (mkdir(sub, 0755) < 0 && errno != EEXIST)
            return -1;
    }
    return 0;
#else
    return mount(source, target, fstype, flags, data);
#endif
}

static void mount_filesystems(void)
{
    int rc, e;

    log_line("STAGE mount proc target=/proc");
    rc = try_mount("proc", P("/proc"), "proc",
                   MS_NOSUID | MS_NODEV | MS_NOEXEC, NULL);
    if (rc == 0) {
        g_mounted_proc = true;
        log_line("MOUNT_OK fstype=proc target=/proc");
    } else {
        e = errno;
        record_event('E', "MOUNT_PROC_FAILED", "MOUNT_PROC", e,
                     "mount -t proc proc /proc failed");
    }

    log_line("STAGE mount sysfs target=/sys");
    rc = try_mount("sysfs", P("/sys"), "sysfs",
                   MS_NOSUID | MS_NODEV | MS_NOEXEC, NULL);
    if (rc == 0) {
        g_mounted_sysfs = true;
        log_line("MOUNT_OK fstype=sysfs target=/sys");
    } else {
        e = errno;
        record_event('E', "MOUNT_SYSFS_FAILED", "MOUNT_SYSFS", e,
                     "mount -t sysfs sysfs /sys failed");
    }

    log_line("STAGE mount devtmpfs target=/dev");
    rc = try_mount("devtmpfs", P("/dev"), "devtmpfs", MS_NOSUID, "mode=0755");
    if (rc == 0) {
        g_mounted_devtmpfs = true;
        log_line("MOUNT_OK fstype=devtmpfs target=/dev");
        ensure_dev_nodes();
        log_line("DEV_NODES source=devtmpfs created=%u failed=%u",
                 g_nodes_created, g_nodes_failed);
    } else {
        e = errno;
        record_event('W', "DEVTMPFS_UNAVAILABLE", "MOUNT_DEVTMPFS", e,
                     "mount devtmpfs failed (CONFIG_DEVTMPFS=n); using "
                     "rootfs/cpio static nodes");
        ensure_dev_nodes();
        log_line("DEV_NODES source=static_rootfs created=%u failed=%u "
                 "fallback=active", g_nodes_created, g_nodes_failed);
    }

    log_line("STAGE mount configfs target=/sys/kernel/config");
    {
        struct stat st;

        if (stat(P(CFG_MNT), &st) < 0 || !S_ISDIR(st.st_mode)) {
            int se = errno ? errno : ENOTDIR;
            int mr = mkdir_p(P(CFG_MNT));

            if (mr < 0) {
                record_event('E', "CONFIGFS_MOUNTPOINT_MISSING",
                             "MOUNT_CONFIGFS", -mr,
                             "stat=%d mountpoint %s absent and mkdir failed",
                             se, CFG_MNT);
            }
        }
    }
    rc = try_mount("none", P(CFG_MNT), "configfs",
                   MS_NOSUID | MS_NODEV | MS_NOEXEC, NULL);
    if (rc == 0) {
        g_configfs_ready = true;
        log_line("MOUNT_OK fstype=configfs target=%s", CFG_MNT);
    } else {
        e = errno;
        record_event('E', "MOUNT_CONFIGFS_FAILED", "MOUNT_CONFIGFS", e,
                     "mount -t configfs none %s failed", CFG_MNT);
    }
}

/* ------------------------------------------------------------------ */
/* UDC discovery                                                       */
/* ------------------------------------------------------------------ */

static char g_udc_names[MAX_UDCS][UDC_NAME_MAX];
static int g_udc_count;
static int g_udc_last_errno;
static bool g_missing_recorded;

static int cmp_name128(const void *a, const void *b)
{
    return strcmp((const char *)a, (const char *)b);
}

static int scan_udcs(char names[][UDC_NAME_MAX], int max, int *extra_out)
{
    DIR *d;
    struct dirent *de;
    int n = 0, extra = 0, saved = 0;

    d = opendir(P("/sys/class/udc"));
    if (!d)
        return -errno;
    for (;;) {
        errno = 0;
        de = readdir(d);
        if (!de) {
            saved = errno;
            break;
        }
        if (strcmp(de->d_name, ".") == 0 || strcmp(de->d_name, "..") == 0)
            continue;
        if (n < max) {
            copy_str(names[n], UDC_NAME_MAX, de->d_name);
            n++;
        } else {
            extra++;
        }
    }
    closedir(d);
    if (n > 1)
        qsort(names, (size_t)n, UDC_NAME_MAX, cmp_name128);
    if (extra_out)
        *extra_out = extra;
    if (saved && n == 0)
        return -saved;
    return n;
}

static void refresh_udcs(const char *when, bool force_log)
{
    char tmp[MAX_UDCS][UDC_NAME_MAX];
    int extra = 0, rc, newcount, newerr = 0, i;
    bool changed;

    memset(tmp, 0, sizeof(tmp));
    rc = scan_udcs(tmp, MAX_UDCS, &extra);
    if (rc < 0) {
        newcount = 0;
        newerr = -rc;
    } else {
        newcount = rc;
    }
    changed = (newcount != g_udc_count) || (newerr != g_udc_last_errno);
    if (!changed) {
        for (i = 0; i < newcount; i++) {
            if (strcmp(tmp[i], g_udc_names[i]) != 0) {
                changed = true;
                break;
            }
        }
    }
    memset(g_udc_names, 0, sizeof(g_udc_names));
    for (i = 0; i < newcount; i++)
        copy_str(g_udc_names[i], UDC_NAME_MAX, tmp[i]);
    g_udc_count = newcount;
    g_udc_last_errno = newerr;

    if (force_log || changed || extra > 0) {
        char list[640];
        size_t off = 0;

        list[0] = '\0';
        for (i = 0; i < newcount; i++) {
            int n = snprintf(list + off, sizeof(list) - off, "%s%s",
                             i ? "," : "", g_udc_names[i]);

            if (n < 0 || (size_t)n >= sizeof(list) - off)
                break;
            off += (size_t)n;
        }
        log_line("UDC_SCAN when=%s dir=/sys/class/udc count=%d names=%s "
                 "scan_errno=%d truncated=%d",
                 when, newcount, newcount ? list : "<none>", newerr, extra);
        if (newerr && newerr != ENOENT) {
            record_event('E', "UDC_SCAN_FAILED", "UDC_SCAN", newerr,
                         "opendir /sys/class/udc failed when=%s", when);
        }
        for (i = 0; i < newcount; i++) {
            char target[PATH_MAX];
            int lr = read_link_text(PF("/sys/class/udc/%s", g_udc_names[i]),
                                    target, sizeof(target));

            if (lr >= 0) {
                log_line("UDC_DEVICE when=%s name=%s sysfs_link=%s",
                         when, g_udc_names[i], target);
            } else {
                log_line("UDC_DEVICE when=%s name=%s sysfs_link_errno=%d",
                         when, g_udc_names[i], -lr);
            }
        }
    }
}

/* ------------------------------------------------------------------ */
/* ConfigFS USB gadget                                                */
/* ------------------------------------------------------------------ */

static bool g_gadget_created;
static bool g_gadget_config_ok;
static bool g_bound;
static char g_bound_udc[UDC_NAME_MAX];
static uint64_t g_last_bind_try_ms;
static bool g_req_udc_warned;

static bool g1_mkdir(const char *rel, const char *stage, const char *code)
{
    char path[PATH_MAX];

    snprintf(path, sizeof(path), "%s%s/%s", g_root, G1, rel);
    return make_dir(path, stage, code);
}

static bool g1_write(const char *rel, const char *value,
                     const char *stage, const char *code)
{
    char path[PATH_MAX];

    snprintf(path, sizeof(path), "%s%s/%s", g_root, G1, rel);
    return write_attr_code(path, value, stage, code) == 0;
}

/* Like `cd $G1; ln -s functions/acm.usb0 configs/c.1/acm.usb0`. */
static int link_acm_function(void)
{
    char oldcwd[PATH_MAX];
    int rc, e = 0;

    if (!getcwd(oldcwd, sizeof(oldcwd))) {
        oldcwd[0] = '/';
        oldcwd[1] = '\0';
    }
    if (chdir(P(G1)) != 0) {
        e = errno;
        record_event('E', "FUNCTION_LINK_CHDIR_FAILED", "GADGET_LINK", e,
                     "chdir %s failed", G1);
        return -e;
    }
    rc = symlink("functions/acm.usb0", "configs/c.1/acm.usb0");
    if (rc < 0)
        e = errno;
    if (chdir(oldcwd) != 0)
        log_line("WARN cwd_restore_failed errno=%d(%s)", errno,
                 errno_name(errno));
    if (rc < 0) {
        record_event('E', "FUNCTION_LINK_FAILED", "GADGET_LINK", e,
                     "symlink functions/acm.usb0 -> configs/c.1/acm.usb0");
        return -e;
    }
    log_line("CFG_LINK ok path=%s/configs/c.1/acm.usb0 -> functions/acm.usb0",
             G1);
    return 0;
}

#if DIAG_USB_MODE != 0
static pid_t adb_pid = -1;
#ifdef DIAG_FAST_LAB
static int adb_request = -1;
static bool power_sent;
#endif

static void reap_diag_children(void)
{
    int status;
    pid_t pid;
    while ((pid = waitpid(-1, &status, WNOHANG)) > 0) {
        if (pid == adb_pid) {
            adb_pid = -1;
            log_line("ADB_EXIT status=%d restart=disabled", status);
        }
    }
}

static bool setup_adb(void)
{
    const unsigned long flags = MS_NOSUID | MS_NODEV | MS_NOEXEC;
    if (getpid() != 1 || mount("tmpfs", "/tmp", "tmpfs", flags, "size=16m,mode=0700") ||
        mkdir("/tmp/diag", 0700) || mkdir("/dev/usb-ffs", 0700) ||
        mkdir("/dev/usb-ffs/adb", 0700) ||
        !g1_mkdir("functions/ffs.adb", "ADB", "GADGET_MKDIR_FAILED") ||
        mount("adb", "/dev/usb-ffs/adb", "functionfs", flags, NULL))
        return false;
#ifdef DIAG_FAST_LAB
    int pair[2];
    if (g_action != ACT_FAST || socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0, pair))
        return false;
#endif
    adb_pid = fork();
#ifdef DIAG_FAST_LAB
    if (adb_pid != 0) {
        close(pair[1]);
        if (adb_pid < 0) close(pair[0]);
        else adb_request = pair[0];
    }
#endif
    if (adb_pid < 0)
        return false;
    if (!adb_pid) {
#ifdef DIAG_FAST_LAB
        if (dup2(pair[1], 3) < 0 || fcntl(3, F_SETFD, 0) || close_range(4, ~0u, 0))
            _exit(126);
#else
        if (close_range(3, ~0u, 0))
            _exit(126);
#endif
        execl("/bin/adbd", "adbd", (char *)NULL);
        _exit(127);
    }
    for (int i = 0; i < 100; ++i) {
        reap_diag_children();
        if (adb_pid < 0)
            return false;
        if (!access("/dev/usb-ffs/adb/ep2", F_OK) &&
            !symlink("/sys/kernel/config/usb_gadget/g1/functions/ffs.adb",
                     "/sys/kernel/config/usb_gadget/g1/configs/c.1/ffs.adb")) {
            log_line("ADB_READY functionfs=1 auth=pinned tcp=off");
            return true;
        }
        usleep(50000);
    }
    kill(adb_pid, SIGKILL);
    return false;
}
#endif

static bool setup_gadget(void)
{
    bool ok = true, a, b, c, d;

    if (!g_configfs_ready) {
        record_event('E', "GADGET_NO_CONFIGFS", "GADGET", ENODEV,
                     "configfs is not mounted; cannot create g1");
        return false;
    }
    if (!make_dir(P(G1), "GADGET_ROOT", "GADGET_CREATE_FAILED"))
        return false;
    g_gadget_created = true;
    log_line("GADGET_ROOT_CREATED path=%s", G1);

    /*
     * libcomposite normally exposes strings/, configs/ and functions/ as
     * default groups as soon as g1 exists.  mkdir on an existing configfs
     * group returns EEXIST (which make_dir accepts); naming them explicitly
     * keeps the same sequence correct on kernels/filesystems that do not
     * auto-create those parents, and makes the dependency visible in logs.
     */
    a = g1_mkdir("strings", "GADGET_LAYOUT", "GADGET_MKDIR_FAILED");
    ok = a && ok;
    a = g1_mkdir("configs", "GADGET_LAYOUT", "GADGET_MKDIR_FAILED");
    ok = a && ok;
    a = g1_mkdir("functions", "GADGET_LAYOUT", "GADGET_MKDIR_FAILED");
    ok = a && ok;

    a = g1_write("idVendor", "0x18d1", "GADGET_DESC", "GADGET_ATTR_WRITE_FAILED");
    ok = a && ok;
    a = g1_write("idProduct", DIAG_PID, "GADGET_DESC", "GADGET_ATTR_WRITE_FAILED");
    ok = a && ok;
    a = g1_write("bcdDevice", "0x0100", "GADGET_DESC", "GADGET_ATTR_WRITE_FAILED");
    ok = a && ok;
    a = g1_write("bcdUSB", "0x0200", "GADGET_DESC", "GADGET_ATTR_WRITE_FAILED");
    ok = a && ok;
    a = g1_write("bDeviceClass", DIAG_USB_MODE == 2 ? "0xef" : DIAG_USB_MODE ? "0x00" : "0x02", "GADGET_DESC", "GADGET_ATTR_WRITE_FAILED");
    ok = a && ok;
    a = g1_write("bDeviceSubClass", DIAG_USB_MODE == 2 ? "0x02" : "0x00", "GADGET_DESC", "GADGET_ATTR_WRITE_FAILED");
    ok = a && ok;
    a = g1_write("bDeviceProtocol", DIAG_USB_MODE == 2 ? "0x01" : "0x00", "GADGET_DESC", "GADGET_ATTR_WRITE_FAILED");
    ok = a && ok;
    a = g1_write("bMaxPacketSize0", "64", "GADGET_DESC", "GADGET_ATTR_WRITE_FAILED");
    ok = a && ok;

    a = g1_mkdir("strings/0x409", "GADGET_STRINGS", "GADGET_MKDIR_FAILED");
    ok = a && ok;
    if (a) {
        b = g1_write("strings/0x409/serialnumber", DIAG_SERIAL,
                     "GADGET_STRINGS", "GADGET_ATTR_WRITE_FAILED");
        ok = b && ok;
        b = g1_write("strings/0x409/manufacturer", "Begonia USB Diagnostics",
                     "GADGET_STRINGS", "GADGET_ATTR_WRITE_FAILED");
        ok = b && ok;
        b = g1_write("strings/0x409/product", DIAG_USB_MODE ? "Begonia diagnostic " USB_FUNCTIONS : "Begonia P3D6 USB Diagnostic ACM",
                     "GADGET_STRINGS", "GADGET_ATTR_WRITE_FAILED");
        ok = b && ok;
    }

    a = g1_mkdir("configs/c.1", "GADGET_CONFIG", "GADGET_MKDIR_FAILED");
    ok = a && ok;
    b = a && g1_mkdir("configs/c.1/strings", "GADGET_CONFIG",
                      "GADGET_MKDIR_FAILED");
    ok = b && ok;
    if (b)
        b = g1_mkdir("configs/c.1/strings/0x409", "GADGET_CONFIG",
                      "GADGET_MKDIR_FAILED");
    ok = b && ok;
    if (a) {
        c = g1_write("configs/c.1/MaxPower", "250", "GADGET_CONFIG",
                     "GADGET_ATTR_WRITE_FAILED");
        ok = c && ok;
        c = g1_write("configs/c.1/bmAttributes", "0x80", "GADGET_CONFIG",
                     "GADGET_ATTR_WRITE_FAILED");
        ok = c && ok;
    } else {
        c = false;
    }
    if (b) {
        d = g1_write("configs/c.1/strings/0x409/configuration",
                     DIAG_USB_MODE ? USB_FUNCTIONS : "P3D6 read-only diagnostic serial", "GADGET_CONFIG",
                     "GADGET_ATTR_WRITE_FAILED");
        ok = d && ok;
    }

#if DIAG_USB_MODE != 0
    if (!ok || !setup_adb()) {
        log_line("ADB_SETUP_FAILED errno=%d bind=denied", errno);
        return false;
    }
#endif
    if (DIAG_USB_MODE != 1) {
    a = g1_mkdir("functions/acm.usb0", "GADGET_FUNCTION", "GADGET_MKDIR_FAILED");
    ok = a && ok;
    if (a && c) {
        int lr = link_acm_function();

        if (lr < 0)
            ok = false;
    } else {
        ok = false;
    }
    } else {
        g_acm_blocked = true;
    }
    g_gadget_config_ok = ok;
    log_line("GADGET_CONFIG_READY ok=%d vid=0x18d1 pid=" DIAG_PID " "
             "config=c.1 function=" USB_FUNCTIONS, ok ? 1 : 0);
    return ok;
}

/* ------------------------------------------------------------------ */
/* ACM ttyGS node creation and optional mirror fd                      */
/* ------------------------------------------------------------------ */

static char g_ttygs_name[64];
static bool g_acm_open_warned;
static bool g_ttygs_node_announced;

static int ensure_ttygs_nodes(void)
{
    if (DIAG_USB_MODE == 1) return 0;
    DIR *d;
    struct dirent *de;
    int found = 0;

    d = opendir(P("/sys/class/tty"));
    if (!d)
        return -errno;
    while ((de = readdir(d)) != NULL) {
        char dev[64], node[PATH_MAX];
        unsigned maj, min;
        struct stat st;
        int r;

        if (strncmp(de->d_name, "ttyGS", 5) != 0)
            continue;
        found++;
        if (!g_ttygs_name[0])
            copy_str(g_ttygs_name, sizeof(g_ttygs_name), de->d_name);
        r = read_text(PF("/sys/class/tty/%s/dev", de->d_name),
                      dev, sizeof(dev));
        if (r < 0) {
            record_event('W', "TTYGS_DEV_READ_FAILED", "ACM_TTY", -r,
                         "sysfs dev attribute for %s", de->d_name);
            continue;
        }
        if (sscanf(dev, "%u:%u", &maj, &min) != 2) {
            record_event('W', "TTYGS_DEV_PARSE_FAILED", "ACM_TTY", EINVAL,
                         "%s dev value=%s", de->d_name, dev);
            continue;
        }
        snprintf(node, sizeof(node), "%s/dev/%s", g_root, de->d_name);
        if (lstat(node, &st) == 0)
            continue;
        if (mknod(node, S_IFCHR | 0600, makedev(maj, min)) == 0) {
            log_line("ACM_TTY_NODE_CREATED name=%s path=/dev/%s major=%u minor=%u",
                     de->d_name, de->d_name, maj, min);
        } else if (errno != EEXIST) {
            record_event('W', "TTYGS_NODE_CREATE_FAILED", "ACM_TTY", errno,
                         "mknod /dev/%s major=%u minor=%u", de->d_name, maj, min);
        }
    }
    closedir(d);
    if (found && !g_ttygs_node_announced) {
        g_ttygs_node_announced = true;
        log_line("ACM_TTY_READY device=/dev/%s ttygs_count=%d",
                 g_ttygs_name, found);
    }
    return found;
}

static bool g_acm_open_warned;

static bool try_open_acm(void)
{
    char path[PATH_MAX];
    int fd;

    if (g_acm_fd >= 0)
        return true;
    if (g_acm_blocked || !g_bound)
        return false;
    if (ensure_ttygs_nodes() <= 0)
        return false;
    snprintf(path, sizeof(path), "%s/dev/%s", g_root, g_ttygs_name);
#ifdef USBDIAG_SIM
    {
        const char *offline = getenv("USBDIAG_SIM_ACM_OFFLINE");

        if (offline && *offline && access(offline, F_OK) == 0) {
            errno = ENODEV;
            fd = -1;
        } else {
            /* Regular-file fixture: append so reopened sessions do not
             * overwrite the first session's captured transport bytes. */
            fd = open(path, O_RDWR | O_APPEND | O_NONBLOCK | O_NOCTTY |
                      O_CLOEXEC);
        }
    }
#else
    fd = open(path, O_RDWR | O_NONBLOCK | O_NOCTTY | O_CLOEXEC);
#endif
    if (fd < 0) {
        if (!g_acm_open_warned) {
            g_acm_open_warned = true;
            record_event('W', "ACM_SERIAL_OPEN_FAILED", "ACM_TTY", errno,
                         "open /dev/%s failed; will retry", g_ttygs_name);
        }
        return false;
    }
#ifndef USBDIAG_SIM
    if (isatty(fd)) {
        struct termios tio;

        if (tcgetattr(fd, &tio) == 0) {
            cfmakeraw(&tio);
            tio.c_cflag |= CLOCAL | CREAD;
            (void)tcsetattr(fd, TCSANOW, &tio);
        }
    }
#endif
    g_cmd_len = 0;
    g_cmd_overflow = false;
    g_acm_open_warned = false;
    g_acm_sessions++;
    g_host_seen = false;
    g_last_host_rx_ms = mono_ms();
    if (strcmp(g_boot_stage, "configured") != 0)
        snprintf(g_boot_stage, sizeof(g_boot_stage), "%s",
                 g_bound ? "bound" : "init");
    /* Record ACM_SERIAL_OPEN into the ring before publishing the fd: the
     * host must see HELLO first, then the replay (newest entry is this
     * open record), never an unframed/live LOG ahead of HELLO. */
    log_line("ACM_SERIAL_OPEN path=/dev/%s fd=%d session=%u proto=%d",
             g_ttygs_name, fd, g_acm_sessions, g_wire_proto);
    g_acm_fd = fd;
    /* A disconnect may discard a queued suffix even after a full write.
     * Separate the next HELLO without resetting the boot sequence. */
    if (g_wire_proto == 3 && g_acm_sessions > 1)
        g_b3_resync = true;
#ifdef BEGONIA_ACM_CHALLENGE_FIRST
    if (g_wire_proto == 3) {
        /* ttyGS open does not imply usbser has a reader. Keep the ring
         * local; LOGS remains available explicitly after the challenge. */
        g_wait_hello = true;
        log_line("ACM_WAIT_FRESH_HELLO proto=3 session=%u", g_acm_sessions);
        return true;
    }
#endif
    acm_send_hello("acm_open");
    acm_replay_ring("acm_open");
    send_status_frame("acm_open");
    return g_acm_fd >= 0;
}

/* ------------------------------------------------------------------ */
/* Binding and monitoring                                              */
/* ------------------------------------------------------------------ */

static char g_last_state[UDC_NAME_MAX];
static bool g_state_read_warned;

static int write_udc_bind(const char *udc)
{
    char path[PATH_MAX];
    int r;

    snprintf(path, sizeof(path), "%s%s/UDC", g_root, G1);
    r = write_attr_code(path, udc, "UDC_BIND", "UDC_BIND_FAILED");
    if (r < 0)
        return r;
    g_bound = true;
    snprintf(g_bound_udc, sizeof(g_bound_udc), "%s", udc);
    log_line("GADGET_BOUND udc=%s function=" USB_FUNCTIONS, udc);
#ifdef USBDIAG_SIM
    {
        /* Make the fake /sys/class/udc/<name>/state follow the fake bind. */
        char sp[PATH_MAX];
        int fd;

        snprintf(sp, sizeof(sp), "%s/sys/class/udc/%s/state", g_root, udc);
        fd = open(sp, O_WRONLY | O_TRUNC);
        if (fd >= 0) {
            ssize_t wn = write(fd, "configured\n", 11);

            (void)wn;
            close(fd);
        }
        snprintf(sp, sizeof(sp), "%s/sys/class/udc/%s/current_speed", g_root,
                 udc);
        fd = open(sp, O_WRONLY | O_TRUNC);
        if (fd >= 0) {
            ssize_t wn = write(fd, "high-speed\n", 11);

            (void)wn;
            close(fd);
        }
    }
#endif
    return 0;
}

static bool maybe_bind(const char *reason)
{
    int i, idx = 0;

    if (g_bound)
        return true;
    if (!g_gadget_config_ok) {
        log_line("UDC_BIND_SKIPPED reason=%s gadget_config_ok=0", reason);
        return false;
    }
    if (g_udc_count <= 0) {
        if (!g_missing_recorded) {
            g_missing_recorded = true;
            record_event('E', "UDC_NOT_FOUND", "UDC_BIND", ENOENT,
                         "no entries below /sys/class/udc; gadget configured "
                         "but cannot bind (when=%s)", reason);
        }
        log_line("UDC_BIND_SKIPPED reason=%s udc_count=0", reason);
        return false;
    }
    if (g_requested_udc[0]) {
        for (i = 0; i < g_udc_count; i++) {
            if (strcmp(g_udc_names[i], g_requested_udc) == 0) {
                idx = i;
                break;
            }
        }
        if (i == g_udc_count && !g_req_udc_warned) {
            g_req_udc_warned = true;
            record_event('W', "REQUESTED_UDC_NOT_FOUND", "UDC_BIND", ENOENT,
                         "requested=%s; falling back to first sorted UDC=%s",
                         g_requested_udc, g_udc_names[0]);
        }
    }
    log_line("UDC_BIND_BEGIN reason=%s udc=%s", reason, g_udc_names[idx]);
    g_last_bind_try_ms = mono_ms();
    if (write_udc_bind(g_udc_names[idx]) < 0) {
        log_line("UDC_BIND_FAILED reason=%s udc=%s", reason, g_udc_names[idx]);
        return false;
    }
    return true;
}

static void update_emergency_snapshot(const char *reason); /* forward */
static void emit_full_diagnostics(const char *reason, bool with_klog); /* forward */

static void poll_udc_state(bool allow_configured_dump)
{
    char state[UDC_NAME_MAX], from[UDC_NAME_MAX];
    int r;

    if (!g_bound)
        return;
    r = read_text(PF("/sys/class/udc/%s/state", g_bound_udc),
                  state, sizeof(state));
    if (r < 0) {
        if (!g_state_read_warned) {
            g_state_read_warned = true;
            record_event('W', "UDC_STATE_READ_FAILED", "UDC_MONITOR", -r,
                         "read /sys/class/udc/%s/state failed", g_bound_udc);
        }
        snprintf(state, sizeof(state), "unreadable");
    }
    if (strcmp(state, g_last_state) != 0) {
        if (g_last_state[0])
            snprintf(from, sizeof(from), "%s", g_last_state);
        else
            snprintf(from, sizeof(from), "<initial>");
        snprintf(g_last_state, sizeof(g_last_state), "%s", state);
        log_line("UDC_STATE_CHANGE udc=%s from=%s to=%s",
                 g_bound_udc, from, state);
        if (strcmp(state, "configured") == 0) {
            copy_str(g_boot_stage, sizeof(g_boot_stage), "configured");
            log_line("USB_CONFIGURED udc=%s vid=0x18d1 pid=" DIAG_PID " "
                     "config=c.1 function=" USB_FUNCTIONS, g_bound_udc);
            if (allow_configured_dump)
                emit_full_diagnostics("udc_configured", true);
        } else if (g_boot_stage[0] && strcmp(g_boot_stage, "configured") == 0) {
            copy_str(g_boot_stage, sizeof(g_boot_stage), "bound");
        }
    }
}

static void log_status_line(void)
{
    unsigned errors = 0, warnings = 0;
    const char *tty = g_ttygs_name[0] ? g_ttygs_name : "<none>";

    count_events(&errors, &warnings);
    if (g_bound) {
        char speed[64] = "unknown";

        (void)read_text(PF("/sys/class/udc/%s/current_speed", g_bound_udc),
                        speed, sizeof(speed));
        log_line("STATUS elapsed_ms=%llu bound=1 udc=%s state=%s speed=%s "
                 "ttygs=%s acm_fd=%d errors=%u warnings=%u",
                 (unsigned long long)elapsed_ms(), g_bound_udc,
                 g_last_state[0] ? g_last_state : "<unknown>", speed, tty,
                 g_acm_fd, errors, warnings);
    } else {
        log_line("STATUS elapsed_ms=%llu bound=0 udc_count=%d state=n/a "
                 "speed=n/a ttygs=%s acm_fd=%d errors=%u warnings=%u",
                 (unsigned long long)elapsed_ms(), g_udc_count, tty,
                 g_acm_fd, errors, warnings);
    }
}

/* ------------------------------------------------------------------ */
/* Protocol v2 status/heartbeat and read-only host commands            */
/* ------------------------------------------------------------------ */

static void tokenize_inplace(char *s)
{
    for (; *s; s++) {
        if (*s == ' ' || *s == '\t' || *s == '\n' || *s == '\r')
            *s = '_';
    }
}

/* UFS: scan platform drivers for the MediaTek UFS host controller. */
static void snapshot_ufs(char *state, size_t scap, char *drv, size_t dcap)
{
    DIR *d = opendir(P("/sys/bus/platform/drivers"));

    copy_str(state, scap, "unavailable");
    copy_str(drv, dcap, "none");
    if (!d)
        return;
    for (;;) {
        struct dirent *de = readdir(d);
        char dpath[PATH_MAX];
        DIR *dd;
        int entries = 0;
        struct dirent *sub;

        if (!de)
            break;
        if (!strstr(de->d_name, "ufshci") && !strstr(de->d_name, "ufshcd-mtk") &&
            !strstr(de->d_name, "ufs-mediatek"))
            continue;
        snprintf(dpath, sizeof(dpath), "%s/sys/bus/platform/drivers/%s",
                 g_root, de->d_name);
        dd = opendir(dpath);
        if (!dd)
            continue;
        while ((sub = readdir(dd)) != NULL) {
            if (strcmp(sub->d_name, ".") == 0 || strcmp(sub->d_name, "..") == 0)
                continue;
            if (strcmp(sub->d_name, "module") == 0 ||
                strcmp(sub->d_name, "uevent") == 0 ||
                strcmp(sub->d_name, "bind") == 0 ||
                strcmp(sub->d_name, "unbind") == 0)
                continue;
            entries++;
        }
        closedir(dd);
        copy_str(drv, dcap, de->d_name);
        if (entries > 0) {
            copy_str(state, scap, "bound");
            break;
        }
        copy_str(state, scap, "unbound");
    }
    closedir(d);
}

/* Watchdog: sysfs class when CONFIG_WATCHDOG_SYSFS is on, else driver bind. */
static void snapshot_watchdog(char *state, size_t scap, char *ident, size_t icap,
                              char *timeout, size_t tcap, char *timeleft,
                              size_t lcap, char *keepalive, size_t kcap)
{
    char tmp[128];
    int r;

    copy_str(state, scap, "unavailable");
    copy_str(ident, icap, "none");
    copy_str(timeout, tcap, "?");
    copy_str(timeleft, lcap, "?");
    copy_str(keepalive, kcap, "unknown");
    copy_str(g_wdt_rev, sizeof(g_wdt_rev), "unknown");
    copy_str(g_wdt_diag, sizeof(g_wdt_diag), "absent");
    /* Patch 0037 exposed begonia_wdt_keepalive (custom 5 s timer).  The
     * reviewed revision 0038 removes that timer/parameter and exposes
     * begonia_wdt_diag (core-aligned feeding + TOPRGU diagnostics).  Report
     * exactly which ABI is present instead of claiming a feeding mode that
     * the running kernel does not have. */
    {
        int legacy = 0;
        r = read_text(P("/sys/module/mtk_wdt/parameters/begonia_wdt_keepalive"),
                      tmp, sizeof(tmp));
        if (r >= 0) {
            legacy = 1;
            tokenize_inplace(tmp);
            copy_str(keepalive, kcap, tmp[0] ? tmp : "empty");
            copy_str(g_wdt_rev, sizeof(g_wdt_rev), "0037-keepalive");
        }
        r = read_text(P("/sys/module/mtk_wdt/parameters/begonia_wdt_diag"),
                      tmp, sizeof(tmp));
        if (r >= 0) {
            tokenize_inplace(tmp);
            copy_str(g_wdt_diag, sizeof(g_wdt_diag), tmp[0] ? tmp : "empty");
            if (legacy) {
                copy_str(g_wdt_rev, sizeof(g_wdt_rev), "mixed-0037-0038");
            } else {
                copy_str(g_wdt_rev, sizeof(g_wdt_rev), "0038-core-diag");
                copy_str(keepalive, kcap, "n/a");
            }
        }
    }
    r = read_text(P("/sys/class/watchdog/watchdog0/state"), tmp, sizeof(tmp));
    if (r >= 0) {
        tokenize_inplace(tmp);
        copy_str(state, scap, tmp[0] ? tmp : "unknown");
        if (read_text(P("/sys/class/watchdog/watchdog0/identity"),
                      tmp, sizeof(tmp)) >= 0) {
            tokenize_inplace(tmp);
            copy_str(ident, icap, tmp[0] ? tmp : "none");
        }
        if (read_text(P("/sys/class/watchdog/watchdog0/timeout"),
                      tmp, sizeof(tmp)) >= 0)
            copy_str(timeout, tcap, tmp);
        if (read_text(P("/sys/class/watchdog/watchdog0/timeleft"),
                      tmp, sizeof(tmp)) >= 0)
            copy_str(timeleft, lcap, tmp);
        return;
    }
    {
        DIR *d = opendir(P("/sys/bus/platform/drivers/mtk-wdt"));
        struct dirent *de;
        int entries = 0;

        if (!d)
            return;
        while ((de = readdir(d)) != NULL) {
            if (strcmp(de->d_name, ".") == 0 || strcmp(de->d_name, "..") == 0 ||
                strcmp(de->d_name, "module") == 0 ||
                strcmp(de->d_name, "uevent") == 0 ||
                strcmp(de->d_name, "bind") == 0 ||
                strcmp(de->d_name, "unbind") == 0)
                continue;
            entries++;
        }
        closedir(d);
        if (entries > 0) {
            copy_str(state, scap, "bound");
            copy_str(ident, icap, "mtk-wdt");
        }
    }
}

/* DRM: /sys/class/drm/card* plus connector status. */
static void snapshot_drm(char *state, size_t scap, char *drv, size_t dcap,
                         char *conn, size_t ccap)
{
    DIR *d = opendir(P("/sys/class/drm"));
    struct dirent *de;
    bool present = false;
    unsigned total = 0, connected = 0;

    copy_str(state, scap, "absent");
    copy_str(drv, dcap, "none");
    copy_str(conn, ccap, "0/0");
    if (!d)
        return;
    while ((de = readdir(d)) != NULL) {
        if (strncmp(de->d_name, "card", 4) != 0)
            continue;
        if (strchr(de->d_name, '-') != NULL) {
            char val[32];
            int r = read_text(PF("/sys/class/drm/%s/status", de->d_name),
                              val, sizeof(val));

            total++;
            if (r >= 0 && strcmp(val, "connected") == 0)
                connected++;
            continue;
        }
        if (!present && isdigit((unsigned char)de->d_name[4])) {
            char target[PATH_MAX];
            const char *base;

            present = true;
            if (read_link_text(PF("/sys/class/drm/%s/device/driver",
                                  de->d_name), target, sizeof(target)) >= 0) {
                base = strrchr(target, '/');
                base = base ? base + 1 : target;
                copy_str(drv, dcap, base);
            }
        }
    }
    closedir(d);
    if (present) {
        copy_str(state, scap, "present");
        snprintf(conn, ccap, "%u/%u", connected, total);
    }
}

/* Parse one "key=value" token out of a whitespace-separated flat text blob.
 * Returns 1 when found; the value (bounded, no spaces) is copied to out. */
static int text_field(const char *blob, const char *key, char *out, size_t cap)
{
    size_t klen = strlen(key);
    const char *p = blob;

    if (cap == 0)
        return 0;
    out[0] = '\0';
    while ((p = strstr(p, key)) != NULL) {
        const char *v;
        size_t n;

        if (p > blob && p[-1] != ' ')
            { p += klen; continue; }
        v = p + klen;
        /* Accept both "key=value" and "key: value" / "key value" forms. */
        while (*v == ' ')
            v++;
        if (*v == '\0')
            { p += klen; continue; }
        n = 0;
        while (v[n] && v[n] != ' ' && n + 1 < cap)
            n++;
        memcpy(out, v, n);
        out[n] = '\0';
        return 1;
    }
    return 0;
}

/* Flatten a multi-line proc dump into single spaces so key=value parsing is
 * line-agnostic (same treatment send_text_command() gives to the host). */
static void flatten_text(char *s)
{
    size_t i;

    for (i = 0; s[i]; i++) {
        unsigned char c = (unsigned char)s[i];

        if (c == '\r' || c == '\n' || c == '\t')
            s[i] = ' ';
        else if (c < 32 || c >= 127)
            s[i] = ' ';
    }
}

/* /proc/begonia_regulator_diag key_rails: "vs1=ENABLED vs1_rc=1 vs2=UNAVAILABLE
 * vs2_rc=-1 vcore=UNKNOWN vcore_rc=-95".  States come from the kernel's own
 * tri-state (begonia_reg_diag_state_text), so the USB protocol, the on-device
 * dash2 display and the web dashboard all show the same word.  Returns 1 when
 * the key_rails line was parsed, 0 otherwise. */
static int snapshot_regulator_rails(char *vs1, size_t v1cap, char *vs2,
                                    size_t v2cap, char *vcore, size_t vccap)
{
    char buf[2048], key[32];
    const char *line;
    int n;

    copy_str(vs1, v1cap, "unknown");
    copy_str(vs2, v2cap, "unknown");
    copy_str(vcore, vccap, "unknown");
    n = read_text(P("/proc/begonia_regulator_diag"), buf, sizeof(buf));
    if (n < 0)
        return 0;
    flatten_text(buf);
    if (!strstr(buf, "key_rails "))
        return 0;
    snprintf(key, sizeof(key), "key_rails ");
    line = strstr(buf, key) + strlen(key);
    if (!text_field(line, "vs1=", vs1, v1cap))
        copy_str(vs1, v1cap, "unknown");
    if (!text_field(line, "vs2=", vs2, v2cap))
        copy_str(vs2, v2cap, "unknown");
    if (!text_field(line, "vcore=", vcore, vccap))
        copy_str(vcore, vccap, "unknown");
    return 1;
}

/* /proc/begonia_touch_diag: "driver: X ... handler: registered (rc=0)
 * connected=yes|no ... touch: UP|DOWN".  Returns 1 when the proc node was
 * read, 0 otherwise; state is PASS/WAIT/FAIL to match the dash2 grammar. */
static int snapshot_touch(char *state, size_t scap, char *drv, size_t dcap)
{
    char buf[2048], conn[16], handler[32];

    copy_str(state, scap, "unknown");
    copy_str(drv, dcap, "none");
    if (read_text(P("/proc/begonia_touch_diag"), buf, sizeof(buf)) < 0)
        return 0;
    flatten_text(buf);
    if (!text_field(buf, "driver:", drv, dcap) || !strcmp(drv, "none"))
        copy_str(drv, dcap, "none");
    if (!text_field(buf, "connected=", conn, sizeof(conn)))
        return 1;
    if (!text_field(buf, "handler:", handler, sizeof(handler)))
        copy_str(handler, sizeof(handler), "unregistered");
    if (!strcmp(conn, "yes"))
        copy_str(state, scap, "PASS");
    else if (strstr(handler, "registered") && strcmp(handler, "unregistered") != 0)
        copy_str(state, scap, "WAIT");
    else
        copy_str(state, scap, "FAIL");
    return 1;
}

static const char *kernel_release_token(void)
{
    static char rel[96];
    static bool cached;

    if (!cached) {
#ifdef USBDIAG_SIM
        char tmp[512];
        int r = read_text(P("/proc/version"), tmp, sizeof(tmp));
        if (r >= 0) {
            char *v = strstr(tmp, "version ");

            if (v) {
                v += 8;
                snprintf(rel, sizeof(rel), "%.*s",
                         (int)strcspn(v, " \t\r\n"), v);
            }
        }
#else
        struct utsname uts;

        if (uname(&uts) == 0)
            snprintf(rel, sizeof(rel), "%s", uts.release);
#endif
        if (!rel[0])
            copy_str(rel, sizeof(rel), "unknown");
        cached = true;
    }
    return rel;
}

static unsigned system_uptime_s(void)
{
    char buf[64];
    int r = read_text(P("/proc/uptime"), buf, sizeof(buf));

    if (r > 0) {
        unsigned long sec = 0;

        if (sscanf(buf, "%lu", &sec) == 1)
            return (unsigned)sec;
    }
    return (unsigned)(elapsed_ms() / 1000u);
}

static void build_status_line(char *out, size_t cap, const char *reason)
{
    char ufs[40], ufsdrv[64], wdt[40], wdtid[40], wdtto[16], wdtleft[16];
    char wdtka[24], drm[24], drmd[64], drmc[24], speed[64] = "unknown";
    char vs1[16], vs2[16], vcore[16], touch[16], touchdrv[48];
    char state[96] = "unavailable";
    char idle[24];
    unsigned errors = 0, warnings = 0;
    const char *usbval;

    if (g_bound) {
        int r = read_text(PF("/sys/class/udc/%s/state", g_bound_udc),
                          state, sizeof(state));
        char sp[64];

        if (r < 0)
            copy_str(state, sizeof(state), "unreadable");
        if (read_text(PF("/sys/class/udc/%s/current_speed", g_bound_udc),
                      sp, sizeof(sp)) >= 0)
            copy_str(speed, sizeof(speed), sp);
    }
    snapshot_ufs(ufs, sizeof(ufs), ufsdrv, sizeof(ufsdrv));
    snapshot_watchdog(wdt, sizeof(wdt), wdtid, sizeof(wdtid), wdtto,
                      sizeof(wdtto), wdtleft, sizeof(wdtleft), wdtka,
                      sizeof(wdtka));
    snapshot_drm(drm, sizeof(drm), drmd, sizeof(drmd), drmc, sizeof(drmc));
    snapshot_regulator_rails(vs1, sizeof(vs1), vs2, sizeof(vs2),
                             vcore, sizeof(vcore));
    snapshot_touch(touch, sizeof(touch), touchdrv, sizeof(touchdrv));
    count_events(&errors, &warnings);
    if (g_bound && strcmp(state, "configured") == 0)
        usbval = "configured";
    else if (g_bound)
        usbval = "bound";
    else
        usbval = "unbound";
    if (g_host_seen)
        snprintf(idle, sizeof(idle), "%llu",
                 (unsigned long long)(mono_ms() - g_last_host_rx_ms));
    else
        snprintf(idle, sizeof(idle), "n/a");
    snprintf(out, cap,
             "STATUS proto=%d seq=%u reason=%s uptime_ms=%llu system_uptime_s=%u "
             "boot_stage=%s kernel=%s udc_count=%d udc=%s udc_state=%s speed=%s "
             "usb=%s ufs=%s ufs_driver=%s watchdog=%s wdt_identity=%s "
             "wdt_timeout=%s wdt_timeleft=%s wdt_keepalive=%s wdt_rev=%s "
             "wdt_diag=%s drm=%s "
             "drm_driver=%s drm_connectors=%s ttygs=%s acm=%s acm_sessions=%u "
             "host_seen=%d host_idle_ms=%s host_cmds=%u bad_cmds=%u errors=%u "
             "warnings=%u log_seq=%llu log_dropped=%llu log_ring_count=%u "
             "vs1=%s vs2=%s vcore=%s touch=%s touch_driver=%s\n",
             g_wire_proto, ++g_status_seq, reason,
             (unsigned long long)elapsed_ms(), system_uptime_s(),
             g_boot_stage, kernel_release_token(), g_udc_count,
             g_bound ? g_bound_udc : "none", g_bound ? state : "n/a", speed,
             usbval, ufs, ufsdrv, wdt, wdtid, wdtto, wdtleft, wdtka,
             g_wdt_rev, g_wdt_diag, drm,
             drmd, drmc, g_ttygs_name[0] ? g_ttygs_name : "none",
             g_acm_fd >= 0 ? "open" : "closed", g_acm_sessions,
             g_host_seen ? 1 : 0, idle, g_host_cmds, g_bad_cmds, errors,
             warnings, (unsigned long long)g_log_seq,
             (unsigned long long)g_log_dropped, g_ring_count,
             vs1, vs2, vcore, touch, touchdrv);
}

static void acm_proto_send(const char *buf, size_t len, unsigned budget_ms)
{
    ssize_t wr;

    if (g_acm_fd < 0 || g_wait_hello)
        return;
    wr = acm_write_all(buf, len, budget_ms);
    if (wr < 0)
        acm_note_failure((int)-wr);
}

static void send_status_frame(const char *reason)
{
    char line[1536];

    if (g_acm_fd < 0)
        return;
    build_status_line(line, sizeof(line), reason);
    acm_proto_send(line, strlen(line), 1800);
    /* STATUS and SCREEN are paired on every replay/command/period. */
    send_screen_frame(reason);
}

static void screen_copy_token(char *dst, size_t cap, const char *src,
                              const char *extra)
{
    size_t o = 0;

    if (cap == 0)
        return;
    while (src && *src && o + 1 < cap) {
        unsigned char c = (unsigned char)*src++;

        if ((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') ||
            (c >= '0' && c <= '9') || strchr(extra, (int)c) != NULL)
            dst[o++] = (char)c;
    }
    dst[o] = '\0';
}

/*
 * SCREEN is derived at call time from the kernel's read-only boot-state
 * procfs snapshot plus init's own gadget/ACM bookkeeping:
 *   meta stage=       -> last_stage      meta last_errno= -> last_errno
 *   meta wdt_pings=   -> wdt_pings       subsystem usb_phy/mtu3/udc STATE
 *   subsystem display READY detail "simpledrm fbdev WxH active"
 *                     -> dashboard_ready=1; any READY detail mentioning
 *                        "fbdev" (or /sys/class/graphics/fb0 existing)
 *                        -> fb_ready=1
 * Missing/unreadable proc data yields UNKNOWN subsystem states, stage
 * "unknown", errno 0 and wdt_pings 0; sysfs fb0 can still prove fb_ready.
 */
static void build_screen_line(char *out, size_t cap, const char *reason)
{
    static char bs[16384];
    char stage[40] = "unknown";
    char usb_phy[24] = "UNKNOWN", mtu3[24] = "UNKNOWN", udc[24] = "UNKNOWN";
    char display_state[24] = "NOT_STARTED";
    char display_detail[192] = "";
    char rsn[32];
    const char *gadget;
    int last_errno = 0;
    unsigned wdt_pings = 0;
    int fb_ready, dashboard_ready, configured, host_connected;
    int r = read_text(P("/proc/begonia_boot_state"), bs, sizeof(bs));

    if (r >= 0) {
        char *line = bs;

        copy_str(usb_phy, sizeof(usb_phy), "NOT_STARTED");
        copy_str(mtu3, sizeof(mtu3), "NOT_STARTED");
        copy_str(udc, sizeof(udc), "NOT_STARTED");
        while (*line) {
            char *nl = strchr(line, '\n');

            if (nl)
                *nl = '\0';
            if (strncmp(line, "meta ", 5) == 0) {
                char *save = NULL;
                char *tok = strtok_r(line + 5, " \t", &save);

                while (tok) {
                    if (strncmp(tok, "stage=", 6) == 0)
                        screen_copy_token(stage, sizeof(stage), tok + 6, "_-.");
                    else if (strncmp(tok, "last_errno=", 11) == 0)
                        last_errno = (int)strtol(tok + 11, NULL, 10);
                    else if (strncmp(tok, "wdt_pings=", 10) == 0)
                        wdt_pings = (unsigned)strtoul(tok + 10, NULL, 10);
                    tok = strtok_r(NULL, " \t", &save);
                }
            } else if (strncmp(line, "subsystem ", 10) == 0) {
                char *fields[5];
                char *p = line + 10;
                int fi, have = 1;

                /* name STATE errno timestamp stage_id [detail...] */
                for (fi = 0; fi < 5; fi++) {
                    while (*p == ' ' || *p == '\t')
                        p++;
                    if (!*p) {
                        have = 0;
                        break;
                    }
                    fields[fi] = p;
                    while (*p && *p != ' ' && *p != '\t')
                        p++;
                    if (*p)
                        *p++ = '\0';
                }
                while (*p == ' ' || *p == '\t')
                    p++;
                if (have) {
                    char *name = fields[0];
                    char *state = fields[1];
                    char *detail = p;

                    if (strcmp(name, "usb_phy") == 0)
                        screen_copy_token(usb_phy, sizeof(usb_phy), state, "_");
                    else if (strcmp(name, "mtu3") == 0)
                        screen_copy_token(mtu3, sizeof(mtu3), state, "_");
                    else if (strcmp(name, "udc") == 0)
                        screen_copy_token(udc, sizeof(udc), state, "_");
                    else if (strcmp(name, "display") == 0) {
                        screen_copy_token(display_state,
                                          sizeof(display_state), state, "_");
                        copy_str(display_detail, sizeof(display_detail),
                                 detail);
                    }
                }
            }
            if (!nl)
                break;
            line = nl + 1;
        }
    }
    fb_ready = access(P("/sys/class/graphics/fb0"), F_OK) == 0 ||
               (strcmp(display_state, "READY") == 0 &&
                strstr(display_detail, "fbdev") != NULL);
    dashboard_ready = strcmp(display_state, "READY") == 0 &&
                      strstr(display_detail, "simpledrm fbdev") != NULL &&
                      strstr(display_detail, "active") != NULL;
    if (!g_gadget_created)
        gadget = "absent";
    else if (!g_gadget_config_ok)
        gadget = "config_failed";
    else if (!g_bound)
        gadget = "ready";
    else if (strcmp(g_last_state, "configured") == 0)
        gadget = "configured";
    else
        gadget = "bound";
    configured = g_bound && strcmp(g_last_state, "configured") == 0;
    host_connected = g_acm_fd >= 0 && g_host_seen;
    screen_copy_token(rsn, sizeof(rsn), reason, "_-");
    snprintf(out, cap,
             "SCREEN type=screen fb_ready=%d dashboard_ready=%d "
             "heartbeat=%llu uptime_s=%u wdt_pings=%u last_stage=%s "
             "last_errno=%d usb_phy=%s mtu3=%s udc=%s gadget=%s "
             "configured=%d host_connected=%d tx=%llu rx=%llu reason=%s\n",
             fb_ready, dashboard_ready,
             (unsigned long long)g_heartbeat_seq, system_uptime_s(),
             wdt_pings, stage, last_errno, usb_phy, mtu3, udc, gadget,
             configured, host_connected ? 1 : 0, g_tx_bytes, g_rx_bytes, rsn);
}

static void send_screen_frame(const char *reason)
{
    char line[1024];

    if (g_acm_fd < 0)
        return;
    build_screen_line(line, sizeof(line), reason);
    acm_proto_send(line, strlen(line), 1800);
}

static void send_heartbeat_frame(void)
{
    char line[1024], ufs[40], ufsdrv[64], wdt[40], wdtid[40], wdtto[16];
    char wdtleft[16], wdtka[24], drm[24], drmd[64], drmc[24];
    char vs1[16], vs2[16], vcore[16], touch[16], touchdrv[48];
    char state[96] = "unavailable";
    unsigned errors = 0, warnings = 0;
    int n;

    if (g_acm_fd < 0)
        return;
    copy_str(vs1, sizeof(vs1), "unknown");
    copy_str(vs2, sizeof(vs2), "unknown");
    copy_str(vcore, sizeof(vcore), "unknown");
    copy_str(touch, sizeof(touch), "unknown");
    copy_str(touchdrv, sizeof(touchdrv), "none");
    snapshot_regulator_rails(vs1, sizeof(vs1), vs2, sizeof(vs2),
                             vcore, sizeof(vcore));
    snapshot_touch(touch, sizeof(touch), touchdrv, sizeof(touchdrv));
    if (g_bound) {
        if (read_text(PF("/sys/class/udc/%s/state", g_bound_udc),
                      state, sizeof(state)) < 0)
            copy_str(state, sizeof(state), "unreadable");
    }
    snapshot_ufs(ufs, sizeof(ufs), ufsdrv, sizeof(ufsdrv));
    snapshot_watchdog(wdt, sizeof(wdt), wdtid, sizeof(wdtid), wdtto,
                      sizeof(wdtto), wdtleft, sizeof(wdtleft), wdtka,
                      sizeof(wdtka));
    snapshot_drm(drm, sizeof(drm), drmd, sizeof(drmd), drmc, sizeof(drmc));
    count_events(&errors, &warnings);
    n = snprintf(line, sizeof(line),
                 "HEARTBEAT proto=%d seq=%llu uptime_ms=%llu boot_stage=%s "
                 "usb=%s udc_state=%s ufs=%s watchdog=%s drm=%s log_seq=%llu "
                 "log_dropped=%llu host_seen=%d errors=%u warnings=%u "
                 "vs1=%s vs2=%s vcore=%s touch=%s touch_driver=%s\n",
                 g_wire_proto, (unsigned long long)++g_heartbeat_seq,
                 (unsigned long long)elapsed_ms(), g_boot_stage,
                 g_bound ? (strcmp(state, "configured") == 0 ? "configured" :
                            "bound") : "unbound",
                 g_bound ? state : "n/a", ufs, wdt, drm,
                 (unsigned long long)g_log_seq,
                 (unsigned long long)g_log_dropped, g_host_seen ? 1 : 0,
                 errors, warnings, vs1, vs2, vcore, touch, touchdrv);
    if (n > 0)
        acm_proto_send(line, (size_t)n, 1200);
}

static void acm_send_end(const char *reason, const char *action)
{
    char line[384];
    unsigned errors = 0, warnings = 0;
    int n;

    if (g_acm_fd < 0)
        return;
    count_events(&errors, &warnings);
    n = snprintf(line, sizeof(line),
                 "END proto=%d reason=%s action=%s uptime_ms=%llu boot_stage=%s "
                 "errors=%u warnings=%u log_seq=%llu log_dropped=%llu\n",
                 g_wire_proto, reason, action,
                 (unsigned long long)elapsed_ms(), g_boot_stage, errors,
                 warnings, (unsigned long long)g_log_seq,
                 (unsigned long long)g_log_dropped);
    if (n > 0)
        acm_proto_send(line, (size_t)n, 1800);
}


/*
 * Bounded pagination for read-only text commands (REGULATOR, BATTERY, ...).
 *
 * The legacy encoder copied at most 1499 bytes of proc/debugfs text into one
 * physical line, so a full regulator_summary was silently cut.  Outputs that
 * fit one chunk are still emitted as the exact legacy single frame.  Longer
 * outputs are split into numbered chunks; each chunk stays a self-contained
 * <TYPE> frame with chunks=<N> chunk=<i> (zero based) so a reader can
 * reassemble it, and the total is capped at TEXT_CMD_MAX_CHUNKS chunks.
 * proto3 wraps every chunk in its own B3 envelope; nothing protocol-specific
 * changes in the B3 writer.
 */
#define TEXT_CMD_CHUNK 1000u
#define TEXT_CMD_MAX_CHUNKS 16u
#define TEXT_CMD_BUF (TEXT_CMD_CHUNK * TEXT_CMD_MAX_CHUNKS + 128u)

static void send_text_command(const char *type, const char *path,
                              const char *reason)
{
    static char buf[TEXT_CMD_BUF], clean[TEXT_CMD_BUF];
    char line[2048];
    int n = read_text(path, buf, sizeof(buf));
    int present = n >= 0;
    size_t i, j = 0;
    int fn;

    if (n < 0)
        n = 0;
    for (i = 0; i < (size_t)n && j + 1u < sizeof(clean); i++) {
        unsigned char c = (unsigned char)buf[i];
        if (c == '\r' || c == '\n' || c == '\t')
            c = ' ';
        if (c >= 32 && c < 127)
            clean[j++] = (char)c;
    }
    clean[j] = '\0';
    if (j <= TEXT_CMD_CHUNK) {
        fn = snprintf(line, sizeof(line),
                      "%s proto=%d readonly=1 reason=%s source=%s present=%d "
                      "len=%d text=%s\n",
                      type, g_wire_proto, reason, path, present, n,
                      j ? clean : "unavailable");
        if (fn > 0) {
            if ((size_t)fn >= sizeof(line))
                fn = (int)sizeof(line) - 1;
            acm_proto_send(line, (size_t)fn, 1800);
        }
        return;
    }
    {
        size_t total = j, chunks = (total + TEXT_CMD_CHUNK - 1u) / TEXT_CMD_CHUNK;
        size_t c;
        int truncated = 0;

        if (chunks > TEXT_CMD_MAX_CHUNKS) {
            chunks = TEXT_CMD_MAX_CHUNKS;
            total = chunks * TEXT_CMD_CHUNK;
            truncated = 1;
        }
        for (c = 0; c < chunks; c++) {
            size_t off = c * TEXT_CMD_CHUNK;
            size_t take = total - off;

            if (take > TEXT_CMD_CHUNK)
                take = TEXT_CMD_CHUNK;
            fn = snprintf(line, sizeof(line),
                          "%s proto=%d readonly=1 reason=%s source=%s present=%d "
                          "len=%d chunks=%lu chunk=%lu total_chars=%lu truncated=%d "
                          "text=%.*s\n",
                          type, g_wire_proto, reason, path, present, n,
                          (unsigned long)chunks, (unsigned long)c,
                          (unsigned long)total, truncated, (int)take, clean + off);
            if (fn > 0) {
                if ((size_t)fn >= sizeof(line))
                    fn = (int)sizeof(line) - 1;
                acm_proto_send(line, (size_t)fn, 1800);
            }
        }
    }
}


/* Read-only streaming export of /proc/begonia_android_diag over the same
 * CDC ACM diagnostic console.  Each kernel proc line is emitted as its own
 * frame so a 1500-byte command buffer cannot truncate the snapshot/history. */
static void send_proc_lines(const char *type, const char *path)
{
    char buf[256], line[900], out[1400];
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    unsigned long lines = 0, bytes = 0;
    int saved = 0;
    size_t used = 0;

    if (fd < 0) {
        snprintf(out, sizeof(out),
                 "%s proto=%d readonly=1 source=%s present=0 errno=%d\n",
                 type, g_wire_proto, path, errno);
        acm_proto_send(out, strlen(out), 1200);
        return;
    }
    snprintf(out, sizeof(out),
             "%s proto=%d readonly=1 source=%s present=1 stream=1\n",
             type, g_wire_proto, path);
    acm_proto_send(out, strlen(out), 1200);
    for (;;) {
        ssize_t n = read(fd, buf, sizeof(buf));
        ssize_t i;
        if (n < 0) {
            if (errno == EINTR)
                continue;
            saved = errno;
            break;
        }
        if (n == 0)
            break;
        bytes += (unsigned long)n;
        for (i = 0; i < n; i++) {
            unsigned char c = (unsigned char)buf[i];
            if (c == 0 || c == '\r' || c == '\n') {
                if (used) {
                    line[used] = 0;
                    snprintf(out, sizeof(out),
                             "%s_LINE proto=%d readonly=1 seq=%lu text=%s\n",
                             type, g_wire_proto, lines, line);
                    acm_proto_send(out, strlen(out), 1200);
                    lines++;
                    used = 0;
                }
                continue;
            }
            if (c < 32 || c > 126)
                c = '?';
            if (used + 1 >= sizeof(line)) {
                line[used] = 0;
                snprintf(out, sizeof(out),
                         "%s_PART proto=%d readonly=1 seq=%lu text=%s\n",
                         type, g_wire_proto, lines, line);
                acm_proto_send(out, strlen(out), 1200);
                used = 0;
            }
            line[used++] = (char)c;
        }
    }
    if (used) {
        line[used] = 0;
        snprintf(out, sizeof(out),
                 "%s_LINE proto=%d readonly=1 seq=%lu text=%s\n",
                 type, g_wire_proto, lines, line);
        acm_proto_send(out, strlen(out), 1200);
        lines++;
    }
    close(fd);
    snprintf(out, sizeof(out),
             "%s_END proto=%d readonly=1 lines=%lu bytes=%lu errno=%d\n",
             type, g_wire_proto, lines, bytes, saved);
    acm_proto_send(out, strlen(out), 1200);
}

/*
 * P3-C.29 lossless, bounded detail transport.  The old TEXT_CMD exporter
 * sanitizes and truncates, so it cannot carry the full regulator/touch
 * snapshots.  These exports keep raw bytes in base64 chunks with independent
 * CRCs, and add literal, percent-encoded field extraction.  v2 sends these
 * lines directly; v3 wraps each one in the existing B3 envelope.
 */
#define DETAIL_RAW_CAP (256u * 1024u)
#define DETAIL_CHUNK_SIZE 2048u
#define DETAIL_TOKEN_CAP 512u
#define DETAIL_REC_MAX 6000u
#define DETAIL_TEXT_CAP (DETAIL_REC_MAX - 1u)

static unsigned char g_detail_raw[DETAIL_RAW_CAP + 1u];
static char g_detail_rec[DETAIL_REC_MAX + 1u];
static uint32_t g_detail_xfer;

struct detail_capture {
    char requested[PATH_MAX];
    char source[PATH_MAX];
    int present;
    int err;
    int fallback_used;
    int truncated;
    int complete;
    size_t len;
    uint32_t crc;
    uint64_t started_ms;
    uint64_t ended_ms;
    const char *validity;
};

struct detail_tx {
    const char *cmd;
    int proto;
    unsigned xfer;
    unsigned long seq;
    unsigned long records;
    unsigned long skipped;
    int failed;
};

static int detail_send_line(const char *line, size_t len)
{
    ssize_t wr = acm_write_all(line, len, 1800);

    if (wr < 0) {
        acm_note_failure((int)-wr);
        return 0;
    }
    return 1;
}

static int detail_open_readonly(const char *path)
{
    int fd;

    do {
        fd = open(path, O_RDONLY | O_CLOEXEC);
    } while (fd < 0 && errno == EINTR);
    return fd;
}

static void detail_read_capture(const char *requested, const char *fallback,
                                struct detail_capture *out)
{
    const char *opened = requested;
    size_t total = 0;
    int saved = 0;
    int fd;

    memset(out, 0, sizeof(*out));
    snprintf(out->requested, sizeof(out->requested), "%s", requested);
    out->started_ms = mono_ms();
    fd = detail_open_readonly(requested);
    if (fd < 0 && fallback && errno == ENOENT) {
        opened = fallback;
        out->fallback_used = 1;
        fd = detail_open_readonly(fallback);
    }
    if (fd < 0) {
        saved = errno;
        snprintf(out->source, sizeof(out->source), "%s", opened);
        out->ended_ms = mono_ms();
        out->err = -saved;
        out->validity = "ABSENT";
        return;
    }
    out->present = 1;
    snprintf(out->source, sizeof(out->source), "%s", opened);
    for (;;) {
        ssize_t n = read(fd, g_detail_raw + total,
                         (size_t)(DETAIL_RAW_CAP + 1u) - total);

        if (n < 0) {
            if (errno == EINTR)
                continue;
            saved = errno;
            break;
        }
        if (n == 0)
            break;
        total += (size_t)n;
        if (total > DETAIL_RAW_CAP)
            break;
    }
    close(fd);
    out->ended_ms = mono_ms();
    if (saved) {
        out->len = total > DETAIL_RAW_CAP ? DETAIL_RAW_CAP : total;
        out->err = -saved;
        out->validity = "READ_ERROR";
    } else if (total > DETAIL_RAW_CAP) {
        out->len = DETAIL_RAW_CAP;
        out->truncated = 1;
        out->validity = "TRUNCATED";
    } else {
        out->len = total;
        out->complete = 1;
        out->validity = total ? "VALID" : "EMPTY";
    }
    out->crc = b3_crc32(g_detail_raw, out->len);
}

static int detail_unreserved(unsigned char c)
{
    return (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') ||
           (c >= '0' && c <= '9') || c == '-' || c == '.' || c == '_' ||
           c == '~';
}

static int detail_pct_append(char *dst, size_t cap, size_t *used,
                             const unsigned char *src, size_t n)
{
    static const char hex[] = "0123456789ABCDEF";
    size_t i;

    for (i = 0; i < n; i++) {
        unsigned char c = src[i];

        if (detail_unreserved(c)) {
            if (*used + 1u > cap)
                return 0;
            dst[(*used)++] = (char)c;
        } else {
            if (*used + 3u > cap)
                return 0;
            dst[(*used)++] = '%';
            dst[(*used)++] = hex[c >> 4];
            dst[(*used)++] = hex[c & 15u];
        }
    }
    return 1;
}

static int detail_append_pct_field(char *dst, size_t *used, const char *label,
                                   const unsigned char *src, size_t n)
{
    size_t ll = strlen(label);

    if (*used + ll > DETAIL_TEXT_CAP)
        return 0;
    memcpy(dst + *used, label, ll);
    *used += ll;
    return detail_pct_append(dst, DETAIL_TEXT_CAP, used, src, n);
}

static int detail_lit_ieq(const unsigned char *v, size_t n, const char *lit)
{
    size_t i, ll = strlen(lit);

    if (n != ll)
        return 0;
    for (i = 0; i < n; i++) {
        if (tolower((unsigned char)v[i]) != tolower((unsigned char)lit[i]))
            return 0;
    }
    return 1;
}

static const char *detail_availability(const unsigned char *v, size_t n)
{
    if (n == 0)
        return "EMPTY";
    if (detail_lit_ieq(v, n, "UNKNOWN") || (n > 8 && n < 8u + 16u &&
        strncasecmp((const char *)v, "UNKNOWN:", 8) == 0))
        return "UNKNOWN";
    if (detail_lit_ieq(v, n, "UNAVAILABLE"))
        return "UNAVAILABLE";
    if (detail_lit_ieq(v, n, "NOT_ENABLED"))
        return "NOT_ENABLED";
    if (detail_lit_ieq(v, n, "NOT_READ"))
        return "NOT_READ";
    return "AVAILABLE";
}

static int detail_key_ok(const unsigned char *p, size_t n)
{
    size_t i;

    if (!n || n > 64u)
        return 0;
    for (i = 0; i < n; i++) {
        unsigned char c = p[i];

        if (!((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') ||
              (c >= '0' && c <= '9') || c == '_' || c == '-' || c == '.'))
            return 0;
    }
    return 1;
}

static void detail_emit_record(struct detail_tx *tx, size_t len)
{
    if (tx->failed)
        return;
    if (!detail_send_line(g_detail_rec, len)) {
        tx->failed = 1;
        return;
    }
    tx->seq++;
    tx->records++;
    /* Bound regulator KV bursts without removing decoded records. Limit
     * deliberate delay to 512 ms per command, even on oversized input. */
    if (tx->proto == 3 && tx->records <= 2048 && !(tx->records % 8) &&
        !strcmp(tx->cmd, "REGULATOR_DETAIL"))
        usleep(2000);
}

static void detail_emit_kv(struct detail_tx *tx, size_t line, size_t offset,
                           const unsigned char *key, size_t kn,
                           const unsigned char *val, size_t vn)
{
    const char *avail = detail_availability(val, vn);
    size_t used, rem;
    int fn, an;

    fn = snprintf(g_detail_rec, sizeof(g_detail_rec),
                  "%s_DECODED proto=%d readonly=1 xfer=%u seq=%lu kind=KV "
                  "line=%zu offset=%zu key=",
                  tx->cmd, tx->proto, tx->xfer, tx->seq, line, offset);
    if (fn <= 0 || (size_t)fn >= DETAIL_REC_MAX) {
        tx->skipped++;
        return;
    }
    used = (size_t)fn;
    if (!detail_pct_append(g_detail_rec, DETAIL_TEXT_CAP, &used, key, kn) ||
        !detail_append_pct_field(g_detail_rec, &used, " value=", val, vn)) {
        tx->skipped++;
        return;
    }
    rem = DETAIL_TEXT_CAP - used;
    an = snprintf(g_detail_rec + used, rem + 1u, " availability=%s", avail);
    if (an <= 0 || (size_t)an > rem) {
        tx->skipped++;
        return;
    }
    used += (size_t)an;
    g_detail_rec[used++] = '\n';
    g_detail_rec[used] = '\0';
    detail_emit_record(tx, used);
}

/* One explicit, lossless ladder record per real T00..T17 line. */
static int detail_emit_ladder(struct detail_tx *tx, size_t line, size_t offset,
                              const unsigned char *p, size_t n)
{
    struct { const unsigned char *p; size_t n; } fields[6];
    static const char *const names[6] = {
        "status", "errno", "at_ns", "first_ns", "reason", NULL
    };
    char stage[4] = { 'T', 0, 0, 0 };
    const unsigned char *namep = NULL;
    size_t namen = 0, q;
    int got = 0, i, fn, tab = 0;
    size_t used;

    if (n < 11u || memcmp(p, "ladder T", 8) != 0 ||
        p[8] < '0' || p[8] > '9' || p[9] < '0' || p[9] > '9' ||
        p[10] != ':' || (p[8] == '1' && p[9] > '7') || p[8] > '1')
        return 0;
    stage[1] = (char)p[8];
    stage[2] = (char)p[9];
    memset(fields, 0, sizeof(fields));
    q = 11u;
    while (q < n) {
        size_t st, eq;
        const unsigned char *e;

        while (q < n && isspace((unsigned char)p[q]))
            q++;
        if (q >= n)
            break;
        st = q;
        while (q < n && !isspace((unsigned char)p[q]))
            q++;
        e = memchr(p + st, '=', q - st);
        if (!e) {
            if (!namep) {
                namep = p + st;
                namen = q - st;
            }
            continue;
        }
        eq = (size_t)(e - p);
        for (i = 0; i < 5; i++) {
            size_t kl = strlen(names[i]);

            if (eq - st == kl && memcmp(p + st, names[i], kl) == 0) {
                fields[i].p = p + eq + 1u;
                fields[i].n = q - eq - 1u;
                got |= 1 << i;
            }
        }
    }
    if (!namep || got != 0x1f)
        return 0;
    fn = snprintf(g_detail_rec, sizeof(g_detail_rec),
                  "%s_DECODED proto=%d readonly=1 xfer=%u seq=%lu "
                  "kind=LADDER_STEP line=%zu offset=%zu stage=%s",
                  tx->cmd, tx->proto, tx->xfer, tx->seq, line, offset, stage);
    if (fn <= 0 || (size_t)fn >= DETAIL_REC_MAX) {
        tx->skipped++;
        return 1;
    }
    used = (size_t)fn;
    tab = detail_append_pct_field(g_detail_rec, &used, " name=", namep,
                                  namen);
    for (i = 0; tab && i < 5; i++)
        tab = detail_append_pct_field(g_detail_rec, &used,
                                      i == 0 ? " status=" : i == 1 ? " errno=" :
                                      i == 2 ? " at_ns=" : i == 3 ? " first_ns=" :
                                      " reason=", fields[i].p, fields[i].n);
    if (!tab) {
        tx->skipped++;
        return 1;
    }
    g_detail_rec[used++] = '\n';
    g_detail_rec[used] = '\0';
    detail_emit_record(tx, used);
    return 1;
}

static void detail_decode_kv(struct detail_tx *tx,
                             const unsigned char *raw, size_t len, int touch)
{
    size_t pos = 0, line = 1;

    while (pos < len && !tx->failed) {
        size_t end = pos, q;

        while (end < len && raw[end] != '\n')
            end++;
        if (!(touch && detail_emit_ladder(tx, line, pos, raw + pos, end - pos))) {
            q = pos;
            while (q < end && !tx->failed) {
                size_t st, toklen, kl, vl, eqoff;
                const unsigned char *eq;

                while (q < end && isspace((unsigned char)raw[q]))
                    q++;
                if (q >= end)
                    break;
                st = q;
                while (q < end && !isspace((unsigned char)raw[q]))
                    q++;
                toklen = q - st;
                eq = memchr(raw + st, '=', toklen);
                if (!eq || eq == raw + st)
                    continue;
                eqoff = (size_t)(eq - raw);
                kl = eqoff - st;
                vl = q - eqoff - 1u;
                if (!detail_key_ok(raw + st, kl) ||
                    toklen > DETAIL_TOKEN_CAP) {
                    tx->skipped++;
                    continue;
                }
                detail_emit_kv(tx, line, st, raw + st, kl, eq + 1, vl);
            }
        }
        pos = end < len ? end + 1u : len;
        line++;
    }
}

static void detail_decode_tabs(struct detail_tx *tx,
                               const unsigned char *raw, size_t len)
{
    size_t pos = 0, line = 1;

    while (pos < len && !tx->failed) {
        size_t end = pos, q, tabs = 0, cells, used, c;
        int fn, ok = 1;

        while (end < len && raw[end] != '\n') {
            if (raw[end] == '\t')
                tabs++;
            end++;
        }
        if (!tabs) {
            pos = end < len ? end + 1u : len;
            line++;
            continue;
        }
        cells = tabs + 1u;
        fn = snprintf(g_detail_rec, sizeof(g_detail_rec),
                      "%s_DECODED proto=%d readonly=1 xfer=%u seq=%lu "
                      "kind=TAB line=%zu offset=%zu cells=%lu",
                      tx->cmd, tx->proto, tx->xfer, tx->seq, line, pos,
                      (unsigned long)cells);
        if (fn <= 0 || (size_t)fn >= DETAIL_REC_MAX) {
            tx->skipped++;
            pos = end < len ? end + 1u : len;
            line++;
            continue;
        }
        used = (size_t)fn;
        q = pos;
        for (c = 0; c < cells && ok; c++) {
            size_t cs = q, ce;
            char label[40];
            int ln;

            while (q < end && raw[q] != '\t')
                q++;
            ce = q;
            if (q < end)
                q++;
            ln = snprintf(label, sizeof(label), " cell%lu=", (unsigned long)c);
            if (ln <= 0 || (size_t)ln >= sizeof(label))
                ok = 0;
            else
                ok = detail_append_pct_field(g_detail_rec, &used, label,
                                             raw + cs, ce - cs);
        }
        if (!ok) {
            tx->skipped++;
        } else {
            g_detail_rec[used++] = '\n';
            g_detail_rec[used] = '\0';
            detail_emit_record(tx, used);
        }
        pos = end < len ? end + 1u : len;
        line++;
    }
}

static void send_detail_command(const char *cmd, const char *requested,
                                const char *fallback)
{
    struct detail_capture cap;
    struct detail_tx tx;
    char b64[4096], *line = g_detail_rec;
    size_t chunks, seq, off;
    unsigned long chunks_sent = 0;
    int complete, fn;

    detail_read_capture(requested, fallback, &cap);
    g_detail_xfer++;
    if (g_detail_xfer == 0)
        g_detail_xfer++;
    tx.cmd = cmd;
    tx.proto = g_wire_proto;
    tx.xfer = g_detail_xfer;
    tx.seq = 0;
    tx.records = 0;
    tx.skipped = 0;
    tx.failed = 0;
    chunks = (cap.len + DETAIL_CHUNK_SIZE - 1u) / DETAIL_CHUNK_SIZE;

    fn = snprintf(line, sizeof(g_detail_rec),
                  "%s_META proto=%d readonly=1 xfer=%u source=%s requested=%s "
                  "fallback_used=%d present=%d errno=%d started_ms=%llu "
                  "ended_ms=%llu timestamp_unit=ms timestamp_clock=CLOCK_MONOTONIC "
                  "validity=%s capture_complete=%d truncated=%d total_len=%lu "
                  "total_crc32=%08x chunks=%lu chunk_size=%u encoding=base64 "
                  "decoded_encoding=percent\n",
                  cmd, g_wire_proto, tx.xfer, cap.source, cap.requested,
                  cap.fallback_used, cap.present, cap.err,
                  (unsigned long long)cap.started_ms,
                  (unsigned long long)cap.ended_ms, cap.validity, cap.complete,
                  cap.truncated, (unsigned long)cap.len,
                  (unsigned)cap.crc, (unsigned long)chunks,
                  (unsigned)DETAIL_CHUNK_SIZE);
    if (fn <= 0 || (size_t)fn >= sizeof(g_detail_rec) ||
        !detail_send_line(line, (size_t)fn))
        return;

    for (seq = 0; seq < chunks && !tx.failed; seq++) {
        size_t clen, bn;
        uint32_t ccrc;

        off = seq * DETAIL_CHUNK_SIZE;
        clen = cap.len - off;
        if (clen > DETAIL_CHUNK_SIZE)
            clen = DETAIL_CHUNK_SIZE;
        bn = b3_b64_encode(g_detail_raw + off, clen, b64);
        b64[bn] = '\0';
        ccrc = b3_crc32(g_detail_raw + off, clen);
        fn = snprintf(line, sizeof(g_detail_rec),
                      "%s_CHUNK proto=%d readonly=1 xfer=%u seq=%lu count=%lu "
                      "offset=%lu len=%lu crc32=%08x total_len=%lu "
                      "total_crc32=%08x encoding=base64 data=%s\n",
                      cmd, g_wire_proto, tx.xfer, (unsigned long)seq,
                      (unsigned long)chunks, (unsigned long)off,
                      (unsigned long)clen, (unsigned)ccrc,
                      (unsigned long)cap.len, (unsigned)cap.crc, b64);
        if (fn <= 0 || (size_t)fn >= sizeof(g_detail_rec) ||
            !detail_send_line(line, (size_t)fn)) {
            tx.failed = 1;
            break;
        }
        chunks_sent++;
    }

    if (!tx.failed) {
        if (strcmp(cmd, "ANDROID_OBS") == 0)
            detail_decode_tabs(&tx, g_detail_raw, cap.len);
        else
            detail_decode_kv(&tx, g_detail_raw, cap.len,
                             strcmp(cmd, "TOUCH_DETAIL") == 0);
    }
    complete = cap.complete && !tx.failed && chunks_sent == chunks;
    fn = snprintf(line, sizeof(g_detail_rec),
                  "%s_END proto=%d readonly=1 xfer=%u source=%s present=%d "
                  "errno=%d started_ms=%llu ended_ms=%llu validity=%s "
                  "capture_complete=%d complete=%d truncated=%d chunks=%lu "
                  "chunks_sent=%lu total_len=%lu total_crc32=%08x chunk_size=%u "
                  "encoding=base64 decoded_records=%lu decoded_skipped=%lu\n",
                  cmd, g_wire_proto, tx.xfer, cap.source, cap.present, cap.err,
                  (unsigned long long)cap.started_ms,
                  (unsigned long long)cap.ended_ms, cap.validity,
                  cap.complete, complete, cap.truncated,
                  (unsigned long)chunks, chunks_sent,
                  (unsigned long)cap.len, (unsigned)cap.crc,
                  (unsigned)DETAIL_CHUNK_SIZE, tx.records, tx.skipped);
    if (fn > 0 && (size_t)fn < sizeof(g_detail_rec))
        (void)detail_send_line(line, (size_t)fn);
}

static bool acm_tagged_hello(const char *line, size_t len, char reason[48])
{
#ifdef BEGONIA_ACM_CHALLENGE_FIRST
    if (g_wire_proto != 3 || len != 38 || memcmp(line, "HELLO ", 6))
        return false;
    for (size_t i = 6; i < len; ++i)
        if (!(line[i] >= '0' && line[i] <= '9') &&
            !(line[i] >= 'a' && line[i] <= 'f'))
            return false;
    memcpy(reason, "cmd_hello_", 10);
    memcpy(reason + 10, line + 6, 32);
    reason[42] = '\0';
    return true;
#else
    (void)line; (void)len; (void)reason;
    return false;
#endif
}

static void handle_host_line(char *line)
{
    size_t n;
    char out[1536];
    char reason[48];

    if (acm_tagged_hello(line, strlen(line), reason)) {
        acm_send_hello(reason);
        return;
    }

    while (*line == ' ' || *line == '\t')
        line++;
    n = strlen(line);
    while (n > 0 && (line[n - 1] == ' ' || line[n - 1] == '\t'))
        line[--n] = '\0';
    if (n == 0)
        return;
    if (strcasecmp(line, "PING") == 0) {
        snprintf(out, sizeof(out), "PONG uptime_ms=%llu host_cmds=%u\n",
                 (unsigned long long)elapsed_ms(), g_host_cmds);
        acm_proto_send(out, strlen(out), 800);
    } else if (strcasecmp(line, "STATUS") == 0) {
        send_status_frame("cmd_status");
    } else if (strcasecmp(line, "SCREEN") == 0) {
        send_screen_frame("cmd_screen");
    } else if (strcasecmp(line, "UPTIME") == 0) {
        snprintf(out, sizeof(out),
                 "UPTIME proto=%d uptime_ms=%llu system_uptime_s=%u\n",
                 g_wire_proto, (unsigned long long)elapsed_ms(),
                 system_uptime_s());
        acm_proto_send(out, strlen(out), 800);
    } else if (strcasecmp(line, "HEARTBEAT") == 0) {
        send_heartbeat_frame();
    } else if (strcasecmp(line, "KERNEL_LOG") == 0) {
        acm_replay_ring("cmd_kernel_log");
    } else if (strcasecmp(line, "BOOT_STAGE") == 0) {
        send_text_command("BOOT_STAGE", P("/proc/begonia_boot_state"), "cmd");
    } else if (strcasecmp(line, "WATCHDOG") == 0) {
        char wdt[64], wdtid[64], wdtto[24], wdtleft[24], wdtka[40];
        snapshot_watchdog(wdt, sizeof(wdt), wdtid, sizeof(wdtid), wdtto,
                          sizeof(wdtto), wdtleft, sizeof(wdtleft), wdtka,
                          sizeof(wdtka));
        snprintf(out, sizeof(out),
                 "WATCHDOG proto=%d readonly=1 state=%s identity=%s "
                 "timeout=%s timeleft=%s keepalive=%s\n",
                 g_wire_proto, wdt, wdtid, wdtto, wdtleft, wdtka);
        acm_proto_send(out, strlen(out), 800);
    } else if (strcasecmp(line, "REGULATOR") == 0) {
        char vs1[16], vs2[16], vcore[16];

        if (snapshot_regulator_rails(vs1, sizeof(vs1), vs2, sizeof(vs2),
                                     vcore, sizeof(vcore)))
            send_text_command("REGULATOR", P("/proc/begonia_regulator_diag"),
                              "cmd");
        else
            send_text_command("REGULATOR",
                              P("/sys/kernel/debug/regulator/regulator_summary"),
                              "cmd");
    } else if (strcasecmp(line, "BATTERY") == 0) {
        send_text_command("BATTERY",
                          P("/sys/class/power_supply/battery/uevent"), "cmd");
    } else if (strcasecmp(line, "THERMAL") == 0) {
        send_text_command("THERMAL",
                          P("/sys/class/thermal/thermal_zone0/temp"), "cmd");
    } else if (strcasecmp(line, "UFS") == 0) {
        char ufs[64], ufsdrv[64];
        snapshot_ufs(ufs, sizeof(ufs), ufsdrv, sizeof(ufsdrv));
        snprintf(out, sizeof(out),
                 "UFS proto=%d readonly=1 state=%s driver=%s\n",
                 g_wire_proto, ufs, ufsdrv);
        acm_proto_send(out, strlen(out), 800);
    } else if (strcasecmp(line, "USB") == 0) {
        char st[1400];
        build_status_line(st, sizeof(st), "cmd_usb");
        if (strncmp(st, "STATUS ", 7) == 0)
            snprintf(out, sizeof(out), "USB %s", st + 7);
        else
            snprintf(out, sizeof(out), "%s", st);
        acm_proto_send(out, strlen(out), 1800);
    } else if (strcasecmp(line, "RTC") == 0) {
        send_text_command("RTC", P("/sys/class/rtc/rtc0/since_epoch"), "cmd");
    } else if (strcasecmp(line, "TOUCH") == 0) {
        send_text_command("TOUCH", P("/proc/begonia_touch_diag"), "cmd");
    } else if (strcasecmp(line, "DRIVER_STATUS") == 0) {
        send_text_command("DRIVER_STATUS", P("/proc/begonia_wakeup_diag"),
                          "cmd");
    } else if (strcasecmp(line, "REBOOT_REASON") == 0) {
        send_text_command("REBOOT_REASON", P("/proc/begonia_boot_state"),
                          "cmd");
    } else if (strcasecmp(line, "ANDROID") == 0) {
        send_proc_lines("ANDROID", P("/proc/begonia_android_diag"));
    } else if (strcasecmp(line, "WDT_DETAIL") == 0) {
        send_detail_command("WDT_DETAIL", P("/proc/begonia_wdt_diag"), NULL);
    } else if (strcasecmp(line, "REGULATOR_DETAIL") == 0) {
        send_detail_command("REGULATOR_DETAIL",
                            P("/proc/begonia_regulator_diag"),
                            P("/sys/kernel/debug/regulator/regulator_summary"));
    } else if (strcasecmp(line, "BATTERY_DETAIL") == 0) {
        send_detail_command("BATTERY_DETAIL",
                            P("/sys/kernel/begonia_power/battery_diag"), NULL);
    } else if (strcasecmp(line, "MT6360") == 0) {
        send_detail_command("MT6360", P("/proc/begonia_mt6360_diag"), NULL);
    } else if (strcasecmp(line, "VBIF") == 0) {
        send_detail_command("VBIF",
                            P("/sys/kernel/begonia_power/battery_diag"), NULL);
    } else if (strcasecmp(line, "TOUCH_DETAIL") == 0) {
        send_detail_command("TOUCH_DETAIL", P("/proc/begonia_touch_diag"), NULL);
    } else if (strcasecmp(line, "ANDROID_OBS") == 0) {
        send_detail_command("ANDROID_OBS", P("/proc/begonia_android_obs"), NULL);
    } else if (strcasecmp(line, "DETAIL_COMMANDS") == 0) {
        snprintf(out, sizeof(out),
                 "DETAIL_COMMANDS proto=%d readonly=1 commands=WDT_DETAIL,"
                 "REGULATOR_DETAIL,BATTERY_DETAIL,MT6360,VBIF,TOUCH_DETAIL,"
                 "ANDROID_OBS encoding=base64 crc32=ISO-HDLC-hd chunk_size=2048\n",
                 g_wire_proto);
        acm_proto_send(out, strlen(out), 800);
    } else if (strcasecmp(line, "ERROR") == 0) {
        unsigned errors = 0, warnings = 0;
        count_events(&errors, &warnings);
        snprintf(out, sizeof(out),
                 "ERROR proto=%d readonly=1 errors=%u warnings=%u bad_cmds=%u\n",
                 g_wire_proto, errors, warnings, g_bad_cmds);
        acm_proto_send(out, strlen(out), 800);
    } else if (strcasecmp(line, "SUMMARY") == 0) {
        unsigned errors = 0, warnings = 0;
        count_events(&errors, &warnings);
        snprintf(out, sizeof(out),
                 "SUMMARY proto=%d readonly=1 uptime_ms=%llu boot_stage=%s "
                 "errors=%u warnings=%u log_seq=%llu log_dropped=%llu "
                 "udc=%s acm=%s\n",
                 g_wire_proto, (unsigned long long)elapsed_ms(), g_boot_stage,
                 errors, warnings, (unsigned long long)g_log_seq,
                 (unsigned long long)g_log_dropped,
                 g_bound ? g_bound_udc : "none",
                 g_acm_fd >= 0 ? "open" : "closed");
        acm_proto_send(out, strlen(out), 1200);
    } else if (strcasecmp(line, "HELLO") == 0) {
        acm_send_hello("cmd_hello");
    } else if (strcasecmp(line, "VERSION") == 0) {
        snprintf(out, sizeof(out),
                 "VERSION proto=%d version=%s readonly=1\n", g_wire_proto,
                 g_wire_proto == 3 ? DIAG_VERSION_V3 : DIAG_VERSION);
        acm_proto_send(out, strlen(out), 800);
    } else if (strcasecmp(line, "LOGS") == 0) {
        acm_replay_ring("cmd_logs");
    } else if (strcasecmp(line, "HELP") == 0) {
        snprintf(out, sizeof(out),
                 "HELP proto=%d readonly=1 commands=PING,STATUS,SCREEN,HELLO,"
                 "VERSION,UPTIME,HEARTBEAT,KERNEL_LOG,BOOT_STAGE,WATCHDOG,"
                 "REGULATOR,BATTERY,THERMAL,UFS,USB,RTC,TOUCH,DRIVER_STATUS,"
                 "REBOOT_REASON,ANDROID,ERROR,SUMMARY,LOGS,REPORT,HELP\n",
                 g_wire_proto);
        acm_proto_send(out, strlen(out), 800);
    } else if (strcasecmp(line, "REPORT") == 0) {
        emit_full_diagnostics("host_request", true);
    } else {
        g_bad_cmds++;
        snprintf(out, sizeof(out),
                 "ERR code=UNSUPPORTED_COMMAND readonly=1 bad_cmds=%u\n",
                 g_bad_cmds);
        acm_proto_send(out, strlen(out), 800);
        if (g_bad_cmds <= 8)
            log_line("HOST_CMD_REJECTED readonly=1 reason=not_whitelisted");
    }
}

static void feed_host_bytes(const char *buf, size_t len)
{
    size_t i;

    /* Reject whole lines, including control characters and overflows.
     * No pre-HELLO byte may extend the host activity timer. */
    for (i = 0; g_wait_hello && i < len; i++) {
        unsigned char c = buf[i];

        if (c == '\r' || c == '\n') {
            char reason[48] = "cmd_hello";
            bool hello = !g_cmd_overflow &&
                         ((g_cmd_len == 5 && !memcmp(g_cmd_buf, "HELLO", 5)) ||
                          acm_tagged_hello(g_cmd_buf, g_cmd_len, reason));
            if (!hello && (g_cmd_len || g_cmd_overflow))
                g_bad_cmds++;
            g_cmd_len = 0;
            g_cmd_overflow = false;
            if (!hello)
                continue;
            g_wait_hello = false;
            g_host_cmds++;
            g_host_seen = true;
            g_last_host_rx_ms = mono_ms();
            acm_send_hello(reason);
            if (g_acm_fd < 0)
                return;
        } else if (c < 32 || c >= 127 || g_cmd_len >= 38) {
            g_cmd_overflow = true;
        } else {
            g_cmd_buf[g_cmd_len++] = c;
        }
    }
    if (g_wait_hello)
        return;
    buf += i;
    len -= i;
    if (g_host_timed_out) {
        g_host_timed_out = false;
        log_line("HOST_ACTIVITY_RESUMED inactivity_timeout_cleared=1");
    }
    g_host_seen = true;
    g_last_host_rx_ms = mono_ms();
    for (i = 0; i < len; i++) {
        char c = buf[i];

        if (c == '\r' || c == '\n') {
            if (g_cmd_overflow) {
                g_bad_cmds++;
                static const char overflow[] = "ERR code=LINE_TOO_LONG readonly=1\n";
                acm_proto_send(overflow, sizeof(overflow) - 1, 800);
                if (g_acm_fd < 0)
                    return;
            } else if (g_cmd_len > 0) {
                g_cmd_buf[g_cmd_len] = '\0';
                g_host_cmds++;
                handle_host_line(g_cmd_buf);
                if (g_acm_fd < 0)
                    return;
            }
            g_cmd_len = 0;
            g_cmd_overflow = false;
        } else if (g_cmd_len + 1u < sizeof(g_cmd_buf)) {
            if (c >= 32 && c < 127)
                g_cmd_buf[g_cmd_len++] = c;
#ifdef BEGONIA_ACM_CHALLENGE_FIRST
            else if (g_wire_proto == 3)
                g_cmd_overflow = true;
#endif
        } else {
            g_cmd_overflow = true;
        }
    }
}

static void acm_poll_input(void)
{
    char buf[128];

    if (g_acm_fd < 0)
        return;
#ifdef USBDIAG_SIM
    const char *hp = getenv("USBDIAG_SIM_HOSTIN");

    if (!hp || !*hp)
        return;
    if (g_sim_host_fd < 0)
        g_sim_host_fd = open(hp, O_RDONLY | O_CLOEXEC);
    if (g_sim_host_fd < 0)
        return;
    while (g_acm_fd >= 0) {
        ssize_t n = read(g_sim_host_fd, buf, sizeof(buf));

        if (n > 0) {
            g_rx_bytes += (unsigned long long)n;
            feed_host_bytes(buf, (size_t)n);
        } else if (n < 0 && errno == EINTR)
            continue;
        else
            break;
    }
#else
    /* Yield to the PID1 timer, child and recovery checks even if the
     * host never stops writing. Preserve partial commands across turns.
     * This bounds reads (including EINTR), not command execution time. */
    for (unsigned reads = 0; g_acm_fd >= 0 && reads < 4; reads++) {
        ssize_t n = read(g_acm_fd, buf, sizeof(buf));

        if (n > 0) {
            g_rx_bytes += (unsigned long long)n;
            feed_host_bytes(buf, (size_t)n);
        } else if (n < 0 && errno == EINTR)
            continue;
        else if (n < 0 && errno == EAGAIN)
            break;
        else {
            /* Nonblocking raw tty (VMIN=1): EOF is a hung-up fd, not
             * EAGAIN. Waiting for a HELLO on it would stall forever. */
            int e = n < 0 ? errno : 0;
            g_io = (struct acm_io_status){ .op = "read", .sys_errno = e,
                .cause = n < 0 ? "syscall" : "eof", .want = sizeof(buf) };
            acm_note_failure(e ? e : EPIPE);
            break;
        }
    }
#endif
}

static void unbind_gadget(const char *reason)
{
    char path[PATH_MAX], old[UDC_NAME_MAX];
    int r;

    if (!g_bound)
        return;
    copy_str(old, sizeof(old), g_bound_udc);
    if (g_acm_fd >= 0) {
        close(g_acm_fd);
        g_acm_fd = -1;
    }
    snprintf(path, sizeof(path), "%s%s/UDC", g_root, G1);
    /* Linux 5.15 configfs rejects zero copied bytes with EFAULT before
     * gadget_dev_desc_UDC_store; its explicit unbind token is "none". */
    r = write_attr_code(path, "none", "UDC_UNBIND", "UDC_UNBIND_FAILED");
    if (r == 0) {
        g_bound = false;
        g_bound_udc[0] = '\0';
        g_last_state[0] = '\0';
        copy_str(g_boot_stage, sizeof(g_boot_stage), "unbound");
        log_line("UDC_UNBOUND reason=%s udc=%s", reason, old);
#ifdef USBDIAG_SIM
        {
            char sp[PATH_MAX];
            int fd;

            snprintf(sp, sizeof(sp), "%s/sys/class/udc/%s/state", g_root, old);
            fd = open(sp, O_WRONLY | O_TRUNC);
            if (fd >= 0) {
                ssize_t wn = write(fd, "not-attached\n", 13);

                (void)wn;
                close(fd);
            }
        }
#endif
    } else {
        log_line("UDC_UNBIND_FAILED reason=%s udc=%s", reason, old);
    }
}

/* ------------------------------------------------------------------ */
/* Human- and machine-readable reports                                 */
/* ------------------------------------------------------------------ */

static void appf(char *buf, size_t cap, size_t *off, const char *fmt, ...)
{
    va_list ap;
    int n;

    if (*off >= cap - 1)
        return;
    va_start(ap, fmt);
    n = vsnprintf(buf + *off, cap - *off, fmt, ap);
    va_end(ap);
    if (n < 0)
        return;
    if ((size_t)n >= cap - *off)
        *off = cap - 1;
    else
        *off += (size_t)n;
}

static void append_dir_names(char *out, size_t cap, size_t *off,
                             const char *logical_rel, const char *title)
{
    char names[40][UDC_NAME_MAX];
    DIR *d = opendir(P(logical_rel));
    struct dirent *de;
    int n = 0, i;

    if (!d) {
        int e = errno;

        appf(out, cap, off, "%s: unavailable errno=%d(%s)\n",
             title, e, errno_name(e));
        return;
    }
    while ((de = readdir(d)) != NULL) {
        if (strcmp(de->d_name, ".") == 0 || strcmp(de->d_name, "..") == 0)
            continue;
        if (n < 40)
            copy_str(names[n++], UDC_NAME_MAX, de->d_name);
    }
    closedir(d);
    if (n > 1)
        qsort(names, (size_t)n, UDC_NAME_MAX, cmp_name128);
    appf(out, cap, off, "%s:", title);
    for (i = 0; i < n; i++) {
        if (i)
            appf(out, cap, off, ",");
        appf(out, cap, off, "%s", names[i]);
    }
    if (n == 0)
        appf(out, cap, off, "<empty>");
    appf(out, cap, off, "\n");
}

#define TREE_MAX_DEPTH 6
#define TREE_MAX_NAMES 48

static void append_cfgfs_tree(char *out, size_t cap, size_t *off,
                              const char *path, const char *rel,
                              unsigned depth, unsigned *nodes)
{
    char names[TREE_MAX_NAMES][UDC_NAME_MAX];
    DIR *d;
    struct dirent *de;
    int n = 0, i;

    if (depth > TREE_MAX_DEPTH || *nodes > 220)
        return;
    d = opendir(path);
    if (!d) {
        int e = errno;

        appf(out, cap, off, "CFGFS_ERROR path=%s errno=%d(%s)\n",
             rel[0] ? rel : "/", e, errno_name(e));
        return;
    }
    while ((de = readdir(d)) != NULL) {
        if (strcmp(de->d_name, ".") == 0 || strcmp(de->d_name, "..") == 0)
            continue;
        if (n >= TREE_MAX_NAMES) {
            appf(out, cap, off, "CFGFS_TRUNCATED path=%s\n", rel);
            break;
        }
        copy_str(names[n++], UDC_NAME_MAX, de->d_name);
    }
    closedir(d);
    if (n > 1)
        qsort(names, (size_t)n, UDC_NAME_MAX, cmp_name128);
    for (i = 0; i < n && *nodes <= 220; i++) {
        char child[PATH_MAX], crel[PATH_MAX], val[384];
        struct stat st;
        int r;

        if (!path_join(child, sizeof(child), path, names[i]) ||
            !path_join(crel, sizeof(crel), rel, names[i])) {
            appf(out, cap, off, "CFGFS_PATH_TOO_LONG parent=%s name=%s\n",
                 rel, names[i]);
            continue;
        }
        if (lstat(child, &st) != 0) {
            int e = errno;

            appf(out, cap, off, "CFGFS_ERROR path=%s errno=%d(%s)\n",
                 crel, e, errno_name(e));
            continue;
        }
        (*nodes)++;
        if (S_ISLNK(st.st_mode)) {
            r = read_link_text(child, val, sizeof(val));
            appf(out, cap, off, "CFGFS_LINK %s -> %s\n", crel,
                 r >= 0 ? val : "<unreadable>");
        } else if (S_ISDIR(st.st_mode)) {
            appf(out, cap, off, "CFGFS_DIR %s/\n", crel);
            append_cfgfs_tree(out, cap, off, child, crel, depth + 1, nodes);
        } else if (S_ISREG(st.st_mode)) {
            size_t j;

            r = read_text(child, val, sizeof(val));
            if (r < 0) {
                appf(out, cap, off, "CFGFS_ATTR %s = <unreadable errno=%d>\n",
                     crel, -r);
            } else {
                for (j = 0; val[j]; j++) {
                    unsigned char ch = (unsigned char)val[j];

                    if (ch < 32 || ch > 126)
                        val[j] = ' ';
                }
                appf(out, cap, off, "CFGFS_ATTR %s = %s\n", crel, val);
            }
        } else {
            appf(out, cap, off, "CFGFS_OTHER %s mode=0%o\n", crel,
                 (unsigned)(st.st_mode & 07777));
        }
    }
}

static void build_report(const char *reason, bool with_klog,
                         char *out, size_t cap, size_t *outlen)
{
    size_t off = 0;
    unsigned errors = 0, warnings = 0, i;
    char names[MAX_UDCS][UDC_NAME_MAX];
    int extra = 0, rc;
    const char *tty = g_ttygs_name[0] ? g_ttygs_name : "<none>";

    if (cap == 0)
        return;
    out[0] = '\0';
    count_events(&errors, &warnings);
    appf(out, cap, &off,
         "=== USBDIAG REPORT version=%s reason=%s ===\n"
         "SUMMARY elapsed_ms=%llu errors=%u warnings=%u events_dropped=%u "
         "bound=%d udc_count=%d config_ok=%d\n"
         "CONFIG timeout_s=%u (0=disabled) interval_s=%u fulllog_s=%u "
         "(0=disabled) action=%s "
         "requested_udc=%s\n"
         "MOUNTS proc=%d sysfs=%d devtmpfs=%d configfs=%d\n"
         "DEV_NODES source=%s created=%u failed=%u\n"
         "GADGET configfs=%d root_created=%d config_ok=%d bound=%d "
         "bound_udc=%s ttygs=%s acm_fd=%d\n",
         DIAG_VERSION, reason, (unsigned long long)elapsed_ms(), errors,
         warnings, g_event_dropped, g_bound ? 1 : 0, g_udc_count,
         g_gadget_config_ok ? 1 : 0, g_timeout_s, g_interval_s, g_fulllog_s,
         action_name(g_action),
         g_requested_udc[0] ? g_requested_udc : "<auto>",
         g_mounted_proc ? 1 : 0, g_mounted_sysfs ? 1 : 0,
         g_mounted_devtmpfs ? 1 : 0, g_configfs_ready ? 1 : 0,
         g_mounted_devtmpfs ? "devtmpfs" : "static_rootfs",
         g_nodes_created, g_nodes_failed, g_configfs_ready ? 1 : 0,
         g_gadget_created ? 1 : 0, g_gadget_config_ok ? 1 : 0,
         g_bound ? 1 : 0, g_bound_udc[0] ? g_bound_udc : "<none>", tty,
         g_acm_fd);

    appf(out, cap, &off, "--- ERROR/WARNING RECORDS ---\n");
    if (g_event_count == 0)
        appf(out, cap, &off, "EVENT_COUNT 0\n");
    for (i = 0; i < g_event_count; i++) {
        const struct diag_event *ev = &g_events[i];

        appf(out, cap, &off,
             "EVENT level=%s seq=%u code=%s stage=%s errno=%d(%s) detail=%s\n",
             ev->level == 'E' ? "ERROR" : "WARN", ev->seq, ev->code,
             ev->stage, ev->err, errno_name(ev->err), ev->detail);
    }

    {
        char ws[64], wi[64], wt[32], wl[32], wk[64];

        snapshot_watchdog(ws, sizeof(ws), wi, sizeof(wi), wt, sizeof(wt),
                          wl, sizeof(wl), wk, sizeof(wk));
        appf(out, cap, &off,
             "--- WATCHDOG (read-only observation) ---\n"
             "WATCHDOG state=%s identity=%s timeout_s=%s timeleft_s=%s "
             "patch0037_keepalive_param=%s revision=%s patch0038_diag_param=%s "
             "note=init_never_opens_or_feeds_watchdog\n",
             ws, wi, wt, wl, wk, g_wdt_rev, g_wdt_diag);
    }

    appf(out, cap, &off, "--- /sys/class/udc ---\n");
    memset(names, 0, sizeof(names));
    rc = scan_udcs(names, MAX_UDCS, &extra);
    if (rc < 0) {
        appf(out, cap, &off, "UDC_SCAN_ERROR errno=%d(%s)\n", -rc,
             errno_name(-rc));
    } else if (rc == 0) {
        appf(out, cap, &off, "UDC_COUNT 0\n");
    } else {
        static const char *attrs[] = {
            "state", "current_speed", "maximum_speed", "function",
            "soft_connect"
        };
        size_t a;
        int j;

        appf(out, cap, &off, "UDC_COUNT %d%s\n", rc,
             extra ? " (truncated)" : "");
        for (j = 0; j < rc; j++) {
            char target[PATH_MAX], val[256];
            int lr;

            appf(out, cap, &off, "UDC name=%s%s\n", names[j],
                 g_bound && strcmp(names[j], g_bound_udc) == 0
                     ? " bound=1" : "");
            lr = read_link_text(PF("/sys/class/udc/%s", names[j]),
                                target, sizeof(target));
            if (lr >= 0)
                appf(out, cap, &off, "UDC_LINK target=%s\n", target);
            else
                appf(out, cap, &off, "UDC_LINK errno=%d(%s)\n",
                     -lr, errno_name(-lr));
            for (a = 0; a < sizeof(attrs) / sizeof(attrs[0]); a++) {
                int r = read_text(PF("/sys/class/udc/%s/%s", names[j], attrs[a]),
                                  val, sizeof(val));

                if (r >= 0)
                    appf(out, cap, &off, "UDC_ATTR udc=%s attr=%s value=%s\n",
                         names[j], attrs[a], val);
                else
                    appf(out, cap, &off,
                         "UDC_ATTR udc=%s attr=%s unavailable_errno=%d(%s)\n",
                         names[j], attrs[a], -r, errno_name(-r));
            }
        }
    }

    append_dir_names(out, cap, &off, "/sys/bus/platform/drivers/mtu3",
                     "PLATFORM_DRIVER_MTU3_ENTRIES");
    /* Actual platform_driver name from drivers/phy/mediatek/phy-mtk-mt6785.c. */
    append_dir_names(out, cap, &off, "/sys/bus/platform/drivers/mt6785-usb-phy",
                     "PLATFORM_DRIVER_MT6785_USB_PHY_ENTRIES");

    appf(out, cap, &off, "--- configfs USB gadget g1 ---\n");
    if (!g_configfs_ready) {
        appf(out, cap, &off, "CONFIGFS_NOT_MOUNTED\n");
    } else if (!g_gadget_created) {
        appf(out, cap, &off, "GADGET_NOT_CREATED\n");
    } else {
        char rootpath[PATH_MAX];
        unsigned nodes = 0;

        snprintf(rootpath, sizeof(rootpath), "%s%s", g_root, G1);
        appf(out, cap, &off, "CFGFS_ROOT %s\n", G1);
        append_cfgfs_tree(out, cap, &off, rootpath, "", 0, &nodes);
        appf(out, cap, &off, "CFGFS_NODE_COUNT %u\n", nodes);
    }

    if (with_klog) {
        appf(out, cap, &off,
             "--- KERNEL LOG BEGIN (klogctl SYSLOG_ACTION_READ_ALL) ---\n");
#ifdef USBDIAG_SIM
        appf(out, cap, &off,
             "[sim] klogctl not executed under qemu-aarch64 user-mode\n");
#else
        {
            int size = klogctl(10, NULL, 0);
            int limit = (int)KLOG_CAP - 1;
            int n;

            if (size > 0 && size < limit)
                limit = size;
            errno = 0;
            n = klogctl(3, g_klog_buf, limit);
            if (n < 0) {
                appf(out, cap, &off, "KLOG_READ_FAILED errno=%d(%s)\n",
                     errno, errno_name(errno));
            } else {
                size_t take, avail, j;

                if (n > limit)
                    n = limit;
                g_klog_buf[n] = '\0';
                // Sanitize NUL only; printk text is normally plain UTF-8/ASCII.
                for (j = 0; j < (size_t)n; j++) {
                    if (g_klog_buf[j] == '\0')
                        g_klog_buf[j] = ' ';
                }
                avail = cap - 1 - off;
                take = (size_t)n < avail ? (size_t)n : avail;
                if (take) {
                    memcpy(out + off, g_klog_buf, take);
                    off += take;
                    out[off] = '\0';
                }
                if (n == 0)
                    appf(out, cap, &off, "(kernel log empty)\n");
                else if (g_klog_buf[n - 1] != '\n')
                    appf(out, cap, &off, "\n");
            }
        }
#endif
        appf(out, cap, &off,
             "--- KERNEL LOG END ---\n");
    }
    appf(out, cap, &off, "=== END USBDIAG REPORT ===\n");
    *outlen = off;
}

static void update_emergency_snapshot(const char *reason)
{
    size_t len = 0;
    int fd;

    g_em_len = 0;
    build_report(reason, false, g_em_buf, sizeof(g_em_buf), &len);
    g_em_len = (sig_atomic_t)len;
    fd = open(P("/run/usbdiag/status.txt"),
              O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0600);
    if (fd >= 0) {
        (void)write_fd_all(fd, g_em_buf, len);
        close(fd);
    }
}

static bool klog_interesting(const char *line)
{
    static const char *const keys[] = {
        "begonia", "usb", "mtu3", "udc", "dwc3", "phy", "musb", "gadget",
        "configfs", "acm", "ufs", "ufshcd", "scsi", "wdt", "watchdog",
        "mtk_wdt", "drm", "mtk_disp", "panel", "hwrng", "rng", "ipcc",
        "toprgu", "ttygs", "error", "fail", "timeout", "denied", "panic",
        "oops", "bug:", "warn"
    };
    char low[1024];
    size_t i, n = strlen(line);

    if (n >= sizeof(low))
        n = sizeof(low) - 1;
    for (i = 0; i < n; i++)
        low[i] = (char)tolower((unsigned char)line[i]);
    low[n] = '\0';
    for (i = 0; i < sizeof(keys) / sizeof(keys[0]); i++) {
        if (strstr(low, keys[i]))
            return true;
    }
    return false;
}

/* Send a bounded, keyword-filtered view of the kernel ring to the host. */
static void acm_send_filtered_klog(const char *reason)
{
    int n = -1;
    char raw[1024];
    unsigned matched = 0, sent = 0, scanned = 0;

    if (g_acm_fd < 0)
        return;
#ifdef USBDIAG_SIM
    {
        const char *kp = getenv("USBDIAG_SIM_KLOG");
        int fd;

        if (!kp || !*kp)
            return;
        fd = open(kp, O_RDONLY | O_CLOEXEC);
        if (fd < 0)
            return;
        n = (int)read(fd, g_klog_buf, KLOG_CAP - 1u);
        close(fd);
        if (n < 0)
            return;
        g_klog_buf[n] = '\0';
    }
#else
    {
        int size = klogctl(10, NULL, 0);
        int limit = (int)KLOG_CAP - 1;

        if (size > 0 && size < limit)
            limit = size;
        errno = 0;
        n = klogctl(3, g_klog_buf, limit);
        if (n < 0)
            return;
        if (n > limit)
            n = limit;
        g_klog_buf[n] = '\0';
    }
#endif
    {
        char *p = g_klog_buf;
        char *end = g_klog_buf + n;

        while (p < end) {
            char *nl = memchr(p, '\n', (size_t)(end - p));
            size_t len = nl ? (size_t)(nl - p) : (size_t)(end - p);
            size_t i;

            scanned++;
            if (len > 0 && p[len - 1] == '\r')
                len--;
            if (len > sizeof(raw) - 1)
                len = sizeof(raw) - 1;
            memcpy(raw, p, len);
            raw[len] = '\0';
            for (i = 0; i < len; i++) {
                unsigned char c = (unsigned char)raw[i];

                if (c == '\0' || c == '\t')
                    raw[i] = ' ';
                else if (c < 32 || c == 127 || c == 0x1b)
                    raw[i] = '?';
            }
            if (len > 0 && klog_interesting(raw)) {
                matched++;
                if (sent < KLOG_FILTER_MAX_LINES) {
                    char out[1200];
                    int on = snprintf(out, sizeof(out),
                                      "KLOG uptime_ms=%llu reason=%s text=%s\n",
                                      (unsigned long long)elapsed_ms(), reason,
                                      raw);

                    if (on > 0)
                        acm_proto_send(out, (size_t)on, 800);
                    sent++;
                }
            }
            p = nl ? nl + 1 : end;
        }
    }
    {
        char out[256];
        int on = snprintf(out, sizeof(out),
                          "KLOG_END proto=%d reason=%s scanned=%u matched=%u "
                          "sent=%u truncated=%d readonly=1\n",
                          g_wire_proto, reason, scanned, matched, sent,
                          matched > sent ? 1 : 0);

        if (on > 0)
            acm_proto_send(out, (size_t)on, 800);
    }
}

/* Stream the full diagnostic report to the serial host as REPORT_RAW lines.
 * Periodic reports send metadata only; explicit REPORT/signal reports inline
 * the complete text so the Windows collector can retain the raw evidence. */
static void acm_send_report(const char *reason, size_t len)
{
    bool inline_raw = strcmp(reason, "host_request") == 0 ||
                      strncmp(reason, "signal", 6) == 0;
    char line[640];
    size_t i = 0;
    unsigned lines = 0;
    int n;

    if (g_acm_fd < 0)
        return;
    n = snprintf(line, sizeof(line),
                 "REPORT_BEGIN proto=%d reason=%s bytes=%zu inline=%d\n",
                 g_wire_proto, reason, len, inline_raw ? 1 : 0);
    if (n > 0)
        acm_proto_send(line, (size_t)n, 1800);
    if (!inline_raw)
        return;
    while (i < len) {
        size_t take = 0, j;

        while (i + take < len && take < 480) {
            char c = g_report[i + take];

            if (c == '\n')
                break;
            take++;
        }
        for (j = 0; j < take; j++) {
            unsigned char c = (unsigned char)g_report[i + j];

            line[j] = (c == '\t') ? ' ' : ((c < 32 || c >= 127) ? '?' : (char)c);
        }
        if (take > 2)
            memmove(line + 11, line, take);
        memcpy(line, "REPORT_RAW ", 11);
        line[11 + take] = '\n';
        line[12 + take] = '\0';
        acm_proto_send(line, 12 + take, 1800);
        lines++;
        i += take;
        if (i < len && g_report[i] == '\n')
            i++;
        if (g_acm_fd < 0)
            break;
    }
    n = snprintf(line, sizeof(line),
                 "REPORT_END proto=%d reason=%s bytes=%zu lines=%u inline=1\n",
                 g_wire_proto, reason, len, lines);
    if (n > 0 && g_acm_fd >= 0)
        acm_proto_send(line, (size_t)n, 1800);
}

static void emit_full_diagnostics(const char *reason, bool with_klog)
{
    size_t len = 0;

    build_report(reason, with_klog, g_report, sizeof(g_report), &len);
    if (len > 0)
        g_dash_report_sent = true;
    log_line("DIAGNOSTICS_REPORT reason=%s bytes=%zu klog=%d channels="
             "ttyS0,ttyGS0,%s",
             reason, len, with_klog ? 1 : 0,
             g_log_fd >= 0 ? "/run/usbdiag/usbdiag.log" : "ramlog-unavailable");
    raw_mirror_write(g_report, len);
    if (g_acm_fd >= 0) {
        acm_send_report(reason, len);
        if (with_klog)
            acm_send_filtered_klog(reason);
    }
}


/* ------------------------------------------------------------------ */
/* Dashboard 2.0 (/proc/begonia_dash2_usb) live diagnostic lines       */
/* ------------------------------------------------------------------ */
static bool g_dash_ev_udc, g_dash_ev_gadget, g_dash_ev_cfg, g_dash_ev_bound;
static bool g_dash_ev_config, g_dash_ev_host, g_dash_ev_acm, g_dash_ev_hello;
static bool g_dash_ev_cmd, g_dash_ev_timeout;
static char g_dash_b_prev[80];

static void dash_write(const char *fmt, ...)
{
    char line[240], path[PATH_MAX];
    va_list ap;
    int n, fd;
    ssize_t w;

    va_start(ap, fmt);
    n = vsnprintf(line, sizeof(line), fmt, ap);
    va_end(ap);
    if (n <= 0 || (size_t)n >= sizeof(line) - 1)
        return;
    snprintf(path, sizeof(path), "%s/proc/begonia_dash2_usb", g_root);
    fd = open(path, O_WRONLY | O_APPEND);
    if (fd < 0)
        return;
    line[n++] = '\n';
    w = write(fd, line, (size_t)n);
    (void)w;
    close(fd);
}

static void dash_stage(int idx, const char *st, const char *fmt, ...)
{
    static char prev_st[15][8];
    static char prev_txt[15][64];
    char txt[64];
    va_list ap;
    int n;

    va_start(ap, fmt);
    n = vsnprintf(txt, sizeof(txt), fmt, ap);
    va_end(ap);
    if (n < 0)
        txt[0] = '\0';
    if (!strcmp(prev_st[idx], st) && !strcmp(prev_txt[idx], txt))
        return;
    copy_str(prev_st[idx], sizeof(prev_st[idx]), st);
    copy_str(prev_txt[idx], sizeof(prev_txt[idx]), txt);
    dash_write("D%02d %s %s", idx, st, txt);
}

static void dash_sync(void)
{
    const char *udc_state = g_last_state[0] ? g_last_state : "none";
    bool configured = g_bound && strcmp(g_last_state, "configured") == 0;
    const char *blocking;

    dash_stage(0, g_udc_count > 0 ? "PASS" : "WAIT", "udc_count=%d", g_udc_count);
    dash_stage(1, g_udc_count > 0 ? "PASS" : "WAIT", "mtu3/udc count=%d", g_udc_count);
    dash_stage(2, g_udc_count > 0 ? "PASS" : "WAIT", "UDC count=%d", g_udc_count);
    dash_stage(3, g_configfs_ready ? "PASS" : "FAIL", "configfs=%s",
               g_configfs_ready ? "mounted" : "missing");
    dash_stage(4, g_gadget_created ? "PASS" : "FAIL", "gadget=%s",
               g_gadget_created ? "created" : "absent");
    dash_stage(5, g_acm_fd >= 0 ? "PASS" : "WAIT", "acm_fd=%d", g_acm_fd);
    dash_stage(6, g_gadget_config_ok ? "PASS" : (g_gadget_created ? "FAIL" : "WAIT"),
               "config_ok=%d", g_gadget_config_ok ? 1 : 0);
    dash_stage(7, g_bound ? "PASS" : "WAIT", "bound=%d udc=%s", g_bound ? 1 : 0,
               g_bound_udc[0] ? g_bound_udc : "none");
    dash_stage(8, g_host_seen ? "PASS" : "WAIT", "host_seen=%d", g_host_seen ? 1 : 0);
    dash_stage(9, configured ? "PASS" : "WAIT", "state=%s", udc_state);
    dash_stage(10, g_acm_fd >= 0 ? "PASS" : "WAIT", "acm=%s",
               g_acm_fd >= 0 ? "open" : "closed");
    dash_stage(11, g_acm_sessions > 0 ? "PASS" : "WAIT", "sessions=%u", g_acm_sessions);
    dash_stage(12, g_dash_hello_sent ? "PASS" : "WAIT", "hello=%s",
               g_dash_hello_sent ? "sent" : "pending");
    dash_stage(13, g_host_cmds > 0 ? "PASS" : "WAIT", "cmds=%u", g_host_cmds);
    dash_stage(14, g_dash_report_sent ? "PASS" : "WAIT", "report=%s",
               g_dash_report_sent ? "built" : "pending");

    if (!g_udc_count)
        blocking = "waiting for UDC (usb diag init)";
    else if (!g_gadget_config_ok)
        blocking = "configfs gadget setup";
    else if (!g_bound)
        blocking = "waiting for UDC bind";
    else if (!g_host_seen)
        blocking = "waiting for USB host (CDC ACM)";
    else if (g_acm_fd < 0)
        blocking = "waiting for CDC ACM open";
    else
        blocking = "none";
    if (strcmp(g_dash_b_prev, blocking)) {
        snprintf(g_dash_b_prev, sizeof(g_dash_b_prev), "%s", blocking);
        dash_write("B %s", blocking);
    }

    if (g_udc_count > 0 && !g_dash_ev_udc) {
        g_dash_ev_udc = true;
        dash_write("M udc");
        dash_write("E init: UDC appeared");
    }
    if (g_gadget_created && !g_dash_ev_gadget) {
        g_dash_ev_gadget = true;
        dash_write("M gadget");
        dash_write("E init: gadget created");
    }
    if (g_gadget_config_ok && !g_dash_ev_cfg) {
        g_dash_ev_cfg = true;
        dash_write("M config");
        dash_write("E init: gadget configured");
    }
    if (g_bound && !g_dash_ev_bound) {
        g_dash_ev_bound = true;
        dash_write("M bound");
        dash_write("E init: gadget bound udc=%s", g_bound_udc);
    }
    if (configured && !g_dash_ev_config) {
        g_dash_ev_config = true;
        dash_write("M configured");
    }
    if (g_host_seen && !g_dash_ev_host) {
        g_dash_ev_host = true;
        dash_write("M host");
        dash_write("E init: host connected");
    }
    if (g_acm_fd >= 0 && !g_dash_ev_acm) {
        g_dash_ev_acm = true;
        dash_write("M acm-open");
        dash_write("E init: CDC ACM opened");
    }
    if (g_dash_hello_sent && !g_dash_ev_hello) {
        g_dash_ev_hello = true;
        dash_write("M hello");
        dash_write("E init: HELLO sent");
    }
    if (g_host_cmds > 0 && !g_dash_ev_cmd) {
        g_dash_ev_cmd = true;
        dash_write("M cmd");
        dash_write("E init: protocol command received");
    }
    if (g_timed_out && !g_dash_ev_timeout) {
        g_dash_ev_timeout = true;
        dash_write("M timeout");
        dash_write("E init: boot timeout");
    }
}

static bool exit_ready(enum power_action action)
{
#if defined(DIAG_FAST_LAB) && !defined(USBDIAG_SIM)
    if (action == ACT_FAST) {
        char buf[16];
        int fd = open("/sys/class/rtc/rtc0/device/begonia_fast_ready", O_RDONLY | O_CLOEXEC);
        ssize_t n = fd < 0 ? -1 : read(fd, buf, sizeof(buf));
        int err = n < 0 ? errno : 0;
        if (fd >= 0)
            close(fd);
        if (getpid() != 1 || power_sent || n != 6 || memcmp(buf, "ready\n", 6)) {
            log_line("FASTBOOT_PREFLIGHT denied errno=%d bytes=%zd action=stay", err, n);
            return false;
        }
        log_line("FASTBOOT_PREFLIGHT notifier=registered RTC=ready LK=unknown");
    }
#else
    (void)action;
#endif
    return true;
}

static bool do_power_action(enum power_action action)
{
#ifdef USBDIAG_SIM
    log_line("POWER_ACTION simulated action=%s result=not-executed-in-sim",
             action_name(action));
    g_sim_exit = true;
    return true;
#else
    int cmd = action == ACT_REBOOT ? RB_AUTOBOOT : RB_POWER_OFF;
    int rc, e;

    log_line("POWER_ACTION begin action=%s", action_name(action));
    errno = 0;
#ifdef DIAG_FAST_LAB
    if (power_sent || getpid() != 1)
        return false;
    power_sent = true;
    if (action == ACT_FAST)
        rc = (int)syscall(SYS_reboot, LINUX_REBOOT_MAGIC1, LINUX_REBOOT_MAGIC2,
                          LINUX_REBOOT_CMD_RESTART2, "bootloader");
    else
#endif
    rc = reboot(cmd);
    e = errno;
    record_event('E', "POWER_ACTION_FAILED", "POWER", e,
                 "reboot(%s) returned %d; staying in diagnostic loop",
                 action_name(action), rc);
    return false;
#endif
}

/* ------------------------------------------------------------------ */
/* main                                                                */
/* ------------------------------------------------------------------ */

int main(int argc, char **argv)
{
    struct timespec next_sleep;
    uint64_t next_tick_ms, last_full_ms, deadline_ms = 0;
    uint64_t next_hb_ms = 0, next_acm_retry_ms = 0;
    unsigned loop_errors = 0, boot_errors = 0, boot_warnings = 0;
#ifdef DIAG_FAST_TIMEOUT_RETRY
    /* Unlike g_host_timed_out, this cannot be reset by new ACM traffic. */
    bool host_exit_denied = false;
#endif

    (void)argc;
    (void)argv;
    g_start_ms = mono_ms();
    copy_str(g_boot_stage, sizeof(g_boot_stage), "init");
#ifdef USBDIAG_SIM
    {
        const char *r = getenv("USBDIAG_SIM_ROOT");

        g_root = (r && *r) ? r : "";
    }
#endif
    umask(0);
    install_signal_handlers();

    /*
     * PID 1's stdio is /dev/console from the cpio node.  Ensure the other
     * static nodes before opening our log sinks.  In production these mknod
     * calls happen on the initramfs rootfs (ramfs), never on a block device.
     */
    ensure_dev_nodes();
    open_logging();
    log_line("BOOT_BEGIN version=%s pid=%d uid=%d gid=%d kernel_mode=%s",
             DIAG_VERSION, (int)getpid(), (int)getuid(), (int)getgid(),
#ifdef USBDIAG_SIM
             "qemu-user-simulation"
#else
             "production-pid1"
#endif
             );
    log_line("PROFILE combined=%s marker=%s version=%s serial=%s",
             DIAG_COMBINED, DIAG_COMBINED_MARKER, DIAG_VERSION, DIAG_SERIAL);
    if (g_nodes_created || g_nodes_failed)
        log_line("DEV_NODES early created=%u failed=%u",
                 g_nodes_created, g_nodes_failed);
    /* Ensure even an early crash has a useful last-known-good report. */
    update_emergency_snapshot("early_boot");

    mkdir_p(P("/run/usbdiag"));
    mount_filesystems();
    if (g_mounted_proc)
        load_cmdline();
    else
        log_line("CONFIG using compiled defaults; /proc unavailable");

    {
        char version[512];
        int r = read_text(P("/proc/version"), version, sizeof(version));

        if (r >= 0)
            log_line("KERNEL_VERSION %s", version);
        r = read_text(P("/proc/device-tree/compatible"), version,
                      sizeof(version));
        if (r >= 0) {
            size_t i;

            for (i = 0; i < (size_t)r; i++) {
                if (version[i] == '\0')
                    version[i] = ',';
            }
            log_line("DEVICE_TREE_COMPATIBLE %s", version);
        }
    }
    update_emergency_snapshot("mounted");

    log_line("STAGE gadget_configfs_begin");
    setup_gadget();
    update_emergency_snapshot("gadget_created");
    (void)ensure_ttygs_nodes();
    (void)try_open_acm();
    refresh_udcs("BOOT", true);
    if (g_gadget_config_ok) {
        if (maybe_bind("BOOT") && g_bound) {
            poll_udc_state(true);
            (void)ensure_ttygs_nodes();
            (void)try_open_acm();
        }
    }
    count_events(&boot_errors, &boot_warnings);
    log_line("BOOT_COMPLETE gadget_created=%d config_ok=%d bound=%d "
             "udc=%s ttygs=%s acm_fd=%d errors=%u warnings=%u",
             g_gadget_created ? 1 : 0, g_gadget_config_ok ? 1 : 0,
             g_bound ? 1 : 0, g_bound_udc[0] ? g_bound_udc : "<none>",
             g_ttygs_name[0] ? g_ttygs_name : "<none>", g_acm_fd,
             boot_errors, boot_warnings);
    if (strcmp(g_boot_stage, "configured") != 0 && g_bound)
        copy_str(g_boot_stage, sizeof(g_boot_stage), "bound");
    else if (!g_bound && g_gadget_config_ok)
        copy_str(g_boot_stage, sizeof(g_boot_stage), "waiting_udc");
    else if (!g_bound)
        copy_str(g_boot_stage, sizeof(g_boot_stage), "gadget_failed");
#ifdef USBDIAG_SIM
    {
        const char *burst = getenv("USBDIAG_SIM_LOG_BURST");
        unsigned long count = burst ? strtoul(burst, NULL, 10) : 0;
        unsigned long i;

        for (i = 0; i < count && i < 2000; i++)
            log_line("SIM_RING_FILL index=%lu", i);
    }
#endif
    log_line("DIAG_READY proto=%d version=%s readonly=1 boot_stage=%s "
             "host_timeout_s=%u heartbeat_ms=%u",
             g_wire_proto, DIAG_VERSION, g_boot_stage, g_host_timeout_s,
             HEARTBEAT_MS);
    next_hb_ms = mono_ms() + HEARTBEAT_MS;
    last_full_ms = mono_ms();
    next_tick_ms = last_full_ms + (uint64_t)g_interval_s * 1000u;
    if (g_timeout_s > 0)
        deadline_ms = g_start_ms + (uint64_t)g_timeout_s * 1000u;
    update_emergency_snapshot("boot_complete");
    dash_write("BM boot: %s", DIAG_VERSION);
    dash_write("M t=0s");
    dash_sync();

    for (;;) {
        uint64_t now, wake;
        int rc;

#if DIAG_USB_MODE != 0
        reap_diag_children();
#ifdef DIAG_FAST_LAB
        if (adb_request >= 0 && g_action == ACT_FAST && !power_sent) {
            char request[2];
            ssize_t got = recv(adb_request, request, sizeof(request), MSG_DONTWAIT);
            if (got == 0 || (got < 0 && errno != EAGAIN && errno != EINTR)) {
                close(adb_request);
                adb_request = -1;
            } else if (got == 1 && (request[0] == 'B' || request[0] == 'R')) {
                enum power_action act = request[0] == 'B' ? ACT_FAST : ACT_REBOOT;
                if (!exit_ready(act))
                    continue;
                close(adb_request);
                adb_request = -1;
                log_line("ADB_PID1_REQUEST action=%s", action_name(act));
                acm_send_end("authenticated_adb", action_name(act));
                update_emergency_snapshot("authenticated_adb");
                usleep(250000);
                unbind_gadget("authenticated_adb");
                (void)do_power_action(act);
                g_action = ACT_STAY;
                deadline_ms = 0;
                continue;
            }
        }
#endif
#endif
        if (g_usr1) {
            g_usr1 = 0;
            log_line("SIGNAL received=SIGUSR1 action=dump_diagnostics");
            emit_full_diagnostics("signal_SIGUSR1", true);
        }
        if (g_term_sig) {
            int sig = (int)g_term_sig;

            g_term_sig = 0;
            if (!exit_ready(g_action))
                continue;
            log_line("SIGNAL received=%d action=%s", sig,
                     g_action == ACT_STAY ? "stay" : action_name(g_action));
            acm_send_end("signal", action_name(g_action));
            emit_full_diagnostics("signal", true);
            update_emergency_snapshot("signal");
            if (g_action != ACT_STAY) {
                if (do_power_action(g_action)) {
#ifdef USBDIAG_SIM
                    if (g_sim_exit)
                        return 0;
#endif
                } else {
                    log_line("POWER_ACTION_FAILED staying alive after signal");
                }
            }
            continue;
        }

        now = mono_ms();
        if (g_acm_fd < 0 && g_bound && !g_acm_blocked &&
            now >= next_acm_retry_ms) {
            (void)try_open_acm();
            next_acm_retry_ms = now + 1000u;
        }
        acm_poll_input();
        dash_sync();
        now = mono_ms();
        if (g_acm_fd >= 0 && now >= next_hb_ms) {
            send_heartbeat_frame();
            next_hb_ms = now + HEARTBEAT_MS;
        }
        now = mono_ms();
        if (g_host_seen && !g_host_timed_out && g_host_timeout_s > 0 &&
#ifdef DIAG_FAST_TIMEOUT_RETRY
            !host_exit_denied &&
#endif
            now - g_last_host_rx_ms >= (uint64_t)g_host_timeout_s * 1000u) {
            g_host_timed_out = true;
            if (!exit_ready(g_action)) {
#ifdef DIAG_FAST_TIMEOUT_RETRY
                /* Consume only this trigger. Keep the independent boot
                 * deadline and authenticated requests with fresh preflight. */
                host_exit_denied = true;
                log_line("FASTBOOT_DEFER trigger=host auto_host_disabled=1");
#else
                g_action = ACT_STAY;
#endif
                continue;
            }
#ifdef DIAG_FAST_TIMEOUT_DIRECT
            if (g_action == ACT_FAST)
                goto direct_timeout;
#endif
            log_line("HOST_TIMEOUT inactivity_ms=%llu host_timeout_s=%u "
                     "action=%s", (unsigned long long)(now - g_last_host_rx_ms),
                     g_host_timeout_s, action_name(g_action));
            acm_send_end("host_inactivity_timeout", action_name(g_action));
            emit_full_diagnostics("host_timeout", false);
            update_emergency_snapshot("host_timeout");
            if (g_action != ACT_STAY) {
                unbind_gadget("host_timeout");
                if (do_power_action(g_action)) {
#ifdef USBDIAG_SIM
                    if (g_sim_exit)
                        return 0;
#endif
                } else {
                    log_line("POWER_ACTION_FALLBACK action=stay");
                    g_action = ACT_STAY;
                }
            }
        }

        now = mono_ms();
        if (now >= next_tick_ms) {
            int prev = g_udc_count;

            (void)try_open_acm();
            refresh_udcs("MONITOR", false);
            if (!g_bound && g_gadget_config_ok && g_udc_count > 0 &&
                (prev == 0 || now - g_last_bind_try_ms >= BIND_RETRY_MS)) {
                if (prev == 0)
                    log_line("UDC_APPEARED count=%d after_boot=1", g_udc_count);
                (void)maybe_bind("MONITOR");
            }
            poll_udc_state(true);
            log_status_line();
            if (g_acm_fd >= 0)
                send_status_frame("periodic");
            if (g_bound && g_fulllog_s > 0 &&
                now - last_full_ms >= (uint64_t)g_fulllog_s * 1000u) {
                emit_full_diagnostics("periodic", true);
                last_full_ms = mono_ms();
            }
            update_emergency_snapshot("running");
            next_tick_ms += (uint64_t)g_interval_s * 1000u;
            now = mono_ms();
            if (next_tick_ms <= now)
                next_tick_ms = now + (uint64_t)g_interval_s * 1000u;
        }

        now = mono_ms();
        if (g_timeout_s > 0 && !g_timed_out && deadline_ms > 0 &&
            now >= deadline_ms) {
            /* Final status snapshot immediately before the timeout report. */
            if (!exit_ready(g_action)) {
                g_timed_out = true;
#ifdef DIAG_FAST_TIMEOUT_RETRY
                /* No polling, queued retry or fallback to ordinary reboot. */
                host_exit_denied = true;
                log_line("FASTBOOT_DEFER trigger=boot auto_host_disabled=1");
#else
                g_action = ACT_STAY;
#endif
                continue;
            }
#ifdef DIAG_FAST_TIMEOUT_DIRECT
            if (g_action == ACT_FAST) {
direct_timeout:
                /* Both callers passed exit_ready. An absent reader must not
                 * put a full report, klog or dashboard sync before restart. */
                g_timed_out = true;
                host_exit_denied = true;
                deadline_ms = 0;
                unbind_gadget("fast_timeout");
                (void)do_power_action(ACT_FAST);
                g_action = ACT_STAY;
                continue;
            }
#endif
            log_status_line();
            log_line("TIMEOUT elapsed_ms=%llu timeout_s=%u action=%s",
                     (unsigned long long)(now - g_start_ms), g_timeout_s,
                     action_name(g_action));
            acm_send_end("boot_timeout", action_name(g_action));
            emit_full_diagnostics("timeout", true);
            update_emergency_snapshot("timeout");
            /* Trigger timeout only once; keep configured values in reports. */
            g_timed_out = true;
            update_emergency_snapshot("after_timeout");
            dash_sync();
            if (g_action == ACT_STAY) {
                log_line("TIMEOUT_POLICY action=stay; periodic status continues");
            } else {
                bool ok;

                unbind_gadget("boot_timeout");
                ok = do_power_action(g_action);

                if (ok) {
#ifdef USBDIAG_SIM
                    if (g_sim_exit)
                        return 0;
#endif
                } else {
                    log_line("POWER_ACTION_FALLBACK action=stay");
                }
            }
        }

        now = mono_ms();
        wake = next_tick_ms;
        if (g_timeout_s > 0 && !g_timed_out && deadline_ms > 0 &&
            deadline_ms < wake)
            wake = deadline_ms;
        if (wake > now + HOST_POLL_MS)
            wake = now + HOST_POLL_MS;
        if (wake <= now)
            wake = now + 50;
        next_sleep.tv_sec = (time_t)(wake / 1000u);
        next_sleep.tv_nsec = (long)((wake % 1000u) * 1000000u);
        rc = clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &next_sleep, NULL);
        if (rc != 0 && rc != EINTR) {
            if (loop_errors++ < 3)
                log_line("SLEEP_FAILED errno=%d(%s); short fallback sleep",
                         rc, errno_name(rc));
            {
                struct timespec d = { 0, 200 * 1000 * 1000 };

                (void)nanosleep(&d, NULL);
            }
        }
    }
}
