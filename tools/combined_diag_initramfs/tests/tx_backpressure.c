/* Linux, from copied init source directory:
 * gcc -O2 -Wall -Wextra -Werror tests/tx_backpressure.c -o tx-test && ./tx-test
 * Exercise the actual writer with a virtual monotonic clock and tty. */
#define main diagnostic_main
#define write fake_write
#define poll fake_poll
#define clock_gettime fake_clock
#include "../init.c"
#undef main
#undef write
extern ssize_t write(int, const void *, size_t);
#undef poll
#undef clock_gettime
#include <assert.h>

static uint64_t tick = 1000;
static char wire[16384];
static size_t used, max_write = sizeof(wire);
static int interrupts, stalls, fail_after = -1;
static int failure = EIO;
static short events = POLLOUT;

int fake_clock(clockid_t id, struct timespec *ts)
{
    assert(id == CLOCK_MONOTONIC);
    ts->tv_sec = tick / 1000;
    ts->tv_nsec = (tick % 1000) * 1000000;
    return 0;
}

int fake_poll(struct pollfd *fds, nfds_t count, int ms)
{
    assert(ms > 0);
    if (!count) {
        assert(!fds && ms <= (int)B3_BURST_MS);
        tick += ms;
        return 0;
    }
    assert(count == 1 && fds);
    tick++;
    fds->revents = events;
    return 1;
}

ssize_t fake_write(int fd, const void *data, size_t n)
{
    if (fd == 1)
        return (ssize_t)n;
    assert(fd == g_acm_fd);
    if (interrupts) {
        interrupts--;
        tick++;
        errno = EINTR;
        return -1;
    }
    if (stalls) {
        stalls--;
        errno = EAGAIN;
        return -1;
    }
    if (fail_after >= 0 && used >= (size_t)fail_after) {
        if (!failure)
            return 0;
        errno = failure;
        return -1;
    }
    if (n > max_write)
        n = max_write;
    assert(n && used + n < sizeof(wire));
    memcpy(wire + used, data, n);
    used += n;
    wire[used] = 0;
    return (ssize_t)n;
}

int main(void)
{
    const char line[] = "END proto=3\n";
    const size_t len = sizeof(line) - 1;
    char golden[256], block[8192] = {0};
    g_wire_proto = 3;
    g_v3_session = 42;
    g_acm_fd = 99;
    assert(acm_write_all(line, len, 100) == (ssize_t)len);
    assert(used < sizeof(golden));
    strcpy(golden, wire);
    used = g_v3_seq = 0;
    stalls = interrupts = 3;
    max_write = 2;
    assert(acm_write_all(line, len, 100) == (ssize_t)len);
    assert(!strcmp(wire, golden));

    used = 0;
    fail_after = 2;
    assert(acm_write_all(line, len, 100) == -EIO && g_b3_resync);
    assert(g_io.sys_errno == EIO && g_io.done == 2 && g_io.shorts == 1);
    failure = ENOSPC;
    assert(acm_write_all(line, len, 100) == -ENOSPC && g_b3_resync);
    assert(!strcmp(g_io.op, "delimiter") && g_io.sys_errno == ENOSPC);
    fail_after = -1;
    acm_send_hello("acm_open");
    assert(strstr(wire, "B3\nB3|3|0000002a|4|") == wire && strstr(wire, "|HELLO|"));
    assert(!g_b3_resync);
    used = 0;
    interrupts = 100;
    assert(acm_write_raw(line, len, 5) == -ETIMEDOUT && interrupts == 95);
    interrupts = 0;
    stalls = 100;
    assert(acm_write_raw(line, len, 5) == -ETIMEDOUT && stalls == 95);
    stalls = 0;
    max_write = sizeof(wire);
    /* Cross 900 virtual seconds: each new burst starts without banked credit. */
    g_tx_bytes = 0;
    for (unsigned i = 0; i < 901; i++) {
        tick += 1000;
        uint64_t start = tick;
        size_t burst = g_tx_bytes < B3_STARTUP_BYTES ? B3_STARTUP_BURST : B3_BURST_BYTES;
        used = 0;
        assert(acm_write_raw(block, 1024, 100) == 1024);
        assert(acm_write_raw(block, 7168, 150) == 7168);
        assert(tick - start == (sizeof(block) / burst - 1) * B3_BURST_MS && used == sizeof(block));
    }
    g_wire_proto = 2;
    used = 0;
    max_write = 2;
    fail_after = 2;
    assert(acm_write_all(line, len, 100) == -ENOSPC);
    assert(g_io.sys_errno == ENOSPC && g_io.done == 2);
    used = 0;
    failure = 0;
    assert(acm_write_all(line, len, 100) == -EIO);
    assert(!strcmp(g_io.cause, "zero_write") && !g_io.sys_errno && g_io.done == 2);
    used = 0;
    g_wire_proto = 3;
    tick += 1000;
    failure = EAGAIN;
    fail_after = 4;
    assert(acm_write_all(line, len, 5) == -ETIMEDOUT && g_b3_resync);
    assert(!strcmp(g_io.cause, "deadline") && !g_io.sys_errno && g_io.done == 4);
    assert(!strcmp(wire, "B3|3"));
    events = POLLHUP;
    assert(acm_write_all(line, len, 100) == -EPIPE && g_b3_resync);
    assert(g_io.revents == POLLHUP && !g_io.sys_errno);
    int pp[2];
    assert(pipe2(pp, O_NONBLOCK) == 0);
    g_acm_fd = pp[0];
    g_wait_hello = true;
    acm_poll_input();
    assert(g_acm_fd == pp[0]);
    close(pp[1]);
    acm_poll_input();
    assert(g_acm_fd == -1 && !strcmp(g_io.cause, "eof") && !g_io.sys_errno);
    g_acm_fd = open("/dev/null", O_WRONLY);
    assert(g_acm_fd >= 0);
    acm_poll_input();
    assert(g_acm_fd == -1 && !strcmp(g_io.op, "read") && g_io.sys_errno == EBADF);
    assert(pipe2(pp, O_NONBLOCK) == 0);
    g_acm_fd = pp[0];
    fail_after = -1;
    used = 0;
    g_wire_proto = 2;
    memset(block, 'x', 1024);
    block[1023] = '\n';
    assert(write(pp[1], block, 1024) == 1024);
    acm_poll_input();
    assert(g_cmd_overflow && used == 0);
    acm_poll_input();
    assert(!g_cmd_overflow && !g_cmd_len);
    assert(used == strlen("ERR code=LINE_TOO_LONG readonly=1\n"));
    assert(!strcmp(wire, "ERR code=LINE_TOO_LONG readonly=1\n"));
    used = 0;
    failure = EIO;
    fail_after = 0;
    g_cmd_overflow = true;
    feed_host_bytes("\nPING\nresidue", 13);
    assert(g_acm_fd == -1 && !g_cmd_len && !g_cmd_overflow);
    close(pp[1]);
    puts("PASS short writes, syscall errors, synthetic errors, deadlines, torn delimiter, 901 virtual bursts, v2, EOF/read");
    return 0;
}
