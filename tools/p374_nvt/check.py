# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import subprocess, tempfile, sys
root = Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).resolve().parents[2]/'kernel/src'
s=(root/'drivers/input/touchscreen/novatek/nvt_ts_spi.c').read_text()
code=r'''
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
#define NVT_EVENT_BUF_ADDR 0x10000
#define NVT_EVENT_PROJECTID 0x22
#define NVT_EVENT_FWINFO 0x33
#define NVT_DEFAULT_MAX_X 1080
#define NVT_DEFAULT_MAX_Y 2340
#define dev_err(...) ((void)0)
#define dev_info(...) ((void)0)
#define msleep(x) ((void)0)
struct nvt_ts_data {u8 chip_id[6],probe_trim[6];bool trim_pinned;int cfg_index;u16 project_id;u8 fw_ver,fw_type,x_num,y_num;u32 abs_x_max,abs_y_max;};
static int step,fail,mode,restored;
static int nvt_panel_current(struct nvt_ts_data*t){return t&&mode!=1;}
static int nvt_set_page_locked(struct nvt_ts_data*t,unsigned page){assert(t);if(page==NVT_EVENT_BUF_ADDR)restored++;return ++step==fail?-ETIMEDOUT:0;}
static int nvt_read_locked(struct nvt_ts_data*t,u8*b,int len){
 if(++step==fail)return -EREMOTEIO;
 if(len==7){memcpy(b+1,t->chip_id,6);if(mode==2)b[1]^=1;}
 else if(len==17){b[1]=0x1a+t->cfg_index+(mode==3);b[2]=255-b[1]-(mode==4);b[3]=18;b[4]=32;b[5]=4;b[6]=56;b[7]=9;b[8]=36+(mode==5);b[14]=7;}
 else {assert(len==3);b[1]=0x34;b[2]=0x12;}
 return 0;
}
''' + s[s.index('static int nvt_read_pid_locked'):s.index('static int nvt_id_reset_cb')] + s[s.index('static int nvt_trim_continuity'):s.index('static int nvt_identify_chip_locked')] + r'''
int main(void){
 struct nvt_ts_data init={.chip_id={10,0,0,0x72,0x66,3},.abs_x_max=1080,.abs_y_max=2340};
 assert(!nvt_trim_continuity(&init,init.chip_id));
 for(int i=0;i<6;i++)for(int v=1;v<256;v++){u8 b[6];memcpy(b,init.chip_id,6);b[i]^=v;assert(nvt_trim_continuity(&init,b)==-ESTALE);assert(!memcmp(init.probe_trim,init.chip_id,6));}
 for(int cfg=0;cfg<2;cfg++)for(mode=0;mode<=5;mode++)for(fail=0;fail<=7;fail++){
  struct nvt_ts_data t=init;t.cfg_index=cfg;step=restored=0;int ret=nvt_get_fw_info_locked(&t);
  if(!mode&&!fail){assert(!ret&&t.fw_ver==0x1a+cfg&&t.project_id==0x1234&&t.x_num==18&&t.y_num==32&&restored);}
  else {assert(ret<0&&!t.fw_ver&&!t.project_id&&!t.x_num&&!t.y_num);if(!mode&&fail>=5)assert(restored==1);}
 }
 puts("PASS 1530 trim changes and 96 firmware/PID/panel paths");
}
'''
with tempfile.TemporaryDirectory() as d:
    exe=Path(d)/'test'
    subprocess.run(['gcc','-std=gnu11','-fsanitize=address,undefined','-no-pie','-Wall','-Wextra','-Werror','-x','c','-','-o',exe],input=code,text=True,check=True)
    subprocess.run([exe],check=True)
