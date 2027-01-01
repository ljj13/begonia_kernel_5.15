#!/usr/bin/env python3
"""Run the actual Novatek download loops with a disappearing CSOT publication."""
from pathlib import Path
import subprocess, tempfile, sys
root=Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).resolve().parents[2]/'kernel/src'
s=(root/'drivers/input/touchscreen/novatek/nvt_ts_spi.c').read_text()
def fn(sig):
    i=s.index(sig)
    return s[i:s.index('\n}',i)+2]+'\n'
body=fn('static inline bool nvt_panel_current(')+''.join(fn('static int nvt_'+name+'_locked(') for name in ('write_sram','write_firmware','download_firmware'))
pre=r'''
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdint.h>
#include <string.h>
#define CONFIG_BEGONIA_NVT_SPLIT 1
#define BEGONIA_LOCKDOWN_SIZE 8
#define NVT_RESET_STATE_INIT 0
#define min_t(t,a,b) ((a)<(b)?(a):(b))
#define dev_err(...) ((void)0)
#define dev_info(...) ((void)0)
typedef uint32_t u32;
typedef uint8_t u8;
struct nvt_ts_data {int split;u8 measured_panel[8];};
struct firmware {const u8 *data;size_t size;};
struct nvt_part {u32 sram_addr,size,bin_addr;};
struct nvt_fw_pkg {unsigned nr_parts;struct nvt_part *parts;struct firmware *fw;};
static int cut,mode,step,waits,io_fail,calls;
static u8 image[21];
static int begonia_panel_get_lockdown(u8 *p,size_t n){
 assert(n==8);memset(p,0,n);calls++;
 if(cut>=0 && step>=cut){if(mode==8)return -ENODEV;p[mode]=1;}
 return 0;
}
static int action(void){step++;return io_fail==step?-EIO:0;}
#define nvt_bootloader_reset_locked(t) action()
#define nvt_set_bld_hw_crc_locked(t,p) action()
#define nvt_bld_crc_enable_locked(t) action()
#define nvt_fw_crc_enable_locked(t) action()
#define nvt_boot_ready_locked(t) action()
#define nvt_check_reset_state_locked(t,s) action()
#define msleep(n) do {assert(n==20);waits++;}while(0)
#define nvt_split_limit(s) 4u
#define nvt_split_region(a,b) 0
#define begonia_touch_diag_note_xfer(r,rc,n,a) assert((a)==(n))
static int nvt_split_sram(int *s,u32 addr,const u8 *p,u32 len,unsigned *actual){
 assert(s && p>=image && p+len<=image+sizeof(image));
 unsigned off=p-image;
 assert(addr==(off<11?0x100:0x200-11)+off);
 assert(len==(off==8?3:off==19?2:4));*actual=len+4;return action();
}
'''
main=r'''
int main(void){
 struct nvt_ts_data ts={0};struct firmware fw={image,sizeof(image)};
 struct nvt_part parts[]={{0x100,10,0},{0,0,0},{0x200,9,11}};
 struct nvt_fw_pkg pkg={3,parts,&fw};
 /* reset, six chunks, CRC setup, two enables, boot, reset-state */
 for(mode=0;mode<=8;mode++)for(cut=0;cut<=12;cut++){
  step=waits=calls=0;int rc=nvt_download_firmware_locked(&ts,&pkg);
  if(rc!=-ESTALE || step!=cut || waits)
   fprintf(stderr,"mode=%d cut=%d step=%d rc=%d waits=%d\n",mode,cut,step,rc,waits);
  assert(rc==-ESTALE && step==cut && !waits);
 }
 cut=-1;step=waits=calls=0;
 assert(!nvt_download_firmware_locked(&ts,&pkg) && step==12 && !waits);
 for(io_fail=1;io_fail<=12;io_fail++){
  step=waits=calls=0;assert(!nvt_download_firmware_locked(&ts,&pkg));
  assert(step==io_fail+12 && waits==1);
  /* Panel disappeared during a failing operation: one ordinary backoff,
     but no reset after it, even on the first attempt. */
  cut=io_fail;mode=8;step=waits=calls=0;
  assert(nvt_download_firmware_locked(&ts,&pkg)==-ESTALE);
  assert(step==cut && waits==1);cut=-1;
 }
 puts("PASS 117 panel-loss boundaries, clean download, 12 transient and 12 combined failures");
}
'''
with tempfile.TemporaryDirectory() as d:
    exe=Path(d)/'guard'
    subprocess.run(['cc','-Wall','-Wextra','-Werror','-fsanitize=undefined','-DCONFIG_BEGONIA_E72_PANEL','-x','c','-','-o',exe],input=pre+body+main,text=True,check=True)
    subprocess.run([exe],check=True)
