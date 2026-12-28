# SPDX-License-Identifier: GPL-2.0-only
"""Exercise IRQ control flow only. Mock transport and sink, no chip or point evidence."""
import subprocess, sys, tempfile
from pathlib import Path
s = (Path(sys.argv[1]) / 'drivers/input/touchscreen/novatek/nvt_ts_spi.c').read_text()
irq = s[s.index('static void nvt_cancel_contacts_locked('):s.index('/* The two normalized')]
pre = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
typedef unsigned char u8;
typedef int irqreturn_t;
#define IRQ_HANDLED 1
#define NVT_POINT_DATA_LEN 65
#define IS_ENABLED(x) split
struct nvt_ts_data { int irq, lock, input_dev; unsigned max_fingers;
 bool contacts_live, first_input_delivered, removing, suspended, irq_masked, chip_id_valid, fw_loaded; };
struct nvt_touch_frame { int unused; };
struct nvt_input_sink { int ctx,slot,slot_state,report_abs,key,sync; };
enum {nvt_sink_slot,nvt_sink_slot_state,nvt_sink_abs,nvt_sink_key,nvt_sink_sync};
static int split,kind,errors,syncs,first,reads,keys;
static unsigned slots;
#define lockdep_assert_held(l) assert(*(l))
#define mutex_lock(l) do {assert(!*(l));*(l)=1;} while(0)
#define mutex_unlock(l) do {assert(*(l));*(l)=0;} while(0)
#define input_mt_slot(d,i) assert((i)==slots && ts->lock)
#define input_mt_report_slot_state(d,t,b) do {assert(!(b));slots++;} while(0)
#define input_report_key(d,k,b) do {assert(!(b));keys++;} while(0)
#define input_sync(d) do {assert(slots==ts->max_fingers);syncs++;} while(0)
#define nvt_read_locked(...) (reads++,kind==0?-1:0)
#define nvt_decode_irq(a,b,c,d,e,f) ((void)(f),kind==1?-1:kind==3?0:1)
#define nvt_touch_emit(f,s,n) ((void)(s),kind==2?-1:0)
#define begonia_touch_diag_note_error(...) errors++
#define begonia_touch_diag_note_frame(...) ((void)0)
#define begonia_touch_diag_stage_result(...) first++
#define dev_err_ratelimited(...) ((void)0)
'''
post = r'''
int main(void){
 int count=0;
 for(split=0;split<2;split++)for(unsigned n=1;n<=10;n++)for(int v=0;v<15625;v++){
  struct nvt_ts_data t={.irq=7,.max_fingers=n,.chip_id_valid=true,.fw_loaded=true};
  bool live=false,seen=false;int code=v;
  for(int j=0;j<6;j++){
   kind=code%5;code/=5;reads=errors=slots=syncs=first=keys=0;
   bool cancel=split && live && kind<3;
   assert(nvt_ts_irq_thread(7,&t)==IRQ_HANDLED && !t.lock);
   assert(reads==1 && errors==(kind<3) && syncs==cancel && keys==cancel);
   assert(slots==(cancel?n:0) && first==(!seen && kind==4));
   if(kind>=3)live=kind==4;else if(split)live=false;
   seen|=kind==4;assert(t.contacts_live==live && t.first_input_delivered==seen);
  }
  count++;
 }
 for(int m=1;m<64;m++){
  struct nvt_ts_data t={.irq=7,.max_fingers=10,.chip_id_valid=!(m&1),.fw_loaded=!(m&2),
   .removing=!!(m&4),.suspended=!!(m&8),.irq_masked=!!(m&16),.contacts_live=true};
  split=1;kind=0;reads=syncs=0;nvt_ts_irq_thread(m&32?8:7,&t);
  assert(!reads && !syncs && t.contacts_live && !t.lock);
 }
 printf("PASS %d six-event IRQ sequences and 63 gated states (control flow only)\n",count);
}
'''
with tempfile.TemporaryDirectory() as tmp:
    exe = Path(tmp) / 'irq'
    subprocess.run(['gcc','-Wall','-Wextra','-Werror','-O2','-fsanitize=address,undefined','-fno-sanitize-recover=all','-no-pie','-x','c','-','-o',exe],input=pre+irq+post,text=True,check=True)
    subprocess.run([exe],check=True)
