"""Generate simulated input with real kernel formatters; optionally run QEMU/PTY."""
from pathlib import Path
import subprocess, tempfile, sys
root=Path(__file__).resolve().parents[2]
k=root/'kernel/src'
s=(k/'drivers/input/touchscreen/begonia_touch_diag.c').read_text()
block=s[s.index('#define E71_WIDTH'):s.index('#endif',s.index('#define E71_WIDTH'))]
p=(k/'drivers/pinctrl/mediatek/pinctrl-mt6785.c').read_text()
pads=p[p.index('int begonia_spi5_pads('):].split('\n}\n#endif')[0]+'\n}'
h=(k/'include/linux/begonia_bus_record.h').read_text()
code=r'''
#include <stdio.h>
#include <assert.h>
#include <stdarg.h>
#include <limits.h>
#include <string.h>
#include <errno.h>
#define CONFIG_BEGONIA_E71_BUS_TRACE 1
#define DEFINE_SPINLOCK(x) int x
#define spin_lock_irqsave(x,f) ((f)=0)
#define spin_unlock_irqrestore(x,f) ((void)(f))
#define ARRAY_SIZE(x) (sizeof(x)/sizeof((x)[0]))
#define seq_file _IO_FILE
#define seq_printf fprintf
#define WRITE_ONCE(a,b) ((a)=(b))
#define READ_ONCE(a) (a)
typedef unsigned long long u64;
static u64 ktime_get_boottime_ns(void){static u64 ns=1000000;return ++ns;}
''' + h[h.index('enum e71_lane'):h.index(';')+1]+'\n'+block+(k/'include/linux/begonia_spi5_pad.h').read_text()+r'''
static int begonia_read_pads(int irq,int reset,struct begonia_pad *p,int *rc){
 if(irq<0)return -EINVAL;
 for(int i=0;i<7;i++)p[i]=(struct begonia_pad){i>=2&&i<=5?5:0,i!=0,i==1,1};
 *rc=0;return begonia_spi5_ready(p);
}
''' +pads+r'''
int main(int argc,char **argv){
 if(argc>1){assert(begonia_spi5_pads(-1,2,2)==-EINVAL);e71_show(stdout);return 0;}
 assert(!begonia_spi5_pads(1,2,0));
 for(unsigned i=1;i<=5;i++){
  begonia_bus_attempt(i);assert(!begonia_spi5_pads(1,2,i));
  begonia_bus_record(E71_SPI,"attempt=%u bus=5 cs=0 actual=11 rc=0 simulated=1\n",begonia_bus_current());
  begonia_bus_record(E71_OUTCOME,"attempt=%u rc=-5 result=io_error valid=0 simulated=1\n",i);
 }
 begonia_bus_record(E71_PMU,"attempt=1 addr=0x34 rc=-6 simulated=1\n");
 e71_show(stdout);return 0;
}
'''
with tempfile.TemporaryDirectory() as d:
    exe=Path(d)/'fixture'
    subprocess.run(['gcc','-x','c','-','-Werror','-Wformat','-fsanitize=undefined','-o',exe],input=code,text=True,check=True)
    trace=subprocess.check_output([exe]);err=subprocess.check_output([exe,'fault'])
    assert b'stage=trim attempt=2 rc=-22 p1=-1/-1/-1/-1' in err
    assert trace.count(b' lost=0\n')==5 and trace.count(b' p44=')==6 and trace.count(b'bus_sample ')==17
if __name__=='__main__':
    if len(sys.argv)==1: sys.stdout.buffer.write(trace)
    else:
        sys.path.insert(0,str(root/'tools/usb_diag_e2e'))
        import p330_longrun as sim
        fixtures=sim.base.fixtures_for
        def staged(*args):
            f=fixtures(*args);f['proc/begonia_touch_diag']+=b'\n'+trace;return f
        sim.base.fixtures_for=staged
        sys.exit(sim.main())
