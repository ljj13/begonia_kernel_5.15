#!/usr/bin/env python3
"""Exercise PID1 readiness without issuing a reboot or accessing any device."""
import subprocess, tempfile
from pathlib import Path
s = (Path(__file__).resolve().parents[1] / 'combined_diag_initramfs/init.c').read_text()
body = s[s.index('static bool exit_ready('):s.index('static bool do_power_action(')]
with tempfile.TemporaryDirectory() as tmp:
    c = Path(tmp)/'check.c'
    c.write_text(r'''
#include <assert.h>
#include <stdbool.h>
#include <string.h>
#include <errno.h>
#include <fcntl.h>
#include <unistd.h>
#define DIAG_FAST_LAB
#define log_line(...) ((void)err)
static int pid=1, power_sent, rc, opens, closes;
static const char *answer;
enum power_action { ACT_FAST, ACT_REBOOT };
#define getpid() pid
static int fake_open(const char *name, int flags) {
    assert(!strcmp(name,"/sys/class/rtc/rtc0/device/begonia_fast_ready"));
    assert(flags==(O_RDONLY|O_CLOEXEC)); ++opens; return answer ? 7 : -1;
}
static ssize_t fake_read(int fd, void *buf, size_t size) {
    assert(fd==7 && size>=8); if(rc>0)memcpy(buf,answer,rc);return rc;
}
#define open fake_open
#define read fake_read
#define close(fd) (++closes)
''' + body + r'''
int main(void) {
    assert(exit_ready(ACT_REBOOT) && !opens);
    assert(!exit_ready(ACT_FAST) && !closes);
    answer="ready\nx";
    for(rc=-1;rc<=7;++rc)assert(exit_ready(ACT_FAST)==(rc==6));
    rc=6;answer="READY\n";assert(!exit_ready(ACT_FAST));
    answer="ready\n";pid=2;assert(!exit_ready(ACT_FAST));
    pid=1;power_sent=1;assert(!exit_ready(ACT_FAST));assert(closes==opens-1);
}
''')
    binary = c.with_suffix('')
    subprocess.run(['cc','-Wall','-Wextra','-Werror',c,'-o',binary],check=True)
    subprocess.run([binary],check=True)
    print('PID1 readiness exact token, read failure, notifier absent, one-shot and ordinary exit PASS')
