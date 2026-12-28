"""Host execution of the gated CS programming routine with memory-backed MMIO."""
from pathlib import Path
import subprocess,tempfile
s=(Path(__file__).resolve().parents[2]/'kernel/src/drivers/spi/spi-mt65xx.c').read_text()
b=s[s.index('static u32 begonia_cs_cycles'):s.index('#endif',s.index('static u32 begonia_cs_cycles'))]
defs='\n'.join(line for line in s.splitlines() if line.startswith('#define ') and line.split()[1] in {'SPI_CFG1_CS_IDLE_MASK','SPI_CFG1_CS_IDLE_OFFSET','SPI_ADJUST_CFG0_CS_HOLD_OFFSET','SPI_ADJUST_CFG0_CS_SETUP_OFFSET'})
code=r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
typedef uint32_t u32;
#define SPI_CFG0_REG 0
#define SPI_CFG1_REG 1
struct spi_device {struct {u32 value;} cs_setup,cs_hold,cs_inactive;};
struct msg {struct spi_device *spi;};
struct mtk_spi {struct msg *trace_msg; u32 *base,trace_default,trace_post0,trace_post1;};
static unsigned writes;
static u32 readl(u32 *p){return *p;}
static void writel(u32 v,u32 *p){*p=v;writes++;}
''' +defs+'\n'+b+r'''
int main(void){
 for(u32 half=0;half<=65536;half++)for(u32 mask=0;mask<8;mask++){
  struct spi_device dev={{mask&1},{mask&2},{mask&4}};
  struct msg msg={&dev};u32 r[2]={0x12345678,0xabcdef99};
  struct mtk_spi m={.trace_msg=&msg,.base=r};writes=0;
  begonia_cs_timing(&m,half);
  if(!mask&&half&&half<=128){
   assert(writes==2&&m.trace_default==2*half);
   assert(r[0]==(2*half-1)*65537u&&r[1]==(0xabcdef00u|(2*half-1)));
  }else assert(!writes&&!m.trace_default&&r[0]==0x12345678&&r[1]==0xabcdef99);
  assert(m.trace_post0==r[0]&&m.trace_post1==r[1]);
 }
}
'''
with tempfile.TemporaryDirectory() as d:
    exe=Path(d)/'test'
    subprocess.run(['gcc','-x','c','-','-Wall','-Werror','-fsanitize=undefined','-o',exe],input=code,text=True,check=True)
    subprocess.run([exe],check=True)
print('PASS 524296 CS period and explicit delay combinations')
