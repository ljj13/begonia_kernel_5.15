#!/usr/bin/env python3
"""Exercise the actual PID1 timeout/request loop with no mounts or power calls.

Run under WSL: python3 -B tests/fast_timeout_retry.py ~/projects/p3141pid
Only the temporary translation unit substitutes RTC/clock/power/USB operations.
"""
from pathlib import Path
import subprocess
import sys

SOURCE = Path(__file__).resolve().parents[1] / 'init.c'
STUB = r'''
#include <assert.h>
static unsigned step, scenario, probes, writes, unbinds;
static int peer;
static const char *reply;
static int fake_open(const char *p, int flags) {
    assert(!strcmp(p,"/sys/class/rtc/rtc0/device/begonia_fast_ready"));
    assert(flags == (O_RDONLY | O_CLOEXEC));
    probes++;
    if (!reply) {errno = ENOENT; return -1;}
    return 100;
}
static ssize_t fake_read(int fd, char *buf, size_t size) {
    assert(fd == 100 && size >= strlen(reply));
    memcpy(buf, reply, strlen(reply));
    return strlen(reply);
}
static long fake_power(long nr, unsigned a, unsigned b, unsigned cmd, const char *arg) {
    assert(power_sent && nr == SYS_reboot && a == LINUX_REBOOT_MAGIC1 && b == LINUX_REBOOT_MAGIC2);
    assert(cmd == LINUX_REBOOT_CMD_RESTART2 && !strcmp(arg,"bootloader"));
    assert(reply && !strcmp(reply,"ready\n") && unbinds == 1 && !writes);
    writes++;
    return -1; /* A returned syscall must never lead to a second dispatch. */
}
#define getpid() (scenario == 4 ? 2 : 1)
#define open fake_open
#define read fake_read
#define close(fd) ((fd)==100 ? 0 : close(fd))
#define syscall fake_power
#define reboot(cmd) (abort(), -1)
#define log_line(...) ((void)0)
#define record_event(...) ((void)0)
#define unbind_gadget(...) (++unbinds)
#ifdef DIAG_FAST_TIMEOUT_DIRECT
#define acm_send_end(...) assert(scenario < 5 && scenario != 2)
#define emit_full_diagnostics(...) abort()
#define update_emergency_snapshot(...) assert(scenario < 5 && scenario != 2)
#else
#define acm_send_end(...) ((void)0)
#define emit_full_diagnostics(...) ((void)0)
#define update_emergency_snapshot(...) ((void)0)
#endif
#define dash_sync() ((void)0)
#define acm_poll_input() ((void)0)
#define log_status_line() ((void)0)
#define reap_diag_children() ((void)0)
#define mono_ms() ((uint64_t)step * 1000)
#define usleep(...) ((void)0)
#define clock_nanosleep(...) 0
'''
START = r'''
    int pair[2];
    assert(argc == 2 && !socketpair(AF_UNIX, SOCK_SEQPACKET, 0, pair));
    scenario = atoi(argv[1]);
    adb_request = pair[0]; peer = pair[1];
    g_action = ACT_FAST;
    g_host_seen = scenario == 0 || scenario == 2 || scenario == 5 || scenario == 7;
    if (scenario >= 5) {
        close(peer); /* no ADB peer */
        reply = scenario == 7 ? NULL : "ready\n";
    }
    g_host_timeout_s = 1;
    g_timeout_s = 3;
    deadline_ms = 3000;
    next_tick_ms = UINT64_MAX; last_full_ms = 0;
    g_acm_fd = -1;
    for (;;) {
        ++step;
        if (scenario >= 5) {
            unsigned due = scenario == 5 ? 1 : 3;
            if (step <= due) assert(!unbinds && !writes);
            if (step == due + 1) {
                assert(adb_request == -1 && g_timed_out);
                assert(probes == (scenario == 7 ? 2 : 1));
                assert(writes == (scenario != 7) && unbinds == writes);
                assert(g_action == (scenario == 7 ? ACT_FAST : ACT_STAY));
            }
            if (step == 9) {
                assert(writes == (scenario != 7) && unbinds == writes);
                return 0;
            }
        } else {
        if (step == 2 && g_host_seen) {
            assert(probes == 1 && !unbinds && !writes);
            g_host_timed_out = false; /* resumed ACM cannot re-arm */
            g_last_host_rx_ms = 1000;
        }
        if (step == 3 && scenario == 2) reply = "ready\n";
        if (step == 4 && scenario != 2) {
            assert(!unbinds && !writes && g_timed_out && g_action == ACT_FAST);
            assert(probes == (scenario == 0 ? 2 : 1));
            g_host_seen = true;
            g_host_timed_out = false;
            reply = "ready\n"; /* no implicit retry even on readiness */
        }
        if (step == 5 && scenario != 2) {
            assert(!unbinds && !writes && adb_request >= 0);
            reply = "ready\nx";
            assert(send(peer,"B",1,0) == 1);
        }
        if (step == 6 && scenario != 2) {
            assert(!unbinds && !writes && adb_request >= 0);
            reply = scenario == 3 ? NULL : "ready\n";
            assert(send(peer,"B",1,0) == 1);
        }
        if (step == 9) {
            assert(probes == (scenario == 2 ? 2 : scenario == 0 ? 4 : 3));
            assert(writes == (scenario < 3) && unbinds == writes && power_sent == !!writes);
            return 0;
        }
        }
'''


def run(out,direct=False):
    out.mkdir(parents=True, exist_ok=True)
    original = SOURCE.read_text()
    before, ready = original.split('static bool exit_ready(enum power_action action)\n')
    prefix, body = ready.split('    (void)argc;\n    (void)argv;\n    g_start_ms = mono_ms();')
    _, loop = body.split('    for (;;) {\n        uint64_t now, wake;')
    test = before + STUB + 'static bool exit_ready(enum power_action action)\n' + prefix + START + '\n        uint64_t now, wake;' + loop
    source = out / 'retry.c'
    exe = out / ('direct' if direct else 'retry')
    source.write_text(test)
    subprocess.run(['aarch64-linux-gnu-gcc', '-std=gnu11', '-O2', '-static', '-no-pie',
                    '-DDIAG_FAST_LAB', '-DDIAG_USB_MODE=2', '-DBEGONIA_ACM_CHALLENGE_FIRST',
                    '-DDIAG_FAST_TIMEOUT_RETRY', *(['-DDIAG_FAST_TIMEOUT_DIRECT'] if direct else []),
                    '-I', SOURCE.parent, source, '-o', exe], check=True)
    cases = ['host+boot then B', 'boot then B', 'host then ready boot','RTC absent', 'not PID1']
    if direct:
        cases += ['ADB lost: host deadline','ADB lost: boot deadline','ADB lost: RTC denied twice']
    for i, name in enumerate(cases):
        subprocess.run(['qemu-aarch64-static', exe, str(i)], check=True, timeout=5, cwd=out)
        print('PASS', name)


if __name__ == '__main__':
    run(Path(sys.argv[1]).resolve())
    run(Path(sys.argv[1]).resolve(),True)
