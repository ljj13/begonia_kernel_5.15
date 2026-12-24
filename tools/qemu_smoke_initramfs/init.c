/* P3-C.25 v30 QEMU ARM64 virt smoke PID1.
 * Static, no busybox. Keeps PID1 alive for a configurable duration, exercises
 * procfs/sysfs/timer/fork+exec and reads the two fixed proc interfaces AFTER
 * initmem has been freed. Logs structured QEMU_SMOKE_EVENT lines to console.
 */
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <sys/syscall.h>
#include <sys/timerfd.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

static FILE *console;
static int failures;
static int duration = 20;

static void ev(const char *fmt, ...)
{
    va_list ap;
    char buf[2048];
    int n;
    va_start(ap, fmt);
    n = vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    if (n < 0) n = 0;
    if (n >= (int)sizeof(buf)) n = (int)sizeof(buf) - 1;
    fputs(buf, console);
    fputc('\n', console);
    fflush(console);
    int k = open("/dev/kmsg", O_WRONLY | O_CLOEXEC);
    if (k >= 0) {
        char kb[2200];
        int m = snprintf(kb, sizeof(kb), "qemu_smoke: %s\n", buf);
        if (m > 0) { ssize_t r = write(k, kb, (size_t)m); (void)r; }
        close(k);
    }
}

static void check(const char *name, int ok, const char *fmt, ...)
{
    char detail[768];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(detail, sizeof(detail), fmt, ap);
    va_end(ap);
    if (!ok) failures++;
    ev("QEMU_SMOKE_EVENT check=%s result=%s %s", name, ok ? "PASS" : "FAIL", detail);
}

static long long now_ms(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (long long)ts.tv_sec * 1000LL + ts.tv_nsec / 1000000LL;
}

static long long uptime_cs(void)
{
    FILE *f = fopen("/proc/uptime", "r");
    double u = -1.0;
    if (f) { if (fscanf(f, "%lf", &u) != 1) u = -1.0; fclose(f); }
    return (long long)(u * 100.0);
}

/* Read a whole file; return bytes read or -errno. NUL-terminated. */
static long read_all(const char *path, char *buf, size_t cap)
{
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return -errno;
    size_t total = 0;
    while (total + 1 < cap) {
        ssize_t r = read(fd, buf + total, cap - 1 - total);
        if (r < 0) { if (errno == EINTR) continue; int e = -errno; close(fd); return e; }
        if (r == 0) break;
        total += (size_t)r;
    }
    close(fd);
    buf[total] = '\0';
    return (long)total;
}

static void log_file_snippet(const char *tag, const char *path, char *buf, size_t cap, long r, int head_lines)
{
    (void)cap;
    if (r < 0) { ev("QEMU_SMOKE_EVENT file=%s tag=%s path=%s rc=%ld errno=%d", tag, tag, path, r, (int)-r); return; }
    size_t len = (size_t)r;
    size_t shown = len < 1000 ? len : 1000;
    ev("QEMU_SMOKE_EVENT file=%s path=%s bytes=%zu head_only=%d", tag, path, len, len > shown);
    ev("QEMU_SMOKE_BEGIN %s", tag);
    int lines = 0;
    for (size_t i = 0; i < shown; i++) {
        char c = buf[i];
        if (c == '\0') c = ' ';
        if (c == '\n') { fputc('\n', console); lines++; if (head_lines && lines >= head_lines) break; }
        else if (c >= 32 || c == '\t') fputc(c, console);
        else fputc('.', console);
    }
    if (shown && buf[shown - 1] != '\n') fputc('\n', console);
    fflush(console);
    ev("QEMU_SMOKE_END %s", tag);
}

static int cmdline_duration(void)
{
    char buf[4096];
    long r = read_all("/proc/cmdline", buf, sizeof(buf));
    if (r <= 0) return duration;
    char *p = strstr(buf, "qemu_smoke.duration=");
    if (!p) return duration;
    int v = atoi(p + strlen("qemu_smoke.duration="));
    if (v < 1) v = 1;
    if (v > 3600) v = 3600;
    return v;
}

static void check_fixed_proc(const char *when)
{
    static char buf[65536];
    long r;
    const char *paths[] = { "/proc/begonia_touch_diag", "/proc/begonia_wakeup_diag" };
    const char *names[] = { "touch_diag", "wakeup_diag" };
    for (int i = 0; i < 2; i++) {
        char tag[64];
        snprintf(tag, sizeof(tag), "%s_%s", names[i], when);
        r = read_all(paths[i], buf, sizeof(buf));
        check(names[i], r > 0, "when=%s bytes=%ld", when, r);
        if (r > 0) {
            int has_report = (strstr(buf, "begonia") != NULL) ||
                             (strstr(buf, "driver:") != NULL) ||
                             (strstr(buf, "active_sources") != NULL);
            check(names[i], has_report, "when=%s has_begonia_marker=1", when);
            log_file_snippet(tag, paths[i], buf, sizeof(buf), r, 14);
        } else {
            ev("QEMU_SMOKE_EVENT file=%s path=%s rc=%ld errno=%d", tag, paths[i], r, (int)-r);
        }
    }
}

int main(int argc, char **argv)
{
    (void)argc; (void)argv;
    console = fopen("/dev/console", "w+");
    if (!console) console = stdout;
    setvbuf(console, NULL, _IONBF, 0);

    ev("QEMU_SMOKE_BEGIN banner arch=aarch64 pid=%d", (int)getpid());
    check("pid1", getpid() == 1, "pid=%d", (int)getpid());

    mkdir("/proc", 0555); mkdir("/sys", 0555); mkdir("/dev", 0755); mkdir("/tmp", 01777);
    mount("proc", "/proc", "proc", 0, NULL);
    mount("sysfs", "/sys", "sysfs", 0, NULL);
    mount("devtmpfs", "/dev", "devtmpfs", 0, NULL);

    /* Static nodes fallback if devtmpfs is not mounted automatically. */
    mknod("/dev/console", S_IFCHR | 0600, makedev(5, 1));
    mknod("/dev/null", S_IFCHR | 0666, makedev(1, 3));
    mknod("/dev/kmsg", S_IFCHR | 0600, makedev(1, 11));
    if (freopen("/dev/console", "w", stdout) == NULL) { /* keep old stdout */ }

    duration = cmdline_duration();
    ev("QEMU_SMOKE_EVENT start duration_s=%d", duration);

    char buf[65536];
    long r = read_all("/proc/version", buf, sizeof(buf));
    check("proc_version", r > 0 && strstr(buf, "Linux version 5.15") == buf, "bytes=%ld text=%s", r, r > 0 ? buf : "-");
    if (r > 0) {
        char *nl = strchr(buf, '\n'); if (nl) *nl = '\0';
        ev("QEMU_SMOKE_VERSION %s", buf);
    }

    r = read_all("/sys/firmware/devicetree/base/compatible", buf, sizeof(buf));
    int virt_dt = r > 0 && strstr(buf, "dummy-virt") != NULL;
    check("sysfs_dt_compatible", virt_dt, "bytes=%ld", r);
    if (r > 0) {
        ev("QEMU_SMOKE_DT_COMPATIBLE %s", buf);
    }

    r = read_all("/sys/devices/system/cpu/online", buf, sizeof(buf));
    check("sysfs_cpu_online", r > 0, "bytes=%ld text=%s", r, r > 0 ? buf : "-");

    r = read_all("/proc/begonia_boot_state", buf, sizeof(buf));
    check("proc_boot_state", r > 0, "bytes=%ld", r);
    if (r > 0) log_file_snippet("boot_state", "/proc/begonia_boot_state", buf, sizeof(buf), r, 12);

    /* User-space timer sanity via timerfd + nanosleep (kernel arch timer tick). */
    int tfd = timerfd_create(CLOCK_MONOTONIC, TFD_CLOEXEC);
    check("timerfd_create", tfd >= 0, "fd=%d", tfd);
    if (tfd >= 0) {
        struct itimerspec its;
        memset(&its, 0, sizeof(its));
        its.it_value.tv_nsec = 100 * 1000 * 1000;
        int rc = timerfd_settime(tfd, 0, &its, NULL);
        uint64_t exp = 0;
        ssize_t rr = read(tfd, &exp, sizeof(exp));
        check("timerfd_expire", rc == 0 && rr == 8 && exp >= 1, "settime_rc=%d read=%zd expirations=%llu", rc, rr, (unsigned long long)exp);
        close(tfd);
    }
    struct timespec ts = { .tv_sec = 0, .tv_nsec = 150 * 1000 * 1000 };
    long long t0 = now_ms();
    nanosleep(&ts, NULL);
    long long t1 = now_ms();
    check("nanosleep_150ms", (t1 - t0) >= 149 && (t1 - t0) < 5000, "elapsed_ms=%lld", t1 - t0);

    r = read_all("/proc/interrupts", buf, sizeof(buf));
    check("proc_interrupts", r > 0 && strstr(buf, "IPI") != NULL, "bytes=%ld", r);
    if (r > 0) log_file_snippet("interrupts", "/proc/interrupts", buf, sizeof(buf), r, 8);
    r = read_all("/proc/softirqs", buf, sizeof(buf));
    check("proc_softirqs", r > 0 && strstr(buf, "TIMER") != NULL, "bytes=%ld", r);
    r = read_all("/proc/timer_list", buf, sizeof(buf));
    ev("QEMU_SMOKE_EVENT file=proc_timer_list exists=%s bytes=%ld", r >= 0 ? "yes" : "no", r > 0 ? r : 0);
    if (r > 0) log_file_snippet("timer_list", "/proc/timer_list", buf, sizeof(buf), r, 6);
    {
        DIR *wq = opendir("/sys/devices/virtual/workqueue");
        int wqn = 0;
        if (wq) {
            struct dirent *de;
            while ((de = readdir(wq)) != NULL) {
                if (de->d_name[0] != '.') wqn++;
            }
            closedir(wq);
        }
        check("sysfs_workqueue", wqn > 0, "entries=%d", wqn);
    }

    /* Fork + exec + wait: PID1 must reap its child. */
    pid_t p = fork();
    if (p == 0) {
        execl("/qtest", "qtest", (char *)NULL);
        _exit(127);
    }
    int st = 0;
    pid_t w = p > 0 ? waitpid(p, &st, 0) : -1;
    check("fork_exec_wait", w == p && WIFEXITED(st) && WEXITSTATUS(st) == 42, "child_pid=%d wait_rc=%d status=%d", (int)p, (int)w, st);

    /* Wait until after initcalls/initmem free, then read the two fixed interfaces. */
    sleep(3);
    check_fixed_proc("early");

    long long start = now_ms();
    long long end = start + (long long)duration * 1000LL;
    int last_report = -1;
    for (;;) {
        long long now = now_ms();
        if (now >= end) break;
        long long elapsed = (now - start) / 1000;
        if ((int)elapsed != last_report && ((int)elapsed % 30 == 0 || (int)elapsed < 3)) {
            log_file_snippet("boot_state", "/proc/begonia_boot_state", buf, sizeof(buf), read_all("/proc/begonia_boot_state", buf, sizeof(buf)), 1);
            ev("QEMU_SMOKE_HEARTBEAT pid=1 alive=yes elapsed_s=%lld uptime_cs=%lld rss_kb=%d", elapsed, uptime_cs(), (int)(0));
            last_report = (int)elapsed;
        }
        usleep(250000);
    }
    ev("QEMU_SMOKE_EVENT duration_elapsed requested_s=%d actual_ms=%lld", duration, now_ms() - start);

    check("still_alive_after_duration", 1, "pid=1 uptime_cs=%lld", uptime_cs());
    check_fixed_proc("late");

    r = read_all("/proc/begonia_boot_state", buf, sizeof(buf));
    check("boot_state_after_duration", r > 0, "bytes=%ld", r);

    ev("QEMU_SMOKE_END status=%s failures=%d duration_s=%d uptime_cs=%lld", failures ? "FAIL" : "PASS", failures, duration, uptime_cs());
    sync();
    sleep(1);
    syscall(SYS_reboot, 0xfee1dead, 672274793, 0x4321fedc, NULL);
    /* QEMU poweroff via PSCI should not return. */
    for (;;) pause();
    return 0;
}
