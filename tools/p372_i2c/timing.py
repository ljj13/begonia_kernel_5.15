"""Test the actual controller timing search with R2's parent clock and divider."""
import subprocess, sys, tempfile
from pathlib import Path
root = Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).resolve().parents[2]/'kernel/src'
s = (root/'drivers/i2c/busses/i2c-mt65xx.c').read_text()
def section(a,b): return s[s.index(a):s.index(b,s.index(a))]
code = r'''
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <stdbool.h>
#include <string.h>
#define u16 unsigned short
#define div_u64(x,y) ((x)/(y))
#define GENMASK(h,l) ((~0u<<(l))&(~0u>>(31-(h))))
#define DIV_ROUND_UP(n,d) (((n)+(d)-1)/(d))
#define dev_dbg(...) ((void)0)
#define I2C_MAX_HIGH_SPEED_MODE_FREQ 3400000U
#define I2C_MAX_FAST_MODE_PLUS_FREQ 1000000U
#define I2C_MAX_FAST_MODE_FREQ 400000U
#define I2C_MAX_STANDARD_MODE_FREQ 100000U
#define CONFIG_BEGONIA_E71_BUS_TRACE 1
static int records, reads, clocks;
#define begonia_bus_record(...) (++records)
enum {OFFSET_CLOCK_DIV, OFFSET_TIMING, OFFSET_LTIMING, OFFSET_HS, OFFSET_EXT_CONF, OFFSET_SDA_TIMING};
static u16 regs[6];
static unsigned long rates[2]={124800000,124800000};
#define clk_get_rate(c) rates[clocks++ % 2]
#define mtk_i2c_readw(i,r) (reads++,regs[r])
''' + '\n'.join(l for l in s.splitlines() if l.startswith('#define ') and any(k in l for k in ['MODE_BUFFER','MODE_PLUS_BUFFER','I2C_TIME_','CNT_DIV','MAX_CLOCK_DIV']))+'\n'+section('struct mtk_i2c_ac_timing {','struct mtk_i2c {') + r'''
struct compat {int timing_adjust,ltiming_adjust;} v2={1,1};
struct mtk_i2c {unsigned probe_ref_hz,speed_hz,clk_src_div,timing_reg,ltiming_reg,high_speed_reg;
 bool pmu_replanned,pmu_verified;
 struct mtk_i2c_ac_timing ac_timing;struct compat *dev_comp;struct {unsigned scl_int_delay_ns;} timing_info;};
static int matched=1;
#define begonia_pmu_bus(i) matched
''' + section('struct i2c_spec_values {','static const struct i2c_adapter_quirks') + section('static const struct i2c_spec_values *mtk_i2c_get_spec','#ifdef CONFIG_BEGONIA_E71_BUS_TRACE\nstatic bool begonia_pmu_bus') + section('static int begonia_pmu_plan','#endif') + r'''
int main(void){
 struct mtk_i2c init={.dev_comp=&v2,.clk_src_div=5,.speed_hz=3400000},i=init;
 assert(mtk_i2c_set_speed(&i,124800000)==-ERANGE);
 i=init;matched=0;assert(begonia_pmu_plan(&i,124800000)==-ERANGE && i.speed_hz==3400000);
 matched=1;i=init;assert(begonia_pmu_plan(&i,124800000)==0);assert(i.speed_hz==400000&&!i.high_speed_reg&&!i.ac_timing.hs);
 struct mtk_i2c ref=init;ref.speed_hz=400000;assert(!mtk_i2c_set_speed(&ref,124800000));assert(!memcmp(&ref.ac_timing,&i.ac_timing,sizeof(i.ac_timing)));
 assert(!begonia_pmu_preflight(&ref) && !reads && !clocks);
 regs[0]=ref.ac_timing.inter_clk_div;regs[1]=ref.ac_timing.htiming;
 regs[2]=ref.ac_timing.ltiming;regs[3]=ref.ac_timing.hs;
 regs[4]=ref.ac_timing.ext;regs[5]=ref.ac_timing.sda_timing;
 records=0;assert(!begonia_pmu_preflight(&i)&&i.pmu_verified&&records==1&&reads==6&&clocks==2);
 assert(!begonia_pmu_preflight(&i)&&records==1);
 for(int r=0;r<6;r++){
  regs[r]^=1;assert(begonia_pmu_preflight(&i)==-EIO&&!i.pmu_verified);
  regs[r]^=1;assert(!begonia_pmu_preflight(&i)&&i.pmu_verified);
 }
 assert(records==13);
 for(int c=0;c<2;c++){
  rates[c]=0;assert(begonia_pmu_preflight(&i)==-ESTALE);
  rates[c]=124800001;assert(begonia_pmu_preflight(&i)==-ESTALE);
  rates[c]=124800000;assert(!begonia_pmu_preflight(&i));
 }
 puts("PASS nonfallback bypass, setup and recovery, six register faults and four clock faults");
 printf("R2 HS exhausted; fresh 400k plan idiv=%u h=%x l=%x hs=%x ext=%x sda=%x\n",i.ac_timing.inter_clk_div+1,i.ac_timing.htiming,i.ac_timing.ltiming,i.ac_timing.hs,i.ac_timing.ext,i.ac_timing.sda_timing);
 for(unsigned rate=100000;rate<=3400000;rate+=1000){i=init;i.speed_hz=rate;int ret=mtk_i2c_set_speed(&i,124800000);assert(ret==-ERANGE||(!ret&&i.ac_timing.inter_clk_div<256));}
 i=init;i.clk_src_div=0;assert(mtk_i2c_set_speed(&i,124800000)==-EINVAL);i=init;i.speed_hz=0;assert(mtk_i2c_set_speed(&i,124800000)==-EINVAL);
 puts("PASS 3301 rates, topology veto, zero divisor and zero rate");
}
'''
with tempfile.TemporaryDirectory() as d:
    exe=Path(d)/'plan'
    subprocess.run(['gcc','-std=gnu11','-fsanitize=undefined','-fno-sanitize-recover=all','-Wall','-Werror','-x','c','-','-o',exe],input=code,text=True,check=True)
    subprocess.run([exe],check=True)
