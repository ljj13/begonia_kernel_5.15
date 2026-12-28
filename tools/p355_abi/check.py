#!/usr/bin/env python3
"""Offline: python3 tools/p355_abi/check.py (Linux/WSL, clang + Linux UAPI)."""
from pathlib import Path
import subprocess
import tempfile

src = Path(__file__).resolve().parents[2] / 'kernel/src/drivers'
tee = src / 'misc/mediatek/teei'
soc = src / 'soc/mediatek'
cc = ['clang', '-std=gnu11', '-Wall', '-Werror', '-I', str(soc),
      '-I', str(tee / 'common/include')]


def function(path, signature):
    text = path.read_text()
    start = text.index(signature)
    return text[start:text.index('\n}', start) + 2] + '\n'


layout = '''
#include <asm-generic/ioctl.h>
typedef unsigned int __u32;
#include "teei_ioc.h"
_Static_assert(sizeof(struct init_param) == 1000, "size");
_Static_assert(__builtin_offsetof(struct init_param, uuid_count) == 992, "count");
_Static_assert(__builtin_offsetof(struct init_param, flag) == 996, "flag");
_Static_assert(TEEI_CONFIG_IOCTL_INIT_TEEI == 0xc3e85403U, "init");
_Static_assert(TEEI_CONFIG_IOCTL_UNLOCK == 0xc0045404U, "unlock");
'''
for target in ['armv7a-linux-androideabi', 'aarch64-linux-android']:
    subprocess.run(cc + ['-target', target, '-isystem', '/usr/include',
                         '-fsyntax-only', '-x', 'c', '-'], input=layout,
                   text=True, check=True)
    print('PASS', target, 'config ABI')

harness = layout + r'''
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include "begonia_android_obs_core.h"
struct file;
static int busy, boots, loads, fail_copy, unlocks, boot_rc;
static int teei_bound = 1, teei_init_rc = -ENODATA;
static unsigned int teei_flags;
#define TEEI_BOOT_OK 0
#define ARRAY_SIZE(x) (sizeof(x)/sizeof((x)[0]))
#define mutex_trylock(x) (!busy && (busy=1))
#define mutex_unlock(x) (busy=0)
#define complete(x) (++unlocks)
#define smp_load_acquire(p) (*(p))
#define smp_store_release(p,v) (*(p)=(v))
#define WRITE_ONCE(x,v) ((x)=(v))
#define IMSG_ERROR(...) ((void)0)
#define TEEI_BOOT_FOOTPRINT(x) ((void)0)
#define pr_info(...) ((void)0)
#define init_teei_framework() (++boots, boot_rc)
#define tz_load_ta_by_str(x) (++loads)
#define tz_load_drv_by_str(x) (++loads)
#define copy_from_user(d,s,n) (memcpy(d,s,n),0)
#define copy_to_user(d,s,n) (fail_copy ? 1 : (memcpy(d,s,n),0))
''' + function(tee / 'tz_driver/teei_client_main.c', 'static long teei_config_ioctl(') + r'''
#undef pr_info
typedef unsigned long long u64;
struct kmsg_dumper;
enum kmsg_dump_reason { TEST };
static struct aobs_ring aobs_ringbuf;
static struct aobs_event event;
static u64 aobs_boot_id = 1, seen;
static char header[512];
static int locks, stop_at, lines;
#define spin_trylock_irqsave(l,f) ((f)=0, ++locks != stop_at && !busy)
#define spin_unlock_irqrestore(l,f) ((void)(f))
#define pr_info(...) do { lines++; if (!header[0]) snprintf(header,sizeof(header),__VA_ARGS__); } while (0)
static void aobs_emit_console(struct aobs_event *ev) {
    assert(ev->seq == ++seen);
    if (seen == 1) aobs_ring_push(&aobs_ringbuf, &event);
}
''' + function(soc / 'begonia_android_obs.c', 'static void aobs_kmsg_dumper(') + r'''
int main(void) {
    struct init_param p = {.uuid_count=1};
    #define init() teei_config_ioctl(NULL, TEEI_CONFIG_IOCTL_INIT_TEEI, (unsigned long)&p)
    busy = 1;
    assert(init() == -EBUSY);
    assert(!teei_config_ioctl(NULL, TEEI_CONFIG_IOCTL_UNLOCK, 0) && unlocks == 1);
    busy = 0;
    teei_bound = 0;
    assert(init() == -ENODEV);
    teei_bound = 1;
    p.uuid_count = 31;
    assert(init() == -EINVAL && !boots);
    p.uuid_count = 1;
    fail_copy = 1;
    assert(init() == -EFAULT && p.flag == 0);
    fail_copy = 0;
    assert(!init() && p.flag == 1 && boots == 1 && loads == 1);
    p.flag = 8;
    assert(!init() && p.flag == 1 && boots == 1 && loads == 1);
    teei_flags = 0;
    teei_init_rc = -ENODATA;
    boot_rc = 4;
    assert(init() == 4 && init() == 4 && boots == 2 && loads == 1);
    puts("PASS INIT success retry, fault, failure, validation, contention, UNLOCK");
    aobs_ring_init(&aobs_ringbuf);
    event.boot_ns = 123456789012345ULL;
    for (int i=0;i<AOBS_RING;i++) aobs_ring_push(&aobs_ringbuf, &event);
    busy = 1;
    aobs_kmsg_dumper(NULL, TEST);
    assert(locks == 1 && !header[0]);
    busy = 0;
    stop_at = 3;
    aobs_kmsg_dumper(NULL, TEST);
    assert(lines == 1 && !seen);
    header[0] = 0;
    aobs_kmsg_dumper(NULL, TEST);
    assert(lines == 3);
    assert(strstr(header,"last_seq=512 first_ns=123456789012345 last_ns=123456789012345\n"));
    assert(seen == AOBS_RING);
    assert(!aobs_ring_get_seq(&aobs_ringbuf, 1, &event));
    assert(!aobs_ring_get_seq(&aobs_ringbuf, AOBS_RING+2, &event));
    puts("PASS dump header, lock contention, concurrent wrap and window bounds");
}
'''
with tempfile.TemporaryDirectory() as tmp:
    exe = Path(tmp) / 'test'
    subprocess.run(cc + ['-x', 'c', '-', '-o', str(exe)], input=harness,
                   text=True, check=True)
    subprocess.run([exe], check=True)
