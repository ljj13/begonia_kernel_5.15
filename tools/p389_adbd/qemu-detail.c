/* QEMU guest only: use the production B3 writer, not an emulated encoder. */
#define BEGONIA_ACM_CHALLENGE_FIRST 1
#define main unused_pid1
#include "../combined_diag_initramfs/init.c"
#undef main

static int receive(void)
{
    char line[9001];
    size_t used = 0;
    unsigned char block[4096];
    for (;;) {
        ssize_t n = read(0, block, sizeof(block));
        if (n < 0 && errno == EINTR)
            continue;
        if (n <= 0)
            return 4;
        if (fwrite(block, 1, n, stdout) != (size_t)n)
            return 5;
        for (ssize_t i = 0; i < n; ++i) {
            if (!block[i] || used == sizeof(line) - 1)
                return 6;
            line[used++] = block[i];
            if (block[i] == '\n') {
                line[used] = 0;
                if (strstr(line, "|TOUCH_DETAIL_END|"))
                    return i != n - 1 || fflush(stdout);
                used = 0;
            }
        }
    }
}

static int challenge(void)
{
    static const char noise[] = "STATUS\nHE\0LLO\nHELLOX\nHEL";
    int host = open("/dev/ttyACM0", O_RDWR | O_NONBLOCK | O_NOCTTY);
    struct pollfd p = { .fd = host, .events = POLLIN };
    g_bound = true;
    for (unsigned round = 0; round < 3; ++round) {
        unsigned long long before = g_v3_seq;
        char line[2048];
        size_t used = 0;
        if (round == 2) {
            if (close(host)) return 19;
            usleep(100000);
            host = open("/dev/ttyACM0", O_RDWR | O_NONBLOCK | O_NOCTTY);
            p.fd = host;
            if (host < 0 || g_acm_fd < 0 || g_wait_hello || g_acm_sessions != 2)
                return 20;
            struct termios tio;
            if (tcgetattr(host, &tio)) return 21;
            cfmakeraw(&tio);
            if (tcsetattr(host, TCSANOW, &tio)) return 22;
        } else {
            if (host < 0 || !try_open_acm() || !g_wait_hello)
                return 10;
            log_line("QUIET_TEST");
            send_status_frame("periodic");
            if (write(host, noise, sizeof(noise)-1) != sizeof(noise)-1)
                return 11;
            for (int i = 0; i < 100 && g_cmd_len != 3; ++i) {
                usleep(5000);
                acm_poll_input();
            }
            if (g_cmd_len != 3 || g_host_seen || !g_wait_hello ||
                g_v3_seq != before || poll(&p, 1, 100) != 0)
                return 12;
        }
        const char *request = round == 0 ? "LO\nVERSION\n" : round == 1 ?
            "LO 1234567890abcdef1234567890abcdef\nVERSION\n" :
            "\nHELLO 0123456789abcdef0123456789abcdef\nVERSION\n";
        if (write(host, request, strlen(request)) != (ssize_t)strlen(request))
            return 13;
        for (int i = 0; i < 100 && g_v3_seq != before+2; ++i) {
            usleep(5000);
            acm_poll_input();
        }
        if (g_wait_hello || !g_host_seen || g_v3_seq != before+2)
            return 14;
        for (unsigned lines = 0; lines < 2+(round == 1);) {
            if (poll(&p, 1, 1000) != 1 || used == sizeof(line))
                return 15;
            ssize_t n = read(host, line+used, sizeof(line)-used);
            if (n <= 0) return 16;
            for (ssize_t i = 0; i < n; ++i)
                lines += line[used+i] == '\n';
            used += n;
        }
        if (round == 1 && line[0] != '\n') return 17;
        if (write(3, line, used) != (ssize_t)used) return 18;
        if (round != 1) acm_note_failure(EIO);
    }
    return close(host) || fflush(stdout);
}

int main(int argc, char **argv)
{
    if (getpid() == 1 || access("/sys/class/udc/dummy_udc.0", F_OK))
        return 2;
    if (argc == 2 && !strcmp(argv[1], "rx"))
        return receive();
    g_wire_proto = 3;
    if (argc == 2 && !strcmp(argv[1], "challenge"))
        return challenge();
    g_acm_fd = open("/dev/ttyGS0", O_RDWR | O_NONBLOCK | O_NOCTTY);
    if (g_acm_fd < 0)
        return 3;
    send_detail_command("TOUCH_DETAIL", "/proc/begonia_touch_diag", NULL);
    return close(g_acm_fd) || g_v3_seq < 3;
}
