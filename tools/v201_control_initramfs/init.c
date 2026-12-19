/*
 * begonia v20.1 control initramfs (PID 1).
 *
 * Minimal static init used only for off-line candidate evaluation.  It mounts
 * proc/sys/devtmpfs, waits a bounded observation window (default 600 s),
 * reports milestones to /dev/kmsg and /proc/begonia_dash2_usb so the
 * Dashboard 2.0 kernel driver can display them, dumps the boot_state, battery
 * and dash2 proc snapshots at the deadline, then requests a clean poweroff.
 * It never mounts or writes internal storage and never runs a shell.
 *
 * Compiled with -DV201_SIM it runs as an ordinary qemu-aarch64-static process
 * against a synthetic root (V201_SIM_ROOT) and never mounts or reboots.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <sys/types.h>

#define INIT_VERSION "p3e8-v201-control-1.0"
#define DEFAULT_TIMEOUT_S 600u
#define MAX_PATH 512
#define MAX_MILESTONES 24u
#define MAX_LINE 900u
#define MAX_CMDLINE 4096u
#define DASH_PROC "/proc/begonia_dash2_usb"
#define BOOT_STATE_PROC "/proc/begonia_boot_state"

static const char *g_root = "";
static unsigned g_timeout_s = DEFAULT_TIMEOUT_S;
static unsigned g_milestones[MAX_MILESTONES];
static unsigned g_nmilestones;

static void root_path(char *dst, size_t cap, const char *abs)
{
    snprintf(dst, cap, "%s%s", g_root, abs);
}

static uint64_t mono_ms(void)
{
    struct timespec ts;
    uint64_t ms;
#ifdef V201_SIM
    static bool init;
    static uint64_t base;
    static unsigned accel = 0;

    if (!accel) {
        const char *a = getenv("V201_SIM_ACCEL");

        accel = (a && *a) ? (unsigned)strtoul(a, NULL, 10) : 1u;
        if (!accel)
            accel = 1u;
    }
#endif
    clock_gettime(CLOCK_MONOTONIC, &ts);
    ms = (uint64_t)ts.tv_sec * 1000u + (uint64_t)(ts.tv_nsec / 1000000);
#ifdef V201_SIM
    if (!init) {
        init = true;
        base = ms;
    }
    return base + (ms - base) * accel;
#else
    return ms;
#endif
}

static uint64_t now_ms(void)
{
    return mono_ms();
}

static void sim_sleep_ms(uint64_t ms)
{
    struct timespec req;
#ifdef V201_SIM
    const char *a = getenv("V201_SIM_ACCEL");
    unsigned accel = (a && *a) ? (unsigned)strtoul(a, NULL, 10) : 1u;

    if (!accel)
        accel = 1u;
    ms = ms / accel;
    if (!ms)
        ms = 1;
    if (ms > 50)
        ms = 50;
#endif
    if (ms == 0)
        return;
    req.tv_sec = (time_t)(ms / 1000u);
    req.tv_nsec = (long)((ms % 1000u) * 1000000u);
    while (nanosleep(&req, &req) != 0 && errno == EINTR)
        ;
}

static void kmsg_raw(const char *level, const char *fmt, ...)
{
    char line[MAX_LINE];
    va_list ap;
    int n, fd;
    char path[MAX_PATH];

    va_start(ap, fmt);
    n = vsnprintf(line, sizeof(line), fmt, ap);
    va_end(ap);
    if (n < 0)
        return;
    if ((size_t)n >= sizeof(line))
        n = (int)sizeof(line) - 1;
    root_path(path, sizeof(path), "/dev/kmsg");
    fd = open(path, O_WRONLY | O_APPEND);
    if (fd >= 0) {
        char out[MAX_LINE + 16];

        n = snprintf(out, sizeof(out), "<%s>BEGONIA-V201: %s\n", level, line);
        if (n > 0) {
            size_t off = 0, len = (size_t)n;

            while (off < len) {
                ssize_t w = write(fd, out + off, len - off);

                if (w <= 0)
                    break;
                off += (size_t)w;
            }
        }
        close(fd);
    }
    /* Also echo to the controlling console so a serial capture sees it. */
    if (isatty(STDOUT_FILENO)) {
        dprintf(STDOUT_FILENO, "BEGONIA-V201: %s\n", line);
    }
}

#define k_info(...) kmsg_raw("6", __VA_ARGS__)
#define k_warn(...) kmsg_raw("4", __VA_ARGS__)

static void dash_write(const char *fmt, ...)
{
    char line[240];
    char path[MAX_PATH];
    va_list ap;
    int n, fd;

    va_start(ap, fmt);
    n = vsnprintf(line, sizeof(line), fmt, ap);
    va_end(ap);
    if (n < 2 || (size_t)n >= sizeof(line))
        return;
    /* proc write handler expects a newline-terminated line (or EOF). */
    line[n] = '\n';
    line[n + 1] = 0;
    root_path(path, sizeof(path), DASH_PROC);
    /* O_APPEND keeps lines in order on a regular backing file in the sim;
     * procfs objects accept the flag and hand us the raw write buffer. */
    fd = open(path, O_WRONLY | O_APPEND);
    if (fd < 0)
        return;
    {
        ssize_t w = write(fd, line, (size_t)n + 1);

        (void)w;
    }
    close(fd);
}

static void dump_file_to_kmsg(const char *abs, const char *tag)
{
    char path[MAX_PATH];
    char buf[1024];
    int fd;

    root_path(path, sizeof(path), abs);
    fd = open(path, O_RDONLY);
    if (fd < 0) {
        k_warn("dump %s tag=%s open_failed errno=%d(%s)", abs, tag, errno,
               strerror(errno));
        return;
    }
    for (;;) {
        ssize_t n = read(fd, buf, sizeof(buf) - 1);
        size_t i;

        if (n <= 0)
            break;
        buf[n] = 0;
        for (i = 0; i < (size_t)n; i++) {
            if (buf[i] == '\n' || buf[i] == '\r')
                buf[i] = '|';
        }
        k_info("dump tag=%s file=%s text=%s", tag, abs, buf);
    }
    close(fd);
}

static unsigned parse_u32(const char *s, unsigned *out)
{
    char *end = NULL;
    unsigned long v;

    if (!s || !*s)
        return 0;
    if (*s == '-' || *s == '+')
        return 0;
    errno = 0;
    v = strtoul(s, &end, 10);
    if (errno || end == s || *end != 0 || v > 86400UL)
        return 0;
    *out = (unsigned)v;
    return 1;
}

static void parse_cmdline(void)
{
    char path[MAX_PATH];
    char buf[MAX_CMDLINE];
    char *save = NULL, *tok;
    int fd;
    ssize_t n;

    root_path(path, sizeof(path), "/proc/cmdline");
    fd = open(path, O_RDONLY);
    if (fd < 0) {
        k_warn("cmdline open failed errno=%d", errno);
        return;
    }
    n = read(fd, buf, sizeof(buf) - 1);
    close(fd);
    if (n <= 0)
        return;
    buf[n] = 0;
    k_info("cmdline: %s", buf);
    for (tok = strtok_r(buf, " \t\r\n", &save); tok;
         tok = strtok_r(NULL, " \t\r\n", &save)) {
        unsigned v;

        if (!strncmp(tok, "v201.timeout=", 13)) {
            if (parse_u32(tok + 13, &v) && v >= 1 && v <= 3600)
                g_timeout_s = v;
            else
                k_warn("invalid v201.timeout=%s using default %u",
                       tok + 13, DEFAULT_TIMEOUT_S);
        } else if (!strncmp(tok, "v201.milestones=", 16)) {
            char *m = tok + 16;
            char *msave = NULL, *mt;

            g_nmilestones = 0;
            for (mt = strtok_r(m, ",", &msave); mt && g_nmilestones < MAX_MILESTONES;
                 mt = strtok_r(NULL, ",", &msave)) {
                unsigned mv;

                if (parse_u32(mt, &mv) && mv >= 1 && mv <= 3600)
                    g_milestones[g_nmilestones++] = mv;
            }
        } else if (!strncmp(tok, "v201.boot_mode=", 15)) {
            /* reported by init; kept in kernel message only */
            k_info("boot_mode=%s", tok + 15);
        }
    }
}

static void default_milestones(void)
{
    static const unsigned m[] = { 5, 15, 25, 30, 32, 35, 45, 60,
                                  90, 120, 180, 240, 300, 420, 540 };

    g_nmilestones = sizeof(m) / sizeof(m[0]);
    memcpy(g_milestones, m, sizeof(m));
}

static void setup_mounts(void)
{
#ifndef V201_SIM
    (void)mkdir("/proc", 0555);
    (void)mkdir("/sys", 0555);
    (void)mkdir("/dev", 0755);
    (void)mkdir("/run", 0755);
    (void)mkdir("/tmp", 01777);
    if (mount("proc", "/proc", "proc", 0, NULL) != 0)
        k_warn("mount /proc failed errno=%d", errno);
    if (mount("sysfs", "/sys", "sysfs", 0, NULL) != 0)
        k_warn("mount /sys failed errno=%d", errno);
    if (mount("devtmpfs", "/dev", "devtmpfs", 0, NULL) != 0)
        k_warn("mount /dev devtmpfs failed errno=%d", errno);
    {
        int fd = open("/dev/console", O_RDWR);

        if (fd >= 0) {
            (void)dup2(fd, STDIN_FILENO);
            (void)dup2(fd, STDOUT_FILENO);
            (void)dup2(fd, STDERR_FILENO);
            if (fd > 2)
                close(fd);
        }
    }
#endif
}

static void dump_power_snapshot(const char *tag)
{
    char path[MAX_PATH];
    char buf[128];
    int fd, i;
    static const char *const props[] = {
        "present", "status", "voltage_now", "current_now", "current_avg",
        "capacity", "temp", "charge_counter", "health", "uevent",
    };

    for (i = 0; i < (int)(sizeof(props) / sizeof(props[0])); i++) {
        char abs[MAX_PATH];

        snprintf(abs, sizeof(abs), "/sys/class/power_supply/battery/%s", props[i]);
        root_path(path, sizeof(path), abs);
        fd = open(path, O_RDONLY);
        if (fd < 0) {
            k_warn("power tag=%s prop=%s errno=%d", tag, props[i], errno);
            continue;
        }
        buf[0] = 0;
        {
            ssize_t n = read(fd, buf, sizeof(buf) - 1);

            if (n > 0) {
                char *p;

                buf[n] = 0;
                for (p = buf; *p; p++) {
                    if (*p == '\n' || *p == '\r')
                        *p = '|';
                }
                k_info("power tag=%s prop=%s value=%s", tag, props[i], buf);
            }
        }
        close(fd);
    }
    dump_file_to_kmsg("/proc/begonia_power/last_probe", tag);
}

static int do_poweroff(void)
{
#ifdef V201_SIM
    k_info("POWEROFF_REQUESTED sim=1");
    return 0;
#else
    sync();
    k_info("POWEROFF_REQUESTED action=RB_POWER_OFF");
    if (reboot(RB_POWER_OFF) == 0)
        return 0;
    k_warn("poweroff reboot() failed errno=%d(%s)", errno, strerror(errno));
    return -1;
#endif
}

int main(int argc, char **argv)
{
    uint64_t start, deadline;
    unsigned mi = 0;
    unsigned tick = 0;
    bool dumped = false;
    int rc = 0;

    (void)argc;
    (void)argv;
#ifdef V201_SIM
    {
        const char *r = getenv("V201_SIM_ROOT");

        g_root = r ? r : "";
    }
#endif
    parse_cmdline();
    if (g_nmilestones == 0)
        default_milestones();
#ifdef V201_SIM
    const char *build_mode = "qemu-user-simulation";
#else
    const char *build_mode = "production-pid1";
#endif
    k_info("init version=%s pid=%d root=%s build_mode=%s", INIT_VERSION,
           (int)getpid(), g_root[0] ? g_root : "(real)", build_mode);
    k_info("config timeout_s=%u milestones=%u build=%s %s", g_timeout_s,
           g_nmilestones, __DATE__, __TIME__);
    if (g_root[0]) {
        /* sim: no mounts/stdio takeover */
    } else {
        setup_mounts();
    }
    dash_write("BM boot: normal boot");
    dash_write("M init started timeout=%us", g_timeout_s);
    dash_write("B waiting: control init running, deadline %us (no userspace shell)", g_timeout_s);
    k_info("MILESTONE t=0 init_started");
    start = now_ms();
    deadline = start + (uint64_t)g_timeout_s * 1000u;
    for (;;) {
        uint64_t now = now_ms();
        uint64_t elapsed = now - start;

        while (mi < g_nmilestones && elapsed >= (uint64_t)g_milestones[mi] * 1000u) {
            k_info("MILESTONE t=%us milestone=%u uptime_ms=%llu",
                   g_milestones[mi], g_milestones[mi],
                   (unsigned long long)elapsed);
            dash_write("M t=%us", g_milestones[mi]);
            dash_write("E v201 milestone %us", g_milestones[mi]);
            mi++;
        }
        if (elapsed > (uint64_t)tick * 5000u) {
            tick++;
            dump_power_snapshot("tick");
        }
        if (!dumped && now >= deadline) {
            unsigned long long up = elapsed;

            dumped = true;
            k_info("DEADLINE elapsed_ms=%llu timeout_s=%u", up, g_timeout_s);
            dash_write("E v201 deadline reached, powering off");
            dash_write("M timeout-%us", g_timeout_s);
            dash_write("B none");
            dump_file_to_kmsg(BOOT_STATE_PROC, "deadline");
            dump_file_to_kmsg(DASH_PROC, "deadline");
            dump_power_snapshot("deadline");
            rc = do_poweroff();
#ifdef V201_SIM
            return rc < 0 ? 1 : 0;
#else
            if (rc < 0) {
                k_warn("fallback: halting after poweroff failure");
                (void)reboot(RB_HALT_SYSTEM);
            }
            for (;;)
                sim_sleep_ms(1000);
#endif
        }
        sim_sleep_ms(200);
    }
    return 0;
}
