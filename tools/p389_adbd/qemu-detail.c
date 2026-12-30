/* QEMU guest only: use the production B3 writer, not an emulated encoder. */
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

int main(int argc, char **argv)
{
    if (getpid() == 1 || access("/sys/class/udc/dummy_udc.0", F_OK))
        return 2;
    if (argc == 2 && !strcmp(argv[1], "rx"))
        return receive();
    g_wire_proto = 3;
    g_acm_fd = open("/dev/ttyGS0", O_RDWR | O_NONBLOCK | O_NOCTTY);
    if (g_acm_fd < 0)
        return 3;
    send_detail_command("TOUCH_DETAIL", "/proc/begonia_touch_diag", NULL);
    return close(g_acm_fd) || g_v3_seq < 3;
}
