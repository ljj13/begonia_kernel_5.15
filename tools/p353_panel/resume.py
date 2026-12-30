# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import subprocess,sys,tempfile
s=(Path(sys.argv[1])/'drivers/input/touchscreen/novatek/nvt_ts_spi.c').read_text()
body=s[s.index('static int nvt_wait_panel_locked('):s.index('static void nvt_sink_slot(')]
pre=r'''
#include <errno.h>
#include <string.h>
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#define CONFIG_BEGONIA_E72_PANEL 1
#define BEGONIA_LOCKDOWN_SIZE 8
#define EPROBE_DEFER 517
typedef unsigned char u8;
struct work_struct {int dummy;};
struct nvt_ts_data {struct {struct work_struct work;}fw_work;int lock,fw_wq,irq,panel_waits;bool removing,suspended,irq_masked,fw_loaded,chip_id_valid,first_input_delivered;u8 measured_panel[8];} t;
static int status,queued,attempts,loads,enabled,changed,busy,auto_update=1;
static u8 live[8];
#define container_of(w,type,m) (&t)
#define lockdep_assert_held(x) assert(*(x)==1)
#define mutex_lock(x) assert(!(*(x))++)
#define mutex_unlock(x) assert((*(x))--==1)
#define queue_delayed_work(q,w,n) (assert((n)==100),queued++,!busy)
#define msecs_to_jiffies(n) (n)
#define begonia_touch_diag_set_ladder(...)
#define begonia_touch_diag_stage_begin(...)
#define begonia_touch_diag_stage_result(...)
#define begonia_touch_diag_reset_stage(...)
#define begonia_touch_diag_set_firmware(...)
#define begonia_touch_diag_set_irq(...)
#define dev_info(...)
#define dev_err(...)
#define nvt_reset_for_id_locked(ts) (attempts++,0)
#define nvt_identify_chip_locked(ts) ((ts)->chip_id_valid=true,0)
#define nvt_firmware_gate(valid) ((valid)?0:-ENODEV)
#define nvt_update_firmware_locked(ts,f) (loads++,0)
#define nvt_panel_current(ts) (!changed)
#define enable_irq(n) enabled++
static int begonia_panel_get_lockdown(u8*out,int len){assert(len==8);memcpy(out,live,len);return status;}
#ifdef CONFIG_BEGONIA_E72_PANEL
'''
post=r'''
static void run(void){nvt_fw_work_fn(&t.fw_work.work);assert(!t.lock);}
static void reset(void){memset(&t,0,sizeof(t));t.irq_masked=true;status=queued=attempts=loads=enabled=changed=busy=0;}
int main(void){
 for(int n=0;n<=50;n++)for(int x=0;x<2;x++){
  reset();status=-EPROBE_DEFER;for(int i=0;i<n;i++)run();assert(queued==n&&!attempts&&!loads&&!enabled);
  status=0;changed=x;run();assert(attempts==1&&loads==1&&enabled==!x&&t.irq_masked==x&&t.fw_loaded==!x);
 }
 reset();status=-EPROBE_DEFER;for(int i=0;i<51;i++)run();assert(queued==50&&!attempts&&!enabled);
 for(int j=0;j<8;j++)for(int i=1;i<256;i++){reset();live[j]=i;run();assert(!queued&&!attempts&&!enabled);live[j]=0;}
 reset();status=-EIO;run();assert(!attempts&&!queued);reset();status=-EPROBE_DEFER;busy=1;run();assert(!t.panel_waits&&!attempts);
 reset();t.suspended=true;run();t.suspended=false;t.removing=true;run();assert(!queued&&!attempts);
 puts("PASS 102 readiness/late invalidation, 2040 changed identities, timeout, queue refusal, I/O failure, suspend and removal");
}
'''
with tempfile.TemporaryDirectory() as d:
    exe=Path(d)/'wait'
    subprocess.run(['cc','-Wall','-Werror','-O2','-no-pie','-fsanitize=address,undefined','-x','c','-','-o',exe],input=pre+body+post,text=True,check=True)
    subprocess.run([exe],check=True)
