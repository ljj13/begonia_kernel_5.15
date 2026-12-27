# SPDX-License-Identifier: GPL-2.0-only
"""Compile real registration and observer code with deterministic API faults."""
from pathlib import Path
import subprocess as sp
import tempfile, sys

root = Path(sys.argv[1]).resolve()
km = (root/'drivers/misc/mediatek/teei/ut_keymaster/ut_keymaster.c').read_text()
impl = (root/'drivers/soc/mediatek/begonia_android_io.c').read_text()
unit = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#include <errno.h>
#define CONFIG_BEGONIA_ANDROID_IO 1
#include <linux/begonia_android_io.h>
typedef unsigned long long u64;
static int tick;
#define ktime_get_boottime_ns() (++tick)
#define DEFINE_SPINLOCK(x) int x
#define spin_lock_irqsave(x,y) do { assert(!*(x)); *(x)=1; y=1; } while(0)
#define spin_unlock_irqrestore(x,y) do { assert(*(x) && y); *(x)=0; } while(0)
#define ARRAY_SIZE(a) (sizeof(a)/sizeof(a[0]))
#define BUILD_BUG_ON(c) _Static_assert(!(c), "labels")
#define seq_printf(m,...) do { (void)(m); assert(!io_lock); } while(0)
struct device {int i;};
struct keymaster_dev { struct {int owner;} cdev; int sem; } km_storage, *keymaster_devp;
static int keymaster_api_lock, devno, *driver_class;
static int depth, fail, events;
#define THIS_MODULE 1
#define TZ_SEMA_INIT_0(x) (*(x)=0)
#define TZ_SEMA_INIT_1(x) (*(x)=1)
#define smp_store_release(p,v) (*(p)=(v))
static int acquire(int stage) { assert(depth==stage-1); events++; if(stage==fail) return -EIO; depth++; return 0; }
static void drop(int stage) { assert(depth==stage); depth--; }
#define alloc_chrdev_region(...) acquire(1)
#define class_create(...) (acquire(2) ? NULL : &devno)
#define cdev_init(...) ((void)0)
#define cdev_add(...) acquire(3)
#define device_create(...) (acquire(4) ? NULL : (struct device *)&devno)
#define IS_ERR(p) (!(p))
#define PTR_ERR(p) (-EIO)
#define device_destroy(...) drop(4)
#define cdev_del(...) drop(3)
#define class_destroy(...) drop(2)
#define unregister_chrdev_region(...) drop(1)
'''
unit += impl[impl.index('static const char'):]
unit += km[km.index('static int km_register'):km.index('MODULE_AUTHOR')]
unit += r'''
int main(void) {
 int calls=0;
 for (fail=1; fail<=4; fail++) {
  events=0;
  assert(keymaster_init()==-EIO && depth==0 && events==fail);
  assert(!keymaster_devp && !keymaster_api_lock);
 }
 assert(!keymaster_init() && keymaster_devp && depth==4);
 keymaster_exit(); assert(!keymaster_devp && !depth);
 assert(results[BIO_KM_NODE].ok==1 && results[BIO_KM_NODE].failed==4);
 assert(results[BIO_KM_NODE].last_error==-EIO);
 assert(begonia_io_result(BIO_ION_ALLOC, ++calls)==1 && calls==1);
 assert(begonia_io_result(BIO_FFS_BIND, -ENODEV)==-ENODEV);
 assert(!results[BIO_KM_SEND].ok && !results[BIO_KM_SEND].failed);
 begonia_io_record(BIO_STAGES,0); begonia_io_record((enum bio_stage)-1,0);
 assert(tick==7); begonia_io_show(NULL);
 puts("PASS: four registration faults, reverse teardown, readiness gate, aggregate return semantics");
}
'''
with tempfile.TemporaryDirectory() as temp:
    f = Path(temp)/'test.c'; f.write_text(unit)
    sp.run(['gcc','-std=gnu11','-fsanitize=undefined','-Wall','-Werror','-Wno-unused-but-set-variable','-I'+str(root/'include'),str(f),'-o',temp+'/test'],check=True)
    sp.run([temp+'/test'],check=True)
