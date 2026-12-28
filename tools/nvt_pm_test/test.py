# SPDX-License-Identifier: GPL-2.0-only
"""Compile the actual Novatek PM callbacks with faulting host boundaries."""
from pathlib import Path
import subprocess
import sys
import tempfile

source = (Path(sys.argv[1]) / 'drivers/input/touchscreen/novatek/nvt_ts_spi.c').read_text()
callbacks = source[source.index('static int nvt_pm_restart_locked('):source.index('static const struct dev_pm_ops nvt_ts_pm_ops')]
pre = r'''
#include <stdbool.h>
#include <errno.h>
#include <assert.h>
#include <stdio.h>
struct nvt_ts_data {
    bool suspended, removing, irq_masked, chip_id_valid, fw_loaded, contacts_live;
    int park_error, irq, lock, fw_work, max_fingers;
    void *fw_wq;
};
struct device { struct nvt_ts_data *ts; };
#define dev_get_drvdata(d) ((d)->ts)
#define dev_err(dev,fmt,a,b) do { (void)(a); (void)(b); } while(0)
#define dev_warn(...) ((void)0)
#define begonia_touch_diag_reset_stage(...) ((void)0)
#define begonia_touch_diag_set_ladder(...) ((void)0)
#define begonia_touch_diag_set_irq(...) ((void)0)
#define lockdep_assert_held(l) assert(*(l)==1)
#define mutex_lock(l) do { assert(!*(l)); *(l)=1; } while (0)
#define mutex_unlock(l) do { assert(*(l)); *(l)=0; } while (0)
#define cancel_delayed_work_sync(w) do { assert(!t.lock); *(w)=0; } while (0)
#define input_mt_slot(dev,i) assert((i)==slots)
#define input_mt_report_slot_state(dev,tool,state) do { assert(!(state)); slots++; } while(0)
#define input_report_key(dev,key,state) assert(!(state))
#define input_sync(dev) do { assert(slots==t.max_fingers); syncs++; } while (0)
#define NVT_EVENT_BUF_ADDR 0x100
#define NVT_EVENT_HOST_CMD 0x50
static struct nvt_ts_data t;
static bool auto_update;
static int sleep_rc,active_rc,park_rc,busy,slots,syncs,masks,queues,parks,activations;
static void disable_irq_nosync(int irq) { assert(irq==7 && t.lock && !t.irq_masked); masks++; }
static int nvt_write_addr_locked(struct nvt_ts_data *p,int addr,int val) {
    assert(p==&t && p->lock && p->irq_masked && p->suspended && p->fw_loaded);
    assert(addr==0x150 && val==0x11); return sleep_rc;
}
static void isolated(struct nvt_ts_data *p) {
    assert(p==&t && p->lock && p->irq_masked && p->suspended && !p->fw_loaded && !p->chip_id_valid);
}
static int nvt_pinctrl_set_suspend(struct nvt_ts_data *p) { isolated(p); parks++; return park_rc; }
static int nvt_pinctrl_set_active(struct nvt_ts_data *p) { isolated(p); activations++; return active_rc; }
static bool queue_delayed_work(void *q,int *w,int delay) {
    isolated(&t); assert(q && !delay && auto_update && activations && !active_rc);
    queues++; if (busy) return false;
    *w=1; return true;
}
'''
post = r'''
int main(void) {
    struct device d={&t};
    for(int i=0;i<128;i++) {
        int loaded=!!(i&1);
        t=(struct nvt_ts_data){.irq=7,.max_fingers=10,.fw_loaded=loaded,.chip_id_valid=true,
            .fw_wq=(i&2)?NULL:&d,.irq_masked=!loaded,.fw_work=!loaded};
        slots=syncs=masks=queues=parks=activations=0;
        auto_update=loaded || (i&4);
        sleep_rc=(i&8)?-ETIMEDOUT:0;
        park_rc=(i&16)?-EIO:0;
        active_rc=(i&32)?-EINVAL:0;
        busy=i&64;
        int err=(loaded && sleep_rc)?sleep_rc:park_rc;
        int restart=active_rc?active_rc:!auto_update?0:!t.fw_wq?-ENODEV:busy?-EBUSY:0;
        assert(nvt_ts_suspend(&d)==err && !t.lock && t.irq_masked);
        assert(!t.chip_id_valid && !t.fw_loaded && slots==10*loaded && masks==loaded && syncs==loaded);
        assert(activations==!!err);
        if (!err) {
            assert(t.suspended && !t.fw_work && parks==1);
            assert(!nvt_ts_suspend(&d) && parks==1);
            assert(nvt_ts_resume(&d)==restart);
        }
        assert(activations==1 && queues==(auto_update && t.fw_wq && !active_rc));
        assert(!t.lock && t.suspended==!!restart && t.irq_masked && t.fw_work==(!restart && auto_update));
        if (restart) {
            assert(t.park_error==park_rc && parks==(loaded && sleep_rc?1:2));
            assert(nvt_ts_suspend(&d)==park_rc && !t.fw_work);
            active_rc=busy=0; t.fw_wq=&d;
            assert(!nvt_ts_resume(&d) && !t.park_error && !t.suspended);
        }
        int q=queues;
        assert(!nvt_ts_resume(&d) && queues==q && t.irq_masked && !t.lock);
        t.removing=true;
        assert(nvt_ts_resume(&d)==-ENODEV && nvt_ts_suspend(&d)==-ENODEV && !t.lock);
    }
    d.ts=NULL;
    assert(!nvt_ts_suspend(&d) && !nvt_ts_resume(&d));
    puts("PASS: 128 PM combinations, abort/repark/retry, slot release, IRQ isolation, removal and absent device");
}
'''
with tempfile.TemporaryDirectory() as tmp:
    exe = Path(tmp) / 'test'
    subprocess.run(['gcc', '-std=gnu11', '-Werror', '-Wall', '-Wextra', '-O1',
                    '-fsanitize=address,undefined', '-fno-sanitize-recover=all', '-no-pie',
                    '-x', 'c', '-', '-o', exe], input=pre+callbacks+post, text=True, check=True)
    subprocess.run([exe], check=True)
